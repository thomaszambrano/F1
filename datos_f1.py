"""
Servidor MCP con datos de carreras de Fórmula 1 (OpenF1).

OpenF1 (https://openf1.org/docs/) es una API comunitaria sin autenticación: el plan
gratuito da datos HISTÓRICOS desde 2023, con 3 peticiones/segundo y 30 por minuto.
Todo se filtra por `session_key` (una sesión = una práctica, una clasificación o una
carrera) y los filtros van en la URL: `driver_number=1`, `lap_number>=10`.

Dos cosas obligan el diseño de estas herramientas:
  1. `laps` de una carrera son ~1.200 filas: no caben en el contexto del modelo.
  2. `laps` NO trae el compuesto del neumático; hay que cruzarlo con `stints`.
Por eso el cruce, la limpieza y las regresiones se hacen acá (en el servidor) y el
agente recibe resúmenes y archivos, no filas crudas. Es el mismo principio que usar
select+group en Socrata.

Probar el servidor SIN agente y SIN API key (actúas tú como cliente MCP):
    uv run datos_f1.py                                   # qué herramientas hay
    uv run datos_f1.py ver tabla_vueltas                 # lo que Claude "ve"
    uv run datos_f1.py buscar_sesiones year=2024 pais=Italy
    uv run datos_f1.py consultar_openf1 endpoint=stints filtros="session_key=9515&driver_number=1"
    uv run datos_f1.py tabla_vueltas session_key=9515
    uv run datos_f1.py degradacion_por_compuesto session_key=9515

Usarlo desde el agente (ver agente.py):
    from datos_f1 import crear_servidor_f1
    ClaudeAgentOptions(mcp_servers={"datos": ..., "f1": crear_servidor_f1()}, ...)
"""

from __future__ import annotations

import asyncio
import csv
import statistics
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

import httpx
from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool

# Reutilizamos las utilidades del otro servidor para no duplicarlas.
from cache import CACHE
from comun import CARPETA_SALIDAS, ErrorDatos, error, nombre_archivo_seguro, ok

URL_BASE = "https://api.openf1.org/v1"

# Endpoints permitidos (los documentados en openf1.org/docs).
ENDPOINTS = {
    "sessions", "meetings", "drivers", "laps", "stints", "pit", "weather",
    "race_control", "intervals", "position", "team_radio", "car_data", "location",
}

MAX_FILAS = 200          # filas crudas que el agente puede "leer" de una vez
UMBRAL_RITMO = 1.07      # vuelta más lenta que 107% del mejor ritmo del piloto = no sirve para medir desgaste
MIN_VUELTAS_COMPUESTO = 5  # vueltas mínimas de un piloto con un compuesto para estimarle una pendiente

# La caché vive en Redis (ver cache.py): sobrevive entre corridas del agente, que es lo que
# vuelve viable pedir una temporada completa con un tope de 30 peticiones por minuto.
# OpenF1 documenta 3 peticiones/segundo y 30/minuto, pero correr PEGADO a ese techo durante
# cinco minutos seguidos devuelve 429: en la primera temporada completa (10 dic 2026) se cayeron
# 8 de 24 carreras seguidas con el limitador en 30/minuto. Se deja margen y, por si acaso, hay
# reintento con espera abajo en _pedir.
PETICIONES_POR_SEGUNDO = 2
PETICIONES_POR_MINUTO = 24
REINTENTOS_429 = 2           # cuántas veces reintentar tras un 429
ESPERA_429 = 25.0            # segundos de espera antes del primer reintento (se duplica)

SOLO_LECTURA = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
ESCRIBE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)


# =========================================================================== #
# 1. HABLAR CON OPENF1
# =========================================================================== #


def _validar(endpoint: Any, filtros: Any) -> tuple[str, str]:
    nombre = str(endpoint or "").strip().lower()
    if nombre not in ENDPOINTS:
        raise ErrorDatos(f"Endpoint '{nombre}' no existe. Disponibles: {', '.join(sorted(ENDPOINTS))}.")
    consulta = str(filtros or "").strip().lstrip("?")
    if any(c in consulta for c in ' "\'#\\'):
        raise ErrorDatos("Los filtros van como 'campo=valor&otro>=valor', sin espacios ni comillas.")
    return nombre, consulta


class Limitador:
    """Respeta los límites de OpenF1 (3 peticiones/segundo, 30/minuto) sin tener que pensarlo.

    Solo cuenta peticiones que SALEN a la red: un acierto de caché no gasta cuota. Por eso una
    temporada ya cacheada se arma en segundos y la primera vez tarda unos cinco minutos.
    """

    def __init__(self, por_segundo: int = PETICIONES_POR_SEGUNDO, por_minuto: int = PETICIONES_POR_MINUTO):
        self.por_segundo, self.por_minuto = por_segundo, por_minuto
        self._marcas: deque[float] = deque()
        self._candado = asyncio.Lock()
        self.peticiones = 0
        self.segundos_esperados = 0.0
        self.reintentos_429 = 0

    async def esperar(self) -> None:
        async with self._candado:
            while True:
                ahora = time.monotonic()
                while self._marcas and ahora - self._marcas[0] > 60:
                    self._marcas.popleft()
                ultimo_segundo = sum(1 for m in self._marcas if ahora - m < 1)
                espera = 0.0
                if ultimo_segundo >= self.por_segundo:
                    espera = 1.0 - (ahora - self._marcas[-self.por_segundo])
                if len(self._marcas) >= self.por_minuto:
                    espera = max(espera, 60.0 - (ahora - self._marcas[0]))
                if espera <= 0:
                    self._marcas.append(ahora)
                    self.peticiones += 1
                    return
                self.segundos_esperados += espera
                await asyncio.sleep(espera + 0.01)


LIMITADOR = Limitador()


async def _pedir(endpoint: str, filtros: str, csv_plano: bool = False, timeout: float = 90.0):
    """GET a OpenF1. Devuelve una lista de filas (o el texto CSV). Lanza ErrorDatos legible."""
    url = f"{URL_BASE}/{endpoint}"
    if filtros:
        url += f"?{filtros}"
    if csv_plano:
        url += ("&" if filtros else "?") + "csv=true"
    clave = f"{endpoint}?{filtros}" if filtros else endpoint
    if not csv_plano:
        guardadas = await CACHE.obtener(clave)
        if guardadas is not None:
            return guardadas
    espera = ESPERA_429
    for intento in range(REINTENTOS_429 + 1):
        await LIMITADOR.esperar()
        try:
            async with httpx.AsyncClient(
                timeout=timeout, headers={"User-Agent": "taller-agentes-f1/1.0"}, follow_redirects=True
            ) as cliente:
                respuesta = await cliente.get(url)
        except httpx.TimeoutException:
            raise ErrorDatos("OpenF1 tardó demasiado. Filtra por session_key y, si hace falta, por driver_number.")
        except httpx.HTTPError as e:
            raise ErrorDatos(f"No se pudo conectar a OpenF1 ({type(e).__name__}).")
        # Un 429 no es un error del agente: es cuota. Se espera y se reintenta, porque perder
        # una carrera a mitad de una temporada obliga a repetir el peaje entero.
        if respuesta.status_code != 429 or intento == REINTENTOS_429:
            break
        LIMITADOR.reintentos_429 += 1
        print(f"[openf1] 429 en {endpoint}: espero {espera:.0f} s y reintento", file=sys.stderr, flush=True)
        await asyncio.sleep(espera)
        espera *= 2

    if respuesta.status_code == 429:
        raise ErrorDatos(
            f"Límite de peticiones de OpenF1 tras {REINTENTOS_429} reintentos. El tope documentado es "
            "3 por segundo y 30 por minuto, pero en la práctica se activa antes. Espera un minuto y "
            "vuelve a llamar: lo ya descargado sale de la caché y no se vuelve a pedir."
        )
    if respuesta.status_code == 422:
        raise ErrorDatos(f"OpenF1 rechazó los filtros: {respuesta.text[:300]}. Revisa los nombres de los campos.")
    if respuesta.status_code != 200:
        raise ErrorDatos(f"OpenF1 respondió {respuesta.status_code}: {respuesta.text[:300]}")

    if csv_plano:
        return respuesta.text
    try:
        filas = respuesta.json()
    except ValueError:
        raise ErrorDatos("OpenF1 no devolvió JSON válido.")
    if not isinstance(filas, list):
        raise ErrorDatos(f"Respuesta inesperada de OpenF1: {str(filas)[:200]}")
    await CACHE.guardar(clave, filas, endpoint)
    return filas


def _sin_segmentos(fila: dict[str, Any]) -> dict[str, Any]:
    """Quita los campos segments_sector_* (arrays largos que no aportan al análisis)."""
    return {k: v for k, v in fila.items() if not k.startswith("segments_")}


def _escribir_csv(nombre: str, filas: list[dict[str, Any]], columnas: list[str]) -> str:
    CARPETA_SALIDAS.mkdir(exist_ok=True)
    ruta = CARPETA_SALIDAS / f"{nombre_archivo_seguro(nombre)}.csv"
    with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:  # utf-8-sig: Excel lee bien las tildes
        escritor = csv.DictWriter(archivo, fieldnames=columnas, extrasaction="ignore")
        escritor.writeheader()
        escritor.writerows(filas)
    return f"salidas/{ruta.name}"


# =========================================================================== #
# 2. MATEMÁTICAS: mínimos cuadrados (no hay numpy ni pandas en el taller)
# =========================================================================== #


def _resolver(A: list[list[float]], b: list[float]) -> list[float] | None:
    """Gauss con pivoteo. Devuelve None si el sistema es singular (datos insuficientes)."""
    n = len(A)
    M = [list(fila) + [b[i]] for i, fila in enumerate(A)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(M[r][i]))
        if abs(M[p][i]) < 1e-12:
            return None
        M[i], M[p] = M[p], M[i]
        for r in range(i + 1, n):
            factor = M[r][i] / M[i][i]
            for c in range(i, n + 1):
                M[r][c] -= factor * M[i][c]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (M[i][n] - sum(M[i][c] * x[c] for c in range(i + 1, n))) / M[i][i]
    return x


def _regresion(xs: list[list[float]], ys: list[float]) -> list[float] | None:
    """Regresión lineal con intercepto: devuelve [b0, b1, ...] o None."""
    if len(ys) < len(xs[0]) + 2:
        return None
    X = [[1.0] + [float(v) for v in fila] for fila in xs]
    k = len(X[0])
    A = [[sum(f[a] * f[b] for f in X) for b in range(k)] for a in range(k)]
    v = [sum(X[i][a] * ys[i] for i in range(len(X))) for a in range(k)]
    return _resolver(A, v)


def _minimos_cuadrados(X: list[list[float]], ys: list[float], gl_absorbidos: int = 0) -> dict | None:
    """MCO sobre una matriz de diseño ya construida: coeficientes, error estándar y R².

    `gl_absorbidos` son los grados de libertad que consumieron los efectos fijos quitados
    por centrado: no aparecen como columnas de X, pero sí se estimaron. Sin descontarlos
    el error estándar sale optimista.
    """
    n, k = len(ys), len(X[0])
    gl = n - k - gl_absorbidos
    if gl < 1:
        return None
    A = [[sum(f[a] * f[b] for f in X) for b in range(k)] for a in range(k)]
    v = [sum(X[i][a] * ys[i] for i in range(n)) for a in range(k)]
    coeficientes = _resolver(A, v)
    if coeficientes is None:
        return None

    ssr = sum((ys[i] - sum(coeficientes[j] * X[i][j] for j in range(k))) ** 2 for i in range(n))
    media = sum(ys) / n
    sst = sum((y - media) ** 2 for y in ys)
    sigma2 = ssr / gl

    # SE(b_j) = raíz de sigma² por el elemento j,j de la inversa de X'X. En vez de invertir
    # la matriz entera, se resuelve A·z = e_j y se toma z[j].
    errores: list[float | None] = []
    for j in range(k):
        z = _resolver(A, [1.0 if i == j else 0.0 for i in range(k)])
        errores.append((sigma2 * z[j]) ** 0.5 if z is not None and z[j] > 0 else None)

    return {
        "coeficientes": coeficientes,
        "errores": errores,
        "r2": 1 - ssr / sst if sst > 0 else None,
        "n": n,
        "gl": gl,
    }


def _efectos_fijos(
    claves: list[Any], xs: list[list[float]], ys: list[float], min_por_grupo: int = 2
) -> dict | None:
    """Regresión con un intercepto propio por grupo (por piloto, o por piloto y stint).

    Se resuelve restándole a cada observación la media de su grupo. Por el teorema de
    Frisch-Waugh-Lovell eso da EXACTAMENTE la misma pendiente que meter una variable dummy
    por grupo, sin construir 20 columnas, sin arriesgar un sistema singular por olvidar la
    categoría de referencia y mucho mejor condicionado. Los interceptos se recuperan al final
    con alfa_g = media(y_g) - suma(b_j * media(x_j,g)).

    OJO con la lectura: aquí `coeficientes[0]` es la PRIMERA VARIABLE, no un intercepto
    (el intercepto quedó absorbido en los efectos fijos).
    """
    indices: dict[Any, list[int]] = {}
    for i, clave in enumerate(claves):
        indices.setdefault(clave, []).append(i)
    usables = {c: idx for c, idx in indices.items() if len(idx) >= min_por_grupo}
    if len(usables) < 2:
        return None

    k = len(xs[0])
    medias = {
        c: (
            sum(ys[i] for i in idx) / len(idx),
            [sum(xs[i][j] for i in idx) / len(idx) for j in range(k)],
        )
        for c, idx in usables.items()
    }
    grupo_de = {i: c for c, idx in usables.items() for i in idx}
    filas = sorted(grupo_de)

    ajuste = _minimos_cuadrados(
        [[xs[i][j] - medias[grupo_de[i]][1][j] for j in range(k)] for i in filas],
        [ys[i] - medias[grupo_de[i]][0] for i in filas],
        gl_absorbidos=len(usables),
    )
    if ajuste is None:
        return None

    b = ajuste["coeficientes"]
    ajuste["interceptos"] = {
        c: media_y - sum(b[j] * media_x[j] for j in range(k)) for c, (media_y, media_x) in medias.items()
    }
    ajuste["grupos"] = len(usables)
    ajuste["vueltas_descartadas"] = len(ys) - len(filas)
    return ajuste


def _redondear(valor: Any, decimales: int = 3) -> Any:
    return round(valor, decimales) if isinstance(valor, (int, float)) else valor


def _intervalo(valor: Any, error: Any) -> list[float] | None:
    """Intervalo de confianza del 95 % (normal: con cientos de grados de libertad, t ≈ 1,96)."""
    if not isinstance(valor, (int, float)) or not isinstance(error, (int, float)):
        return None
    return [_redondear(valor - 1.96 * error), _redondear(valor + 1.96 * error)]


# =========================================================================== #
# 3. CONSTRUIR LA TABLA DE VUELTAS LIMPIAS (el cruce que el agente no puede hacer solo)
# =========================================================================== #


def _vueltas_neutralizadas(control: list[dict[str, Any]], ultima_vuelta: int) -> set[int]:
    """Vueltas con safety car, bandera roja o amarilla: el ritmo de esas vueltas no mide desgaste."""
    sucias: set[int] = set()
    abierto: int | None = None
    for evento in sorted(control, key=lambda e: str(e.get("date") or "")):
        mensaje = str(evento.get("message") or "").upper()
        vuelta = evento.get("lap_number")
        bandera = str(evento.get("flag") or "").upper()
        if not isinstance(vuelta, int):
            continue
        if "SAFETY CAR" in mensaje or evento.get("category") == "SafetyCar" or bandera == "RED":
            if "DEPLOYED" in mensaje or bandera == "RED":
                abierto = vuelta if abierto is None else min(abierto, vuelta)
                sucias.update({vuelta, vuelta + 1})
            elif ("IN THIS LAP" in mensaje or "ENDING" in mensaje) and abierto is not None:
                sucias.update(range(abierto, vuelta + 2))
                abierto = None
            else:
                sucias.update({vuelta, vuelta + 1})
        elif bandera in ("YELLOW", "DOUBLE YELLOW"):
            sucias.update({vuelta, vuelta + 1})
    if abierto is not None:  # quedó abierto (safety car hasta el final)
        sucias.update(range(abierto, ultima_vuelta + 1))
    return {v for v in sucias if 1 <= v <= ultima_vuelta}


async def _construir_vueltas(session_key: int, umbral: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Cruza laps + stints + pit + drivers + race_control y marca cada vuelta como limpia o no."""
    sesiones = await _pedir("sessions", f"session_key={session_key}")
    if not sesiones:
        raise ErrorDatos(f"No existe la sesión {session_key}. Búscala con buscar_sesiones.")
    sesion = sesiones[0]

    laps = [_sin_segmentos(f) for f in await _pedir("laps", f"session_key={session_key}")]
    if not laps:
        raise ErrorDatos(f"La sesión {session_key} no tiene vueltas en OpenF1 (sesión cancelada o sin datos).")
    stints = await _pedir("stints", f"session_key={session_key}")
    paradas = await _pedir("pit", f"session_key={session_key}")
    pilotos = await _pedir("drivers", f"session_key={session_key}")
    control = await _pedir("race_control", f"session_key={session_key}")

    nombres = {p.get("driver_number"): (p.get("name_acronym"), p.get("team_name")) for p in pilotos}
    ultima_vuelta = max((f.get("lap_number") or 0) for f in laps)
    neutralizadas = _vueltas_neutralizadas(control, ultima_vuelta)
    vueltas_de_entrada = {(p.get("driver_number"), p.get("lap_number")) for p in paradas}

    def stint_de(numero: Any, vuelta: Any) -> dict[str, Any] | None:
        for s in stints:
            if s.get("driver_number") == numero and (s.get("lap_start") or 0) <= vuelta <= (s.get("lap_end") or 0):
                return s
        return None

    filas: list[dict[str, Any]] = []
    for lap in laps:
        numero, vuelta = lap.get("driver_number"), lap.get("lap_number")
        acronimo, equipo = nombres.get(numero, (None, None))
        stint = stint_de(numero, vuelta)
        edad = None
        if stint is not None:
            edad = (stint.get("tyre_age_at_start") or 0) + (vuelta - (stint.get("lap_start") or vuelta))

        motivo = ""
        if lap.get("lap_duration") in (None, 0):
            motivo = "sin_tiempo"
        elif vuelta == 1:
            motivo = "vuelta_1_arrancada_parada"
        elif lap.get("is_pit_out_lap"):
            motivo = "salida_de_pits"
        elif (numero, vuelta) in vueltas_de_entrada:
            motivo = "entrada_a_pits"
        elif vuelta in neutralizadas:
            motivo = "neutralizada_sc_o_bandera"
        elif stint is None or not stint.get("compound"):
            motivo = "sin_compuesto_en_stints"

        filas.append(
            {
                "session_key": session_key,
                "driver_number": numero,
                "piloto": acronimo,
                "equipo": equipo,
                "lap_number": vuelta,
                "lap_duration": lap.get("lap_duration"),
                "duration_sector_1": lap.get("duration_sector_1"),
                "duration_sector_2": lap.get("duration_sector_2"),
                "duration_sector_3": lap.get("duration_sector_3"),
                "compound": (stint or {}).get("compound"),
                "stint_number": (stint or {}).get("stint_number"),
                "edad_neumatico": edad,
                "vueltas_restantes": ultima_vuelta - vuelta if isinstance(vuelta, int) else None,
                "is_pit_out_lap": bool(lap.get("is_pit_out_lap")),
                "entrada_a_pits": (numero, vuelta) in vueltas_de_entrada,
                "neutralizada": vuelta in neutralizadas,
                "limpia": motivo == "",
                "motivo_exclusion": motivo,
            }
        )

    # Ritmo atípico: se mide contra el mejor tiempo del propio piloto entre sus vueltas ya válidas.
    mejor: dict[Any, float] = {}
    for f in filas:
        if f["limpia"]:
            mejor[f["driver_number"]] = min(mejor.get(f["driver_number"], 1e9), f["lap_duration"])
    for f in filas:
        if f["limpia"] and f["lap_duration"] > mejor[f["driver_number"]] * umbral:
            f["limpia"], f["motivo_exclusion"] = False, "ritmo_atipico"

    sesion["ultima_vuelta"] = ultima_vuelta
    sesion["umbral_ritmo"] = umbral
    sesion["paradas"] = paradas
    sesion["neutralizadas"] = sorted(neutralizadas)
    return sesion, filas


COLUMNAS_VUELTAS = [
    "session_key", "driver_number", "piloto", "equipo", "lap_number", "lap_duration",
    "duration_sector_1", "duration_sector_2", "duration_sector_3", "compound", "stint_number",
    "edad_neumatico", "vueltas_restantes", "is_pit_out_lap", "entrada_a_pits", "neutralizada",
    "limpia", "motivo_exclusion",
]


# =========================================================================== #
# 4. HERRAMIENTAS
# =========================================================================== #


@tool(
    "buscar_sesiones",
    "Busca sesiones de F1 en OpenF1 (una sesión = una práctica, clasificación, sprint o "
    "carrera) y devuelve su session_key, que es el filtro de TODAS las demás consultas. "
    "Úsala SIEMPRE primero: sin session_key no se puede pedir nada. Filtra por año, país "
    "(en inglés, ej. 'Italy'), circuito (ej. 'Imola', 'Monza') y tipo ('Race', "
    "'Qualifying', 'Sprint', 'Practice'). El plan gratuito solo tiene de 2023 en adelante.",
    {
        "type": "object",
        "properties": {
            "year": {"type": "integer", "description": "Temporada, ej. 2024 (desde 2023)"},
            "pais": {"type": "string", "description": "country_name en inglés, ej. 'Italy', 'Brazil'"},
            "circuito": {"type": "string", "description": "circuit_short_name o location, ej. 'Imola', 'Monza'"},
            "tipo": {"type": "string", "description": "session_name: 'Race' (por defecto), 'Qualifying', 'Sprint'"},
        },
    },
    annotations=SOLO_LECTURA,
)
async def buscar_sesiones(args: dict[str, Any]) -> dict[str, Any]:
    partes = []
    if args.get("year"):
        partes.append(f"year={int(args['year'])}")
    if args.get("pais"):
        partes.append(f"country_name={str(args['pais']).strip().replace(' ', '%20')}")
    partes.append(f"session_name={str(args.get('tipo') or 'Race').strip().replace(' ', '%20')}")
    try:
        sesiones = await _pedir("sessions", "&".join(partes))
    except ErrorDatos as e:
        return error(str(e))

    circuito = str(args.get("circuito") or "").strip().lower()
    if circuito:
        sesiones = [
            s for s in sesiones
            if circuito in str(s.get("circuit_short_name", "")).lower() or circuito in str(s.get("location", "")).lower()
        ]
    if not sesiones:
        return ok("0 sesiones con esos filtros. Prueba sin circuito, o revisa el año (OpenF1 gratuito: desde 2023).")
    return ok(
        {
            "sesiones": [
                {
                    "session_key": s.get("session_key"),
                    "year": s.get("year"),
                    "session_name": s.get("session_name"),
                    "pais": s.get("country_name"),
                    "circuito": s.get("circuit_short_name"),
                    "location": s.get("location"),
                    "fecha": str(s.get("date_start"))[:10],
                    "cancelada": s.get("is_cancelled"),
                }
                for s in sesiones[:60]
            ],
            "nota": "Usa session_key en las demás herramientas.",
        }
    )


@tool(
    "consultar_openf1",
    "Lee filas crudas de un endpoint de OpenF1 para entender la forma de los datos antes "
    "de analizarlos. Endpoints: sessions, meetings, drivers, laps, stints, pit, weather, "
    "race_control, intervals, position, team_radio, car_data, location. Los filtros van "
    "como texto estilo URL: \"session_key=9515&driver_number=1\", y aceptan operadores: "
    "\"lap_number>=10\". Dos cosas clave: laps NO trae el compuesto del neumático (está en "
    "stints, con lap_start, lap_end y tyre_age_at_start) y lap_duration puede venir vacío. "
    "No pidas una carrera completa (son ~1.200 vueltas): filtra por driver_number para "
    "explorar y usa tabla_vueltas para el análisis.",
    {
        "type": "object",
        "properties": {
            "endpoint": {"type": "string", "description": "ej. 'laps', 'stints', 'pit', 'race_control'"},
            "filtros": {"type": "string", "description": "ej. 'session_key=9515&driver_number=1&lap_number>=10'"},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_FILAS, "description": "Filas a mostrar (por defecto 20)"},
        },
        "required": ["endpoint", "filtros"],
    },
    annotations=SOLO_LECTURA,
)
async def consultar_openf1(args: dict[str, Any]) -> dict[str, Any]:
    try:
        endpoint, filtros = _validar(args.get("endpoint"), args.get("filtros"))
        filas = await _pedir(endpoint, filtros)
    except ErrorDatos as e:
        return error(str(e))
    try:
        limite = max(1, min(int(args.get("limit") or 20), MAX_FILAS))
    except (TypeError, ValueError):
        limite = 20
    if not filas:
        return ok("La consulta funcionó pero devolvió 0 filas. Revisa el session_key y los nombres de los campos.")
    return ok(
        {
            "endpoint": endpoint,
            "filas_totales": len(filas),
            "mostradas": min(limite, len(filas)),
            "campos": sorted(_sin_segmentos(filas[0]).keys()),
            "datos": [_sin_segmentos(f) for f in filas[:limite]],
        }
    )


@tool(
    "exportar_openf1_csv",
    "Descarga un endpoint completo de OpenF1 a un CSV en salidas/, sin pasar por el "
    "contexto del modelo. Úsala para entregar datos crudos de soporte (stints, pit, "
    "race_control, weather). Mismos endpoints y filtros que consultar_openf1.",
    {
        "type": "object",
        "properties": {
            "endpoint": {"type": "string", "description": "ej. 'stints'"},
            "filtros": {"type": "string", "description": "ej. 'session_key=9515'"},
            "nombre_archivo": {"type": "string", "description": "Sin extensión, ej. 'f1_imola_2024_stints'"},
        },
        "required": ["endpoint", "filtros", "nombre_archivo"],
    },
    annotations=ESCRIBE,
)
async def exportar_openf1_csv(args: dict[str, Any]) -> dict[str, Any]:
    try:
        endpoint, filtros = _validar(args.get("endpoint"), args.get("filtros"))
        texto = await _pedir(endpoint, filtros, csv_plano=True, timeout=120)
    except ErrorDatos as e:
        return error(str(e))
    lineas = [l for l in str(texto).splitlines() if l.strip()]
    if len(lineas) <= 1:
        return ok("La consulta no devolvió filas; no se creó ningún archivo.")
    CARPETA_SALIDAS.mkdir(exist_ok=True)
    ruta = CARPETA_SALIDAS / f"{nombre_archivo_seguro(args.get('nombre_archivo'))}.csv"
    ruta.write_text("\n".join(lineas), encoding="utf-8-sig")
    return ok({"archivo": f"salidas/{ruta.name}", "filas": len(lineas) - 1, "columnas": lineas[0].split(",")})


@tool(
    "tabla_vueltas",
    "Construye la TABLA DE VUELTAS LIMPIAS de una sesión: cruza laps con stints (para el "
    "compuesto y la edad del neumático), con pit (entradas a boxes), con race_control "
    "(safety car y banderas) y con drivers, marca cada vuelta como limpia o excluida con "
    "su motivo, guarda TODAS las vueltas en un CSV (también las excluidas, con su "
    "bandera) y devuelve un resumen de auditoría: cobertura, exclusiones por motivo, "
    "vueltas limpias por compuesto, costo de las paradas y clima. Es el paso previo "
    "obligatorio para medir degradación. Motivos de exclusión: sin_tiempo, "
    "vuelta_1_arrancada_parada, salida_de_pits, entrada_a_pits, "
    "neutralizada_sc_o_bandera, sin_compuesto_en_stints, ritmo_atipico (más lenta que "
    "umbral_ritmo veces el mejor tiempo del propio piloto).",
    {
        "type": "object",
        "properties": {
            "session_key": {"type": "integer", "description": "De buscar_sesiones"},
            "nombre_archivo": {"type": "string", "description": "CSV de salida sin extensión (por defecto f1_<circuito>_<año>_vueltas)"},
            "umbral_ritmo": {"type": "number", "minimum": 1.0, "maximum": 1.5, "description": "Tolerancia de ritmo, por defecto 1.07 (=107% del mejor tiempo del piloto)"},
        },
        "required": ["session_key"],
    },
    annotations=ESCRIBE,
)
async def tabla_vueltas(args: dict[str, Any]) -> dict[str, Any]:
    try:
        umbral = float(args.get("umbral_ritmo") or UMBRAL_RITMO)
        sesion, filas = await _construir_vueltas(int(args["session_key"]), umbral)
    except (KeyError, TypeError, ValueError):
        return error("session_key debe ser un número entero (búscalo con buscar_sesiones).")
    except ErrorDatos as e:
        return error(str(e))

    limpias = [f for f in filas if f["limpia"]]
    motivos: dict[str, int] = {}
    for f in filas:
        if not f["limpia"]:
            motivos[f["motivo_exclusion"]] = motivos.get(f["motivo_exclusion"], 0) + 1

    por_compuesto: dict[str, dict[str, Any]] = {}
    for f in limpias:
        c = por_compuesto.setdefault(
            f["compound"], {"vueltas_limpias": 0, "pilotos": set(), "edad_min": None, "edad_max": None}
        )
        c["vueltas_limpias"] += 1
        c["pilotos"].add(f["driver_number"])
        if isinstance(f["edad_neumatico"], int):
            c["edad_min"] = f["edad_neumatico"] if c["edad_min"] is None else min(c["edad_min"], f["edad_neumatico"])
            c["edad_max"] = f["edad_neumatico"] if c["edad_max"] is None else max(c["edad_max"], f["edad_neumatico"])
    for c in por_compuesto.values():
        c["pilotos"] = len(c["pilotos"])

    duraciones = [p.get("lane_duration") for p in sesion["paradas"] if isinstance(p.get("lane_duration"), (int, float))]
    try:
        clima = await _pedir("weather", f"session_key={sesion['session_key']}")
    except ErrorDatos:
        clima = []
    temps = [c.get("track_temperature") for c in clima if isinstance(c.get("track_temperature"), (int, float))]
    lluvia = any(c.get("rainfall") for c in clima)

    nombre = args.get("nombre_archivo") or f"f1_{sesion.get('location') or sesion['session_key']}_{sesion.get('year')}_vueltas"
    archivo = _escribir_csv(nombre, filas, COLUMNAS_VUELTAS)

    porcentaje = round(100 * len(limpias) / len(filas), 1)
    advertencias = []
    if porcentaje < 60:
        advertencias.append(
            f"Solo {porcentaje}% de las vueltas quedaron limpias: revisa qué motivo domina antes de medir degradación."
        )
    if lluvia:
        advertencias.append("Hubo lluvia registrada: los tiempos no son comparables con carreras en seco.")
    if sesion["neutralizadas"]:
        advertencias.append(f"{len(sesion['neutralizadas'])} vueltas con safety car o banderas.")
    for compuesto, datos in por_compuesto.items():
        if datos["vueltas_limpias"] < 20:
            advertencias.append(f"{compuesto}: solo {datos['vueltas_limpias']} vueltas limpias, poco para concluir.")

    return ok(
        {
            "sesion": {
                "session_key": sesion.get("session_key"),
                "year": sesion.get("year"),
                "pais": sesion.get("country_name"),
                "circuito": sesion.get("circuit_short_name"),
                "location": sesion.get("location"),
                "tipo": sesion.get("session_name"),
                "fecha": str(sesion.get("date_start"))[:10],
                "vueltas_de_carrera": sesion["ultima_vuelta"],
            },
            "cobertura": {
                "vueltas_totales": len(filas),
                "vueltas_limpias": len(limpias),
                "porcentaje_limpias": porcentaje,
                "pilotos": len({f["driver_number"] for f in filas}),
                "pilotos_sin_vuelta_limpia": sorted(
                    {f["piloto"] for f in filas} - {f["piloto"] for f in limpias}
                ),
                "umbral_ritmo_aplicado": umbral,
            },
            "excluidas_por_motivo": dict(sorted(motivos.items(), key=lambda kv: -kv[1])),
            "por_compuesto": por_compuesto,
            "paradas": {
                "total": len(sesion["paradas"]),
                "mediana_lane_duration_seg": _redondear(statistics.median(duraciones)) if duraciones else None,
                "min_seg": _redondear(min(duraciones)) if duraciones else None,
                "max_seg": _redondear(max(duraciones)) if duraciones else None,
                "nota": "lane_duration es el tiempo en el pit lane, no el tiempo perdido total frente a quien no paró.",
            },
            "clima": {
                "temp_pista_min": min(temps) if temps else None,
                "temp_pista_max": max(temps) if temps else None,
                "lluvia": lluvia,
            },
            "vueltas_neutralizadas": sesion["neutralizadas"],
            "archivo": archivo,
            "advertencias": advertencias,
        }
    )


@tool(
    "degradacion_por_compuesto",
    "Mide la LÍNEA BASE de degradación de una sesión sobre las vueltas limpias: cuántos "
    "segundos por vuelta pierde cada compuesto a medida que envejece el neumático.\n"
    "La cifra que debes reportar es 'degradacion_seg_por_vuelta' (degradación PURA, ya "
    "descontado el aligeramiento del carro): sale de un modelo con un "
    "intercepto propio por piloto (efectos fijos), así que NO confunde 'el neumático se gastó' "
    "con 'el que lo llevaba era un carro lento'. Repórtala siempre junto a su error_estandar y "
    "su intervalo_95; si el intervalo cruza el cero, la carrera no identificó degradación en ese "
    "compuesto y debes decirlo así, sin dar recomendación de estrategia.\n"
    "Si 'combustible_identificado' es false, esa cifra viene nula: en ese compuesto ningún "
    "piloto hizo dos stints, así que la carrera no permite separar neumático de combustible. "
    "Reporta entonces 'degradacion_neta_seg_por_vuelta' (los dos efectos juntos, que es lo que "
    "se ve en pista), llámala NETA en el informe y copia 'nota_identificacion' en la sección de "
    "metodología. No presentes una neta como si fuera pura ni las compares entre compuestos sin "
    "advertirlo.\n"
    "También devuelve 'sin_efectos_fijos_seg_por_vuelta' (el modelo viejo, un solo intercepto "
    "para los 20 pilotos) y 'sesgo_de_composicion', que es la diferencia entre los dos. Ese "
    "sesgo NO es un hallazgo de pista: es cuánto le cobraba al neumático la lentitud de los "
    "pilotos que hicieron stints largos. Menciónalo como nota metodológica, nunca como "
    "degradación.\n"
    "Más: la pendiente de cada piloto por separado y su mediana; la mediana de tiempo por cada "
    "edad de neumático; 'diagnostico_por_stint' (control interno, mezcla neumático y "
    "combustible a propósito: NO es una cifra de degradación); y 'sesgo_ritmo_atipico', que "
    "cuantifica cuántas vueltas lentas excluyó el filtro y a qué edad de neumático estaban. "
    "Guarda un CSV con la pendiente y el ritmo base de cada piloto.\n"
    "OJO: esto NO es desgaste físico medido, es pérdida de ritmo por edad del neumático, que es "
    "lo que sí se puede estimar con datos públicos. Y la edad 0 nunca se observa (la primera "
    "vuelta de cada stint sale de pits o es la vuelta 1): el intercepto es extrapolación de una "
    "vuelta hacia atrás.",
    {
        "type": "object",
        "properties": {
            "session_key": {"type": "integer", "description": "De buscar_sesiones"},
            "umbral_ritmo": {"type": "number", "minimum": 1.0, "maximum": 1.5, "description": "El mismo que usaste en tabla_vueltas (por defecto 1.07)"},
            "min_vueltas": {"type": "integer", "minimum": 3, "maximum": 30, "description": "Vueltas mínimas por piloto y compuesto para estimarle pendiente (por defecto 5)"},
            "nombre_archivo": {"type": "string", "description": "CSV de salida sin extensión"},
        },
        "required": ["session_key"],
    },
    annotations=ESCRIBE,
)
async def degradacion_por_compuesto(args: dict[str, Any]) -> dict[str, Any]:
    try:
        umbral = float(args.get("umbral_ritmo") or UMBRAL_RITMO)
        minimo = int(args.get("min_vueltas") or MIN_VUELTAS_COMPUESTO)
        sesion, filas = await _construir_vueltas(int(args["session_key"]), umbral)
    except (KeyError, TypeError, ValueError):
        return error("session_key debe ser un número entero (búscalo con buscar_sesiones).")
    except ErrorDatos as e:
        return error(str(e))

    limpias = [f for f in filas if f["limpia"] and isinstance(f["edad_neumatico"], int)]
    if not limpias:
        return error("No quedaron vueltas limpias con edad de neumático. Corre tabla_vueltas y revisa las exclusiones.")

    por_piloto: list[dict[str, Any]] = []
    resultado: dict[str, Any] = {}
    for compuesto in sorted({f["compound"] for f in limpias}):
        del_compuesto = [f for f in limpias if f["compound"] == compuesto]

        pendientes = []
        for numero in sorted({f["driver_number"] for f in del_compuesto}):
            suyas = [f for f in del_compuesto if f["driver_number"] == numero]
            if len(suyas) < minimo:
                continue
            ajuste = _regresion([[f["edad_neumatico"]] for f in suyas], [f["lap_duration"] for f in suyas])
            if ajuste is None:
                continue
            pendientes.append(ajuste[1])
            por_piloto.append(
                {
                    "compound": compuesto,
                    "driver_number": numero,
                    "piloto": suyas[0]["piloto"],
                    "equipo": suyas[0]["equipo"],
                    "vueltas_limpias": len(suyas),
                    "edad_min": min(f["edad_neumatico"] for f in suyas),
                    "edad_max": max(f["edad_neumatico"] for f in suyas),
                    "mejor_vuelta": _redondear(min(f["lap_duration"] for f in suyas)),
                    "n_stints": len({f["stint_number"] for f in suyas}),
                    "pendiente_seg_por_vuelta": _redondear(ajuste[1]),
                }
            )

        edades = [[f["edad_neumatico"], f["vueltas_restantes"]] for f in del_compuesto]
        tiempos = [f["lap_duration"] for f in del_compuesto]

        # M0 — la especificación anterior: un solo intercepto para los 20 pilotos. Se conserva
        # solo para poder mostrar cuánto movía el sesgo de composición.
        m0 = _regresion(edades, tiempos)

        pilotos_clave = [f["driver_number"] for f in del_compuesto]

        # M1 — la cifra oficial: un intercepto por piloto, para separar la degradación PURA del
        # efecto del combustible. OJO con la identificación: el combustible solo se reconoce
        # gracias a la variación ENTRE stints del mismo piloto. Si en un compuesto ningún piloto
        # corrió dos stints, el intercepto por piloto equivale al intercepto por stint, y dentro
        # de un stint edad + vueltas_restantes es CONSTANTE: el sistema queda singular y la
        # degradación pura NO es estimable con esta carrera. _efectos_fijos devuelve None ahí.
        m1 = _efectos_fijos(pilotos_clave, edades, tiempos)

        # M1n — un intercepto por piloto y solo la edad: la pendiente NETA, que es lo que se ve
        # en pista (neumático gastándose y carro aligerándose a la vez). Siempre estimable, y es
        # la única cifra disponible cuando M1 no se identifica.
        m1n = _efectos_fijos(pilotos_clave, [[f["edad_neumatico"]] for f in del_compuesto], tiempos)

        # M2 — control, NO cifra de degradación: un intercepto por stint y sin término de
        # combustible. Dentro de un stint, edad + vueltas_restantes es CONSTANTE, así que meter
        # las dos cosas a la vez volvería el sistema singular; la pendiente de M2 mezcla
        # neumático y combustible a propósito. Si m2 ≈ m1.edad − m1.combustible, la estructura
        # de M1 es consistente y el agrupamiento por stint no estaba inventando la pendiente.
        m2 = _efectos_fijos(
            [(f["driver_number"], f["stint_number"]) for f in del_compuesto],
            [[f["edad_neumatico"]] for f in del_compuesto],
            tiempos,
        )

        degradacion = m1["coeficientes"][0] if m1 else None
        error_est = m1["errores"][0] if m1 else None
        combustible = m1["coeficientes"][1] if m1 else None
        neta = m1n["coeficientes"][0] if m1n else None
        error_neta = m1n["errores"][0] if m1n else None
        ajuste_base = m1 or m1n

        # Ritmo base de cada piloto con neumático nuevo, evaluado a la mitad de carrera típica
        # del compuesto para que la cifra sea un tiempo de vuelta legible y comparable entre
        # pilotos. Es el insumo del modelo de la fase 2 (ritmo_base + pendiente × edad).
        if ajuste_base:
            # Si el combustible está identificado, el intercepto se evalúa a la mitad de carrera
            # típica del compuesto para que quede un tiempo de vuelta legible; si no, el
            # intercepto de M1n ya es el tiempo con neumático nuevo en condiciones promedio.
            corrimiento = (
                combustible * statistics.median([f["vueltas_restantes"] for f in del_compuesto])
                if combustible is not None
                else 0.0
            )
            for fila in por_piloto:
                if fila["compound"] != compuesto:
                    continue
                alfa = ajuste_base["interceptos"].get(fila["driver_number"])
                if alfa is not None:
                    fila["ritmo_base_neumatico_nuevo"] = _redondear(alfa + corrimiento)

        por_edad: dict[int, list[float]] = {}
        for f in del_compuesto:
            por_edad.setdefault(f["edad_neumatico"], []).append(f["lap_duration"])

        # Una pendiente negativa y estadísticamente nítida NO es un neumático que se recupera:
        # es la pista gomándose (los tiempos bajan para todos) metiéndose en el coeficiente.
        usada = degradacion if m1 is not None else neta
        error_usado = error_est if m1 is not None else error_neta
        advertencia = None
        if usada is not None and error_usado and usada < 0 and abs(usada) > 1.96 * error_usado:
            advertencia = (
                "Pendiente NEGATIVA y distinta de cero: este compuesto aparece mejorando con la "
                "edad del neumático. Eso no es físico. Casi siempre es evolución de la pista "
                "(se goma y los tiempos bajan para todos) o una muestra chica concentrada al "
                "final de la carrera. Repórtalo como NO interpretable, no como degradación "
                "negativa, y no lo uses para recomendar estrategia."
            )

        stints_del_compuesto = {(f["driver_number"], f["stint_number"]) for f in del_compuesto}
        resultado[compuesto] = {
            "vueltas_limpias": len(del_compuesto),
            "stints": len(stints_del_compuesto),
            # --- la cifra oficial: degradación PURA del neumático, sin el aligeramiento ---
            "degradacion_seg_por_vuelta": _redondear(degradacion),
            "error_estandar": _redondear(error_est),
            "intervalo_95": _intervalo(degradacion, error_est),
            "efecto_combustible_seg_por_vuelta_restante": _redondear(combustible),
            "combustible_identificado": m1 is not None,
            "nota_identificacion": None if m1 is not None else (
                "En esta carrera ningún piloto usó este compuesto en dos stints distintos. Con un "
                "intercepto por piloto, la edad del neumático y las vueltas restantes pasan a ser "
                "la misma variable (dentro de un stint su suma es constante), así que el sistema es "
                "singular: la degradación PURA no es estimable aquí y el efecto del combustible "
                "tampoco. Usa la pendiente neta y dilo explícitamente en el informe."
            ),
            # --- pendiente NETA: neumático y aligeramiento juntos, que es lo que se ve en pista ---
            "degradacion_neta_seg_por_vuelta": _redondear(neta),
            "error_estandar_neta": _redondear(error_neta),
            "intervalo_95_neta": _intervalo(neta, error_neta),
            "r2_dentro_del_piloto": _redondear(ajuste_base["r2"]) if ajuste_base else None,
            "pilotos_en_el_ajuste": ajuste_base["grupos"] if ajuste_base else None,
            # --- cuánto movía el sesgo que tenía el modelo anterior (un solo intercepto) ---
            "sin_efectos_fijos_seg_por_vuelta": _redondear(m0[1]) if m0 else None,
            "sin_efectos_fijos_neta": _redondear(m0[1] - m0[2]) if m0 else None,
            "sesgo_de_composicion": (
                _redondear(m0[1] - degradacion) if m0 and degradacion is not None else None
            ),
            "sesgo_de_composicion_neta": (
                _redondear(m0[1] - m0[2] - neta) if m0 and neta is not None else None
            ),
            # --- pendientes piloto por piloto ---
            "pilotos_con_pendiente": len(pendientes),
            "pendiente_mediana_seg_por_vuelta": _redondear(statistics.median(pendientes)) if pendientes else None,
            "pendiente_min": _redondear(min(pendientes)) if pendientes else None,
            "pendiente_max": _redondear(max(pendientes)) if pendientes else None,
            # --- control interno, no es degradación ---
            "diagnostico_por_stint": {
                "pendiente_neta_observada": _redondear(m2["coeficientes"][0]) if m2 else None,
                "esperada_si_m1_es_consistente": (
                    _redondear(degradacion - combustible)
                    if degradacion is not None and combustible is not None
                    else None
                ),
                "stints_en_el_ajuste": m2["grupos"] if m2 else None,
                "nota": "Mezcla neumático y combustible a propósito (dentro de un stint los dos "
                        "son la misma variable). No la reportes como degradación.",
            },
            "advertencia": advertencia,
            "mediana_por_edad": [
                {"edad": edad, "n": len(ts), "mediana_seg": _redondear(statistics.median(ts))}
                for edad, ts in sorted(por_edad.items())
                if len(ts) >= 3
            ],
            # Concluyente = hay muestra Y la cifra que sí se identificó se distingue del cero.
            "concluyente": (
                len(del_compuesto) >= 20
                and len(pendientes) >= 3
                and usada is not None
                and error_usado
                and abs(usada) > 1.96 * error_usado
                and advertencia is None
            ),
        }

    duraciones = [p.get("lane_duration") for p in sesion["paradas"] if isinstance(p.get("lane_duration"), (int, float))]
    # El filtro ritmo_atipico excluye vueltas POR SER LENTAS, que es justo la señal de un
    # neumático acabado: es selección sobre la variable dependiente. Aquí no se cambia el filtro,
    # se mide su sesgo para poder declararlo.
    edades_limpias = sorted(f["edad_neumatico"] for f in limpias)
    atipicas = [
        f["edad_neumatico"]
        for f in filas
        if f["motivo_exclusion"] == "ritmo_atipico" and isinstance(f["edad_neumatico"], int)
    ]
    corte_q3 = statistics.quantiles(edades_limpias, n=4)[2] if len(edades_limpias) >= 4 else None
    sesgo_filtro = {
        "vueltas_excluidas": len(atipicas),
        "porcentaje_de_las_analizables": _redondear(100 * len(atipicas) / (len(atipicas) + len(limpias)), 1)
        if atipicas or limpias
        else None,
        "edad_mediana_de_las_excluidas": _redondear(statistics.median(atipicas)) if atipicas else None,
        "edad_mediana_de_las_limpias": _redondear(statistics.median(edades_limpias)) if edades_limpias else None,
        "excluidas_en_el_cuartil_de_mas_edad": (
            sum(1 for e in atipicas if e >= corte_q3) if corte_q3 is not None else None
        ),
        "nota": "El filtro bota vueltas por ser lentas, que es exactamente lo que hace un "
                "neumático acabado. Si las excluidas se concentran en edades altas, la "
                "degradación reportada está sesgada HACIA ABAJO: es un piso, no un promedio.",
    }

    mediana_parada = statistics.median(duraciones) if duraciones else None

    archivo = None
    if por_piloto:
        nombre = args.get("nombre_archivo") or f"f1_{sesion.get('location') or sesion['session_key']}_{sesion.get('year')}_degradacion"
        archivo = _escribir_csv(
            nombre,
            por_piloto,
            ["compound", "driver_number", "piloto", "equipo", "vueltas_limpias", "n_stints",
             "edad_min", "edad_max", "mejor_vuelta", "pendiente_seg_por_vuelta",
             "ritmo_base_neumatico_nuevo"],
        )

    return ok(
        {
            "sesion": {
                "session_key": sesion.get("session_key"),
                "year": sesion.get("year"),
                "circuito": sesion.get("circuit_short_name"),
                "location": sesion.get("location"),
                "vueltas_de_carrera": sesion["ultima_vuelta"],
            },
            "metodo": {
                "unidad": "segundos de tiempo de vuelta por cada vuelta de edad del neumático",
                "vueltas_usadas": len(limpias),
                "umbral_ritmo": umbral,
                "min_vueltas_por_piloto": minimo,
                "modelo": "tiempo_de_vuelta = intercepto_del_piloto + b1 * edad_neumatico + "
                          "b2 * vueltas_restantes. b1 es la degradación; el intercepto por piloto "
                          "(efectos fijos, resueltos por centrado dentro del piloto) impide que la "
                          "lentitud del carro se le cobre al neumático.",
                "edad_neumatico": "Vueltas ya rodadas por el juego, igual que tyre_age_at_start de "
                                  "OpenF1 (0 = juego nuevo). La edad 0 nunca sobrevive al filtrado "
                                  "porque la primera vuelta de cada stint sale de pits o es la "
                                  "vuelta 1 de la carrera: la edad mínima observable es 1.",
                "limitacion_del_error_estandar": "Es el error clásico. Las vueltas de un mismo "
                                                 "stint están correlacionadas, así que el error real "
                                                 "es MAYOR que el reportado. Con varias carreras "
                                                 "habrá que agruparlo por stint.",
                "advertencia": "Pérdida de ritmo, no desgaste físico. Una sola carrera y un solo circuito no generalizan.",
            },
            "sesgo_ritmo_atipico": sesgo_filtro,
            "por_compuesto": resultado,
            "costo_de_parar": {
                "mediana_lane_duration_seg": _redondear(mediana_parada) if mediana_parada else None,
                "nota": "Compara esta cifra con la pendiente: te dice cuántas vueltas de degradación 'paga' una parada.",
            },
            "archivo": archivo,
        }
    )


# =========================================================================== #
# 5. SERVIDOR MCP
# =========================================================================== #


COLUMNAS_TEMPORADA = ["year", "circuito", "fecha"] + COLUMNAS_VUELTAS

COLUMNAS_INDICE_TEMPORADA = [
    "orden", "session_key", "year", "fecha", "pais", "circuito", "location", "tipo",
    "vueltas_de_carrera", "vueltas_totales", "vueltas_limpias", "porcentaje_limpias",
    "pilotos", "paradas", "mediana_lane_duration_seg", "compuestos", "lluvia", "nota",
]


@tool(
    "construir_temporada",
    "Construye la TABLA DE VUELTAS LIMPIAS DE UNA TEMPORADA COMPLETA: busca todas las "
    "carreras del año, le aplica a cada una el mismo cruce y las mismas 7 reglas de "
    "exclusión que tabla_vueltas, y escribe UN solo CSV con todas las vueltas de todas las "
    "carreras (con year, circuito y fecha en cada fila, que es lo que permite meter un "
    "efecto fijo por carrera) más un CSV índice con una fila por carrera. Devuelve el "
    "resumen por carrera, los totales por compuesto y —clave para medir degradación con "
    "varias carreras— en cuántas carreras el efecto del combustible es IDENTIFICABLE por "
    "compuesto, es decir dónde algún piloto hizo dos o más stints del mismo compuesto. "
    "Primera corrida: unos 5 minutos (una temporada son ~145 peticiones y el tope son 30 "
    "por minuto). Las siguientes salen de la caché en segundos; si se corta a medio camino, "
    "vuelve a llamarla y lo ya descargado no se vuelve a pedir. Usa max_carreras para una "
    "prueba corta.",
    {
        "type": "object",
        "properties": {
            "year": {"type": "integer", "description": "Temporada, ej. 2024 (OpenF1 gratuito: desde 2023)"},
            "tipo": {"type": "string", "description": "session_name: 'Race' (por defecto) o 'Sprint'"},
            "umbral_ritmo": {"type": "number", "minimum": 1.0, "maximum": 1.5, "description": "Tolerancia de ritmo, por defecto 1.07"},
            "max_carreras": {"type": "integer", "minimum": 1, "description": "Tope de carreras a procesar (para probar sin bajar la temporada entera)"},
            "desde": {"type": "integer", "minimum": 1, "description": "Empezar en la carrera N del calendario (1 = la primera)"},
            "csv_por_carrera": {"type": "boolean", "description": "Además del CSV de la temporada, uno por carrera (por defecto no)"},
            "nombre_archivo": {"type": "string", "description": "Base de los CSV sin extensión (por defecto f1_temporada_<año>)"},
        },
        "required": ["year"],
    },
    annotations=ESCRIBE,
)
async def construir_temporada(args: dict[str, Any]) -> dict[str, Any]:
    try:
        year = int(args["year"])
    except (KeyError, TypeError, ValueError):
        return error("year debe ser un número entero, ej. 2024 (OpenF1 gratuito tiene de 2023 en adelante).")
    umbral = float(args.get("umbral_ritmo") or UMBRAL_RITMO)
    tipo = str(args.get("tipo") or "Race").strip()
    desde = max(1, int(args.get("desde") or 1))
    tope = int(args.get("max_carreras") or 0)

    antes = dict(CACHE.resumen())
    try:
        sesiones = await _pedir("sessions", f"year={year}&session_name={tipo.replace(' ', '%20')}")
    except ErrorDatos as e:
        return error(str(e))
    sesiones = [s for s in sesiones if not s.get("is_cancelled")]
    sesiones.sort(key=lambda s: str(s.get("date_start") or ""))
    if not sesiones:
        return error(f"OpenF1 no tiene sesiones '{tipo}' de {year}. Revisa el año (gratuito: 2023+) y el tipo.")

    seleccion = sesiones[desde - 1:]
    if tope:
        seleccion = seleccion[:tope]
    if not seleccion:
        return error(f"'desde={desde}' se sale del calendario: {year} tiene {len(sesiones)} carreras de tipo {tipo}.")

    todas: list[dict[str, Any]] = []
    indice: list[dict[str, Any]] = []
    saltadas: list[dict[str, Any]] = []
    por_compuesto: dict[str, dict[str, Any]] = {}

    for posicion, s in enumerate(seleccion, start=desde):
        clave = s.get("session_key")
        etiqueta = f"{s.get('circuit_short_name') or s.get('location')} ({str(s.get('date_start'))[:10]})"
        print(f"[temporada] {posicion}/{len(sesiones)} {etiqueta} …", file=sys.stderr, flush=True)
        try:
            sesion, filas = await _construir_vueltas(int(clave), umbral)
        except (ErrorDatos, TypeError, ValueError) as e:
            saltadas.append({"session_key": clave, "carrera": etiqueta, "motivo": str(e)[:200]})
            continue

        circuito = sesion.get("circuit_short_name") or sesion.get("location")
        fecha = str(sesion.get("date_start"))[:10]
        for f in filas:
            f["year"], f["circuito"], f["fecha"] = sesion.get("year"), circuito, fecha
        todas.extend(filas)

        limpias = [f for f in filas if f["limpia"]]
        # Stints por par piloto-compuesto: con dos o más, la variación ENTRE stints del mismo
        # piloto identifica el efecto del combustible. Con uno solo, no es separable del desgaste.
        stints_por_par: dict[tuple[Any, Any], set[Any]] = {}
        for f in limpias:
            stints_por_par.setdefault((f["driver_number"], f["compound"]), set()).add(f["stint_number"])
        compuestos_aqui: dict[str, int] = {}
        for f in limpias:
            compuestos_aqui[f["compound"]] = compuestos_aqui.get(f["compound"], 0) + 1
        for compuesto, vueltas in compuestos_aqui.items():
            acumulado = por_compuesto.setdefault(
                compuesto,
                {"vueltas_limpias": 0, "carreras": 0, "carreras_con_combustible_identificable": 0, "circuitos": []},
            )
            acumulado["vueltas_limpias"] += vueltas
            acumulado["carreras"] += 1
            identificable = any(
                len(st) >= 2 for (_, c), st in stints_por_par.items() if c == compuesto
            )
            if identificable:
                acumulado["carreras_con_combustible_identificable"] += 1
            else:
                acumulado["circuitos"].append(f"{circuito} (sin 2º stint)")

        duraciones = [p.get("lane_duration") for p in sesion["paradas"] if isinstance(p.get("lane_duration"), (int, float))]
        try:
            clima = await _pedir("weather", f"session_key={sesion['session_key']}")
        except ErrorDatos:
            clima = []
        nota = []
        porcentaje = round(100 * len(limpias) / len(filas), 1) if filas else 0.0
        if porcentaje < 60:
            nota.append("cobertura baja")
        if any(c.get("rainfall") for c in clima):
            nota.append("lluvia")
        if len(sesion["neutralizadas"]) > 10:
            nota.append(f"{len(sesion['neutralizadas'])} vueltas neutralizadas")

        fila_indice = {
            "orden": posicion,
            "session_key": sesion.get("session_key"),
            "year": sesion.get("year"),
            "fecha": fecha,
            "pais": sesion.get("country_name"),
            "circuito": circuito,
            "location": sesion.get("location"),
            "tipo": sesion.get("session_name"),
            "vueltas_de_carrera": sesion["ultima_vuelta"],
            "vueltas_totales": len(filas),
            "vueltas_limpias": len(limpias),
            "porcentaje_limpias": porcentaje,
            "pilotos": len({f["driver_number"] for f in filas}),
            "paradas": len(sesion["paradas"]),
            "mediana_lane_duration_seg": _redondear(statistics.median(duraciones)) if duraciones else None,
            "compuestos": "|".join(f"{c}:{n}" for c, n in sorted(compuestos_aqui.items(), key=lambda kv: -kv[1])),
            "lluvia": any(c.get("rainfall") for c in clima),
            "nota": ", ".join(nota),
        }
        indice.append(fila_indice)
        if args.get("csv_por_carrera"):
            _escribir_csv(f"f1_{circuito}_{year}_vueltas", filas, COLUMNAS_VUELTAS)

    if not indice:
        return error(
            "Ninguna carrera se pudo construir. Motivos: "
            + "; ".join(f"{s['carrera']}: {s['motivo']}" for s in saltadas[:5])
        )

    base = nombre_archivo_seguro(args.get("nombre_archivo") or f"f1_temporada_{year}_{tipo}")
    archivo_vueltas = _escribir_csv(f"{base}_vueltas", todas, COLUMNAS_TEMPORADA)
    archivo_indice = _escribir_csv(f"{base}_carreras", indice, COLUMNAS_INDICE_TEMPORADA)

    limpias_total = sum(f["vueltas_limpias"] for f in indice)
    ahora = CACHE.resumen()
    advertencias = []
    if saltadas:
        advertencias.append(
            f"{len(saltadas)} sesiones sin datos usables en OpenF1: "
            + "; ".join(f"{s['carrera']}" for s in saltadas[:6])
        )
    if len(indice) < len(sesiones):
        siguiente = desde + len(seleccion)
        falta_cola = siguiente <= len(sesiones)
        advertencias.append(
            f"Se procesaron {len(indice)} de {len(sesiones)} carreras del calendario"
            + (f"; quedan sin empezar de la {siguiente} en adelante (desde={siguiente})" if falta_cola else "")
            + (
                f"; {len(saltadas)} se cayeron a mitad de camino. Vuelve a llamar la herramienta IGUAL "
                f"(mismos argumentos): las {len(indice)} que ya salieron vienen de la caché sin pedirle "
                f"nada a OpenF1, así que solo se reintentan las que faltan."
                if saltadas else "."
            )
        )
    for compuesto, datos in por_compuesto.items():
        if datos["carreras_con_combustible_identificable"] == 0:
            n = datos["carreras"]
            advertencias.append(
                f"{compuesto}: en ninguna de las {n} {'carrera' if n == 1 else 'carreras'} procesadas "
                f"hay un piloto con dos stints del compuesto. Juntando SOLO estas carreras, el efecto "
                f"del combustible no es identificable y la degradación pura del compuesto no es "
                f"estimable; hace falta alguna carrera donde sí se repita el compuesto."
            )
    if "mojado" not in "".join(advertencias) and not any(f["lluvia"] for f in indice):
        advertencias.append("Ninguna carrera con lluvia: la línea base solo vale para seco.")

    return ok(
        {
            "temporada": {
                "year": year,
                "tipo": tipo,
                "carreras_en_el_calendario": len(sesiones),
                "carreras_procesadas": len(indice),
                "rango": f"{indice[0]['circuito']} → {indice[-1]['circuito']}",
                "umbral_ritmo_aplicado": umbral,
            },
            "totales": {
                "vueltas_totales": len(todas),
                "vueltas_limpias": limpias_total,
                "porcentaje_limpias": round(100 * limpias_total / len(todas), 1) if todas else 0.0,
                "pilotos_distintos": len({f["driver_number"] for f in todas}),
            },
            "por_compuesto": {
                c: {
                    "vueltas_limpias": d["vueltas_limpias"],
                    "carreras": d["carreras"],
                    "carreras_con_combustible_identificable": d["carreras_con_combustible_identificable"],
                    "carreras_sin_segundo_stint": d["circuitos"][:8],
                }
                for c, d in sorted(por_compuesto.items(), key=lambda kv: -kv[1]["vueltas_limpias"])
            },
            "por_carrera": indice,
            "sesiones_saltadas": saltadas,
            "peticiones": {
                "a_la_red": LIMITADOR.peticiones,
                "segundos_esperando_el_limite": round(LIMITADOR.segundos_esperados, 1),
                "reintentos_por_429": LIMITADOR.reintentos_429,
                "servidas_por_cache": ahora["aciertos"] - antes["aciertos"],
                "backend_cache": ahora["backend"],
            },
            "archivos": {"vueltas": archivo_vueltas, "indice_de_carreras": archivo_indice},
            "advertencias": advertencias,
        }
    )


def crear_servidor_f1():
    """👉 TALLER: si creas una herramienta nueva, defínela arriba con @tool y agrégala aquí."""
    return create_sdk_mcp_server(
        name="f1",
        version="1.0.0",
        tools=[
            buscar_sesiones,
            consultar_openf1,
            exportar_openf1_csv,
            tabla_vueltas,
            construir_temporada,
            degradacion_por_compuesto,
        ],
    )


if __name__ == "__main__":
    from comun import probar  # modo prueba: llamar herramientas sin agente

    try:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parent / ".env")
    except ImportError:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    sys.exit(asyncio.run(probar(sys.argv[1:], crear_servidor_f1())))
