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
import bisect
import csv
import math
import statistics
import sys
import time
from collections import deque
from datetime import datetime, timedelta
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
# Una vuelta se descarta si pasa de la MEDIANA DE SU PROPIO STINT por más de este tanto.
# Antes la regla era 107 % del mejor tiempo del piloto en TODA la carrera, y comparar contra
# el mejor de la carrera es comparar contra otra carrera: en una de piso mojado al principio
# y seco después, o con un safety car temprano, el mejor propio se fija en condiciones que no
# son las de la vuelta que se juzga. La mediana del propio stint es la referencia local.
# El 1 % se eligió midiendo SOLO 2024 y 2025 y se confirmó una vez contra 2026 (etapa 8b):
# partiendo los pilotos de cada carrera en dos mitades al azar, las dos mitades concuerdan
# mejor con esta regla que con la del 107 % —en HARD 2026, 15 de 16 carreras, p = 0,0005—.
# No le corta la cola al stint: de los 6.121 cortes, el 34,8 % cae en el tercio final del stint
# contra el 33,4 % de las 59.723 vueltas evaluables, y la posición mediana de un corte es 0,44
# del stint contra 0,50 de todas. Comparar edades crudas engaña —las cortadas tienen edad
# mediana más alta porque los stints largos aportan casi todos los cortes y casi todas las
# vueltas viejas—; la posición dentro del propio stint es la comparación que corresponde.
EXCESO_DE_RITMO = 0.01
MIN_VUELTAS_PARA_MEDIANA = 5   # con menos vueltas el stint no tiene mediana que valga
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


async def _pedir(
    endpoint: str,
    filtros: str,
    csv_plano: bool = False,
    timeout: float = 90.0,
    fin_sesion: str | None = None,
):
    """GET a OpenF1. Devuelve una lista de filas (o el texto CSV). Lanza ErrorDatos legible.

    `fin_sesion` es el `date_end` de la sesión a la que pertenece el dato, cuando el que
    llama lo sabe: decide si la entrada de caché vence en 1 h (carrera recién corrida, que
    OpenF1 todavía completa) o nunca (dato histórico).
    """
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
            raise ErrorDatos(
                "OpenF1 tardó demasiado. Filtra por session_key y, si hace falta, por driver_number."
            ) from None
        except httpx.HTTPError as e:
            raise ErrorDatos(f"No se pudo conectar a OpenF1 ({type(e).__name__}).") from e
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
        raise ErrorDatos("OpenF1 no devolvió JSON válido.") from None
    if not isinstance(filas, list):
        raise ErrorDatos(f"Respuesta inesperada de OpenF1: {str(filas)[:200]}")
    await CACHE.guardar(clave, filas, endpoint, fin_sesion)
    return filas


def _a_fecha(valor: Any) -> datetime | None:
    """Fecha ISO de OpenF1 a datetime. Devuelve None en vez de reventar si viene rara."""
    if not valor:
        return None
    try:
        return datetime.fromisoformat(str(valor))
    except (TypeError, ValueError):
        return None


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


def _minimos_cuadrados(
    X: list[list[float]],
    ys: list[float],
    gl_absorbidos: int = 0,
    conglomerados: list[Any] | None = None,
) -> dict | None:
    """MCO sobre una matriz de diseño ya construida: coeficientes, error estándar y R².

    `gl_absorbidos` son los grados de libertad que consumieron los efectos fijos quitados
    por centrado: no aparecen como columnas de X, pero sí se estimaron. Sin descontarlos
    el error estándar sale optimista.

    `conglomerados` activa el error estándar AGRUPADO. El error clásico supone que las
    vueltas son independientes entre sí, y no lo son: las de un mismo stint comparten el
    juego de neumáticos, la carga de combustible, el estado de la pista y la decisión de
    manejo del piloto. Tratarlas como 900 observaciones independientes cuando en realidad
    son 40 stints infla la precisión aparente y angosta el intervalo. Pasando la etiqueta
    de stint de cada vuelta, el error se calcula con la fórmula sandwich agrupada: se
    permite correlación arbitraria DENTRO de cada stint y se supone independencia ENTRE
    stints, que es el supuesto defendible.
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
    inversa: list[list[float] | None] = [
        _resolver(A, [1.0 if i == j else 0.0 for i in range(k)]) for j in range(k)
    ]
    errores: list[float | None] = [
        (sigma2 * col[j]) ** 0.5 if col is not None and col[j] > 0 else None
        for j, col in enumerate(inversa)
    ]

    resultado = {
        "coeficientes": coeficientes,
        "errores": errores,
        "errores_clasicos": list(errores),
        "r2": 1 - ssr / sst if sst > 0 else None,
        "n": n,
        "gl": gl,
        "conglomerados": None,
    }

    if conglomerados is not None and None not in inversa:
        # Sandwich agrupado: Var = (X'X)^-1 · [suma_g (X_g' u_g)(X_g' u_g)'] · (X'X)^-1.
        # El "pan" es la inversa de X'X y la "carne" son los puntajes sumados dentro de cada
        # grupo: por eso tolera cualquier correlación interna sin modelarla.
        residuos = [ys[i] - sum(coeficientes[j] * X[i][j] for j in range(k)) for i in range(n)]
        puntajes: dict[Any, list[float]] = {}
        for i in range(n):
            s = puntajes.setdefault(conglomerados[i], [0.0] * k)
            for j in range(k):
                s[j] += X[i][j] * residuos[i]
        g = len(puntajes)
        if g > k + 1:
            carne = [[sum(s[a] * s[b] for s in puntajes.values()) for b in range(k)] for a in range(k)]
            # Corrección de muestra chica, la misma de Stata: G/(G-1) · (n-1)/(n-k-absorbidos).
            c = (g / (g - 1)) * ((n - 1) / max(gl, 1))
            agrupados: list[float | None] = []
            for j in range(k):
                var = c * sum(
                    inversa[j][a] * carne[a][b] * inversa[j][b] for a in range(k) for b in range(k)
                )
                agrupados.append(var ** 0.5 if var > 0 else None)
            resultado["errores"] = agrupados
            resultado["conglomerados"] = g
            # Con conglomerados los grados de libertad para el intervalo los manda G, no n.
            resultado["gl"] = g - 1

    return resultado


def _efectos_fijos(
    claves: list[Any],
    xs: list[list[float]],
    ys: list[float],
    min_por_grupo: int = 2,
    conglomerados: list[Any] | None = None,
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
        conglomerados=[conglomerados[i] for i in filas] if conglomerados is not None else None,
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


def _marcar_lentas_para_su_stint(filas: list[dict[str, Any]], exceso: float) -> None:
    """Descarta la vuelta que pasa de la mediana de su propio stint por más de 'exceso'.

    Función pura y sin red, a propósito: la aplica _construir_vueltas sobre datos de OpenF1
    y el mismo código la vuelve a aplicar sobre los CSV de temporada ya versionados
    (scripts/refiltrar_temporadas.py), así que no hay dos reglas que se puedan desalinear.

    Solo mira vueltas que ya pasaron los otros filtros: una vuelta de entrada a boxes no
    tiene por qué corromper la mediana con la que se juzga a sus vecinas.
    """
    stints: dict[tuple, list[dict[str, Any]]] = {}
    for f in filas:
        if f["limpia"] and f.get("stint_number") is not None and f.get("lap_duration"):
            stints.setdefault((f["driver_number"], f["stint_number"]), []).append(f)
    for grupo in stints.values():
        if len(grupo) < MIN_VUELTAS_PARA_MEDIANA:
            continue
        tope = statistics.median(g["lap_duration"] for g in grupo) * (1 + exceso)
        for g in grupo:
            if g["lap_duration"] > tope:
                g["limpia"], g["motivo_exclusion"] = False, "lenta_para_su_stint"


async def _construir_vueltas(session_key: int, exceso: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Cruza laps + stints + pit + drivers + race_control y marca cada vuelta como limpia o no."""
    sesiones = await _pedir("sessions", f"session_key={session_key}")
    if not sesiones:
        raise ErrorDatos(f"No existe la sesión {session_key}. Búscala con buscar_sesiones.")
    sesion = sesiones[0]

    # El date_end de la sesión decide el vencimiento en caché de todo lo que sigue: una
    # carrera de hace tres horas todavía la está completando OpenF1 (ver cache.ttl_de).
    fin = sesion.get("date_end")
    filtro = f"session_key={session_key}"
    laps = [_sin_segmentos(f) for f in await _pedir("laps", filtro, fin_sesion=fin)]
    if not laps:
        raise ErrorDatos(f"La sesión {session_key} no tiene vueltas en OpenF1 (sesión cancelada o sin datos).")
    stints = await _pedir("stints", filtro, fin_sesion=fin)
    paradas = await _pedir("pit", filtro, fin_sesion=fin)
    pilotos = await _pedir("drivers", filtro, fin_sesion=fin)
    control = await _pedir("race_control", filtro, fin_sesion=fin)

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
                "date_start": lap.get("date_start"),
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

    _marcar_lentas_para_su_stint(filas, exceso)

    sesion["ultima_vuelta"] = ultima_vuelta
    sesion["exceso_de_ritmo"] = exceso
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
    lineas = [linea for linea in str(texto).splitlines() if linea.strip()]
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
    "neutralizada_sc_o_bandera, sin_compuesto_en_stints, lenta_para_su_stint (pasa de la "
    "mediana de su propio stint por más de exceso_de_ritmo; la referencia es el propio "
    "stint y no el mejor tiempo de la carrera, que en una carrera mixta se fija en "
    "condiciones distintas a las de la vuelta que se juzga).",
    {
        "type": "object",
        "properties": {
            "session_key": {"type": "integer", "description": "De buscar_sesiones"},
            "nombre_archivo": {"type": "string", "description": "CSV de salida sin extensión (por defecto f1_<circuito>_<año>_vueltas)"},
            "exceso_de_ritmo": {"type": "number", "minimum": 0.002, "maximum": 0.1, "description": "Cuánto puede pasarse una vuelta de la mediana de SU PROPIO stint antes de descartarla, en tanto por uno. Por defecto 0.01 (=1%, unos 0,9 s en una vuelta de 90 s)"},
        },
        "required": ["session_key"],
    },
    annotations=ESCRIBE,
)
async def tabla_vueltas(args: dict[str, Any]) -> dict[str, Any]:
    try:
        exceso = float(args.get("exceso_de_ritmo") or EXCESO_DE_RITMO)
        sesion, filas = await _construir_vueltas(int(args["session_key"]), exceso)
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
                "exceso_de_ritmo_aplicado": exceso,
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
    "combustible a propósito: NO es una cifra de degradación); y 'sesgo_lentas_para_su_stint', que "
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
            "exceso_de_ritmo": {"type": "number", "minimum": 0.002, "maximum": 0.1, "description": "El mismo que usaste en tabla_vueltas (por defecto 0.01)"},
            "min_vueltas": {"type": "integer", "minimum": 3, "maximum": 30, "description": "Vueltas mínimas por piloto y compuesto para estimarle pendiente (por defecto 5)"},
            "nombre_archivo": {"type": "string", "description": "CSV de salida sin extensión"},
        },
        "required": ["session_key"],
    },
    annotations=ESCRIBE,
)
async def degradacion_por_compuesto(args: dict[str, Any]) -> dict[str, Any]:
    try:
        exceso = float(args.get("exceso_de_ritmo") or EXCESO_DE_RITMO)
        minimo = int(args.get("min_vueltas") or MIN_VUELTAS_COMPUESTO)
        sesion, filas = await _construir_vueltas(int(args["session_key"]), exceso)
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
    # El filtro lenta_para_su_stint excluye vueltas POR SER LENTAS, que es justo la señal de un
    # neumático acabado: es selección sobre la variable dependiente. Aquí no se cambia el filtro,
    # se mide su sesgo para poder declararlo. Medido sobre las tres temporadas, la regla no
    # carga contra el final del stint —34,8 % de los cortes en el tercio final contra 33,4 % de
    # las vueltas evaluables—, pero eso es un promedio: en una carrera suelta puede no serlo.
    # Ojo con este campo: compara EDADES crudas, y la edad está confundida con el largo del
    # stint. Que las cortadas salgan más viejas no prueba sesgo; lo que lo probaría es que se
    # concentraran al final de su propio stint, y no lo hacen.
    edades_limpias = sorted(f["edad_neumatico"] for f in limpias)
    atipicas = [
        f["edad_neumatico"]
        for f in filas
        if f["motivo_exclusion"] == "lenta_para_su_stint" and isinstance(f["edad_neumatico"], int)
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
                "exceso_de_ritmo": exceso,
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
            "sesgo_lentas_para_su_stint": sesgo_filtro,
            "por_compuesto": resultado,
            "costo_de_parar": {
                "mediana_lane_duration_seg": _redondear(mediana_parada) if mediana_parada else None,
                "nota": "Compara esta cifra con la pendiente: te dice cuántas vueltas de degradación 'paga' una parada.",
            },
            "archivo": archivo,
        }
    )




def _chi2_cola(q: float, gl: int) -> float | None:
    """P(chi2_gl > q), por la transformación de Wilson-Hilferty.

    Aproximación, no valor exacto: evita traer scipy a un proyecto que corre con la stdlib.
    Es buena para gl >= 3, que es el caso de interés (decenas de carreras). Se usa solo para
    decir si la dispersión entre circuitos es atribuible al azar del muestreo, nunca para
    publicar un valor p con tres decimales.
    """
    if gl < 1 or q < 0:
        return None
    z = ((q / gl) ** (1 / 3) - (1 - 2 / (9 * gl))) / ((2 / (9 * gl)) ** 0.5)
    return _redondear(0.5 * math.erfc(z / (2 ** 0.5)), 4)


def _pendiente_fe(
    claves: list[Any], x: list[float], y: list[float], conglomerados: list[Any] | None = None
) -> tuple[float, float | None] | None:
    """Pendiente de y sobre x con un intercepto por grupo. Devuelve (pendiente, error)."""
    ajuste = _efectos_fijos(claves, [[v] for v in x], y, conglomerados=conglomerados)
    if ajuste is None:
        return None
    return ajuste["coeficientes"][0], ajuste["errores"][0]


COLUMNAS_MULTICARRERA = [
    "session_key", "year", "circuito", "compound", "vueltas_limpias", "stints",
    "pilotos_con_dos_stints", "identificable_sola", "degradacion_neta_seg_por_vuelta",
    "error_neta", "acople_restantes_por_edad", "degradacion_pura_impuesta",
    "error_pura_impuesta", "degradacion_pura_local", "error_pura_local", "combustible_local",
]


def _veredicto_imposicion(
    comparables: int, dentro: int, mediana: float | None, pendiente: float | None
) -> str:
    """¿Se puede reportar como PURA la pendiente de una carrera que no identificaba sola?

    La prueba es exigente a propósito: compara contra el intervalo LOCAL, que es angosto.
    Pasarla con 70% de las carreras y un sesgo mediano menor a la cuarta parte de la
    pendiente es lo que se pide para llamar 'pura' a una cifra impuesta.
    """
    if comparables < 3:
        return (
            f"SIN EVIDENCIA: solo {comparables} carrera(s) servían para comparar. No hay con qué "
            "validar la imposición. Reporta 'degradacion_neta_seg_por_vuelta' y di que la pura no "
            "se pudo verificar."
        )
    fraccion = dentro / comparables
    sesgo = abs(mediana or 0.0)
    tope = 0.25 * abs(pendiente) if pendiente else 0.0
    if fraccion >= 0.7 and tope and sesgo <= tope:
        return (
            f"DEFENDIBLE: {dentro}/{comparables} carreras coinciden dentro de su intervalo y el "
            f"sesgo mediano ({sesgo:.3f}) es chico frente a la pendiente ({abs(pendiente):.3f}). "
            "Puedes reportar 'degradacion_pura_impuesta' como pura, diciendo que el coeficiente "
            "por vuelta restante es un promedio del calendario."
        )
    return (
        f"NO VALIDADA: solo {dentro}/{comparables} carreras coinciden dentro de su intervalo"
        + (f" y el sesgo mediano es {sesgo:.3f} frente a una pendiente de {abs(pendiente):.3f}" if pendiente else "")
        + ". NO llames pura a 'degradacion_pura_impuesta': repórtala como aproximada, cita "
        "'degradacion_neta_seg_por_vuelta' como la cifra medida, y explica que el efecto por "
        "vuelta restante no es igual en todos los circuitos."
    )


def _fila_compacta(fila: dict[str, Any]) -> dict[str, Any]:
    """Lo minimo para decidir y reportar. El CSV guarda las 16 columnas completas.

    Una temporada son ~22 carreras por 3 compuestos: con la fila entera el resultado
    pasa de MAX_CARACTERES y se recorta a la mitad, que es peor que resumir a propósito.
    """
    compacta = {
        "session_key": fila["session_key"],
        "circuito": fila["circuito"],
        "vueltas_limpias": fila["vueltas_limpias"],
        "degradacion_pura_impuesta": fila["degradacion_pura_impuesta"],
        "intervalo_95_pura": fila["intervalo_95_pura"],
    }
    if fila["degradacion_pura_local"] is not None:
        compacta["degradacion_pura_local"] = fila["degradacion_pura_local"]
    return compacta


@tool(
    "degradacion_multicarrera",
    "Estima la degradación de cada compuesto usando VARIAS carreras a la vez, y es la única "
    "herramienta que puede dar una degradación PURA en carreras donde una sola carrera no "
    "alcanza.\n"
    "Por qué existe: en un compuesto donde ningún piloto hizo dos stints, "
    "degradacion_por_compuesto devuelve 'combustible_identificado: false' y la degradación pura "
    "no es estimable, porque dentro de un stint la edad del neumático y las vueltas restantes "
    "son la misma variable. Esta herramienta estima el efecto del combustible UNA SOLA VEZ con "
    "todas las carreras juntas (donde sí hay pilotos que repitieron compuesto) y se lo IMPONE a "
    "cada carrera. Así cada circuito recupera su pendiente pura.\n"
    "Qué reportar: 'por_compuesto[X].degradacion_promedio_seg_por_vuelta' es el promedio del "
    "calendario, con error estándar AGRUPADO POR STINT (no por vuelta: las vueltas de un stint "
    "no son observaciones independientes). 'por_carrera' trae la pendiente de cada circuito con "
    "su intervalo. Reporta siempre el intervalo, y si cruza el cero di que esa carrera no "
    "identificó degradación.\n"
    "Lo más importante del resultado está en dos bloques:\n"
    "1. 'validacion_del_metodo' compara, SOLO en las carreras donde el combustible sí se "
    "identificaba por sí solo, la pendiente estimada localmente contra la estimada imponiendo "
    "el coeficiente común. Si las dos coinciden, imponerlo es defendible; si no, la cifra "
    "impuesta no se puede reportar como pura. LEE ESTO ANTES DE USAR NINGUNA CIFRA.\n"
    "2. 'heterogeneidad_entre_circuitos' dice si la diferencia de pendientes entre circuitos es "
    "real o es ruido de muestreo (Q, I2 y tau). Si I2 es alto, NO existe 'la degradación del "
    "duro': existe la de cada circuito, y promediarlas es engañoso. Dilo así en el informe.\n"
    "Guarda un CSV con una fila por carrera y compuesto, con las 16 columnas completas; 'por_carrera' viene resumido para que el resultado quepa, y con 'detalle_por_carrera: true' trae todas las columnas (sirve con pocas carreras, no con la temporada entera).\n"
    "OJO, y esto hay que decirlo en el informe: sigue siendo pérdida de ritmo por edad del "
    "neumático, no desgaste físico medido. Y 'efecto_combustible_seg_por_vuelta_restante' no es "
    "solo combustible: las vueltas restantes bajan mientras la pista se engoma, así que ese "
    "coeficiente mezcla el carro que se aligera con la pista que mejora. El aligeramiento sí es "
    "parecido en todos los circuitos; la evolución de pista NO lo es, y por eso en circuitos de "
    "mucho engomado la pendiente neta puede salir negativa. Mira siempre "
    "'validacion_del_metodo.veredicto' antes de llamar pura a una cifra impuesta.",
    {
        "type": "object",
        "properties": {
            "session_keys": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 2,
                "description": "Las carreras a juntar (de buscar_sesiones). Si lo omites, usa 'year'.",
            },
            "year": {"type": "integer", "description": "Alternativa a session_keys: la temporada completa, ej. 2024"},
            "tipo": {"type": "string", "description": "Con 'year': session_name, 'Race' por defecto"},
            "exceso_de_ritmo": {"type": "number", "minimum": 0.002, "maximum": 0.1, "description": "El mismo de tabla_vueltas (0.01 por defecto)"},
            "min_vueltas_carrera": {"type": "integer", "minimum": 10, "maximum": 200, "description": "Vueltas limpias mínimas de un compuesto en una carrera para darle pendiente propia (30 por defecto)"},
            "max_carreras": {"type": "integer", "minimum": 2, "description": "Tope de carreras, para probar sin bajar la temporada entera"},
            "detalle_por_carrera": {"type": "boolean", "description": "Todas las columnas en 'por_carrera' en vez del resumen. Con más de 8 carreras el resultado se recorta: usa el CSV (por defecto no)"},
            "nombre_archivo": {"type": "string", "description": "CSV de salida sin extensión"},
        },
    },
    annotations=ESCRIBE,
)
async def degradacion_multicarrera(args: dict[str, Any]) -> dict[str, Any]:
    exceso = float(args.get("exceso_de_ritmo") or EXCESO_DE_RITMO)
    minimo_carrera = int(args.get("min_vueltas_carrera") or 30)
    completo = bool(args.get("detalle_por_carrera"))
    tope = int(args.get("max_carreras") or 0)

    claves = args.get("session_keys") or []
    if claves:
        try:
            claves = [int(k) for k in claves]
        except (TypeError, ValueError):
            return error("session_keys debe ser una lista de enteros (de buscar_sesiones).")
    elif args.get("year"):
        tipo = str(args.get("tipo") or "Race").strip()
        try:
            sesiones = await _pedir("sessions", f"year={int(args['year'])}&session_name={tipo.replace(' ', '%20')}")
        except (ErrorDatos, TypeError, ValueError) as e:
            return error(str(e))
        sesiones = [s for s in sesiones if not s.get("is_cancelled")]
        sesiones.sort(key=lambda s: str(s.get("date_start") or ""))
        claves = [s["session_key"] for s in sesiones if s.get("session_key")]
        if not claves:
            return error(f"OpenF1 no tiene sesiones '{tipo}' de {args['year']}. Gratuito: 2023 en adelante.")
    else:
        return error("Pasa 'session_keys' (al menos 2) o 'year'. Con una sola carrera usa degradacion_por_compuesto.")

    if tope:
        claves = claves[:tope]
    if len(claves) < 2:
        return error("Hacen falta al menos 2 carreras: con una sola, usa degradacion_por_compuesto.")

    antes = dict(CACHE.resumen())
    carreras: list[dict[str, Any]] = []
    saltadas: list[dict[str, Any]] = []
    for posicion, clave in enumerate(claves, start=1):
        print(f"[multicarrera] {posicion}/{len(claves)} session_key={clave} ...", file=sys.stderr, flush=True)
        try:
            sesion, filas = await _construir_vueltas(clave, exceso)
        except ErrorDatos as e:
            saltadas.append({"session_key": clave, "motivo": str(e)[:160]})
            continue
        limpias = [f for f in filas if f["limpia"] and isinstance(f["edad_neumatico"], int)]
        if not limpias:
            saltadas.append({"session_key": clave, "motivo": "ninguna vuelta limpia con edad de neumatico"})
            continue
        carreras.append({"sesion": sesion, "limpias": limpias})

    if len(carreras) < 2:
        return error(
            f"Solo {len(carreras)} de {len(claves)} carreras quedaron utilizables, y hacen falta 2. "
            f"Revisa 'saltadas': {saltadas[:3]}"
        )

    compuestos = sorted({f["compound"] for c in carreras for f in c["limpias"]})
    por_compuesto: dict[str, Any] = {}
    filas_csv: list[dict[str, Any]] = []

    for compuesto in compuestos:
        obs: list[tuple[dict[str, Any], dict[str, Any]]] = [
            (c["sesion"], f) for c in carreras for f in c["limpias"] if f["compound"] == compuesto
        ]
        if len(obs) < 50:
            por_compuesto[compuesto] = {
                "vueltas_limpias": len(obs),
                "nota": "Menos de 50 vueltas limpias en todo el conjunto: no se estima nada.",
            }
            continue

        # Efecto fijo por CARRERA y PILOTO a la vez: un intercepto para cada combinación.
        # Absorbe de un golpe el circuito (un Monza es más rápido que un Hungaroring), el carro
        # y el clima del día. Lo que queda para identificar las pendientes es la variación
        # dentro de la carrera de un mismo piloto, que es exactamente lo que se busca.
        fe = [(s["session_key"], f["driver_number"]) for s, f in obs]
        # Conglomerado = stint. Las vueltas de un stint comparten juego, carga y estado de
        # pista: tratarlas como independientes angosta el intervalo de mentira.
        stint = [(s["session_key"], f["driver_number"], f["stint_number"]) for s, f in obs]
        edades = [[f["edad_neumatico"], f["vueltas_restantes"]] for _, f in obs]
        tiempos = [f["lap_duration"] for _, f in obs]

        juntado = _efectos_fijos(fe, edades, tiempos, conglomerados=stint)
        sin_fe = _regresion(edades, tiempos)

        pendiente = juntado["coeficientes"][0] if juntado else None
        err_pendiente = juntado["errores"][0] if juntado else None
        combustible = juntado["coeficientes"][1] if juntado else None
        err_combustible = juntado["errores"][1] if juntado else None

        # --- carrera por carrera, imponiendo el combustible común -----------------------
        # pendiente_pura(b) = pendiente(y sobre edad) - b * pendiente(restantes sobre edad),
        # las dos con intercepto por piloto DENTRO de la carrera. Es una identidad exacta del
        # MCO, no una aproximación: por eso se puede imponer b sin reajustar el modelo entero.
        detalle: list[dict[str, Any]] = []
        for c in carreras:
            suyas = [f for f in c["limpias"] if f["compound"] == compuesto]
            if len(suyas) < minimo_carrera:
                continue
            pilotos = [f["driver_number"] for f in suyas]
            stints_locales = [(f["driver_number"], f["stint_number"]) for f in suyas]
            edad = [float(f["edad_neumatico"]) for f in suyas]
            restantes = [float(f["vueltas_restantes"]) for f in suyas]
            y = [f["lap_duration"] for f in suyas]

            neta = _pendiente_fe(pilotos, edad, y, conglomerados=stints_locales)
            if neta is None:
                continue
            # Cuánto cae 'vueltas_restantes' por cada vuelta de edad, dentro del piloto. Si todo
            # fuera un solo stint valdría -1 exacto; con dos stints se aparta de -1, y ese
            # apartamiento es justo lo que vuelve identificable el combustible.
            acople = _pendiente_fe(pilotos, edad, restantes)
            if acople is None:
                continue
            b_r = acople[0]

            pura = neta[0] - (combustible * b_r if combustible is not None else 0.0)
            # Error por el método delta: la pendiente impuesta hereda la incertidumbre de b.
            # Supone independencia entre el b del conjunto y la pendiente de esta carrera; la
            # carrera aporta ~1/N al b, así que el supuesto es aceptable pero no exacto.
            err_pura = None
            if neta[1] is not None and err_combustible is not None:
                err_pura = (neta[1] ** 2 + (b_r * err_combustible) ** 2) ** 0.5

            pares: dict[Any, set] = {}
            for f in suyas:
                pares.setdefault(f["driver_number"], set()).add(f["stint_number"])
            con_dos = sum(1 for st in pares.values() if len(st) >= 2)
            local = _efectos_fijos(
                pilotos,
                [[f["edad_neumatico"], f["vueltas_restantes"]] for f in suyas],
                y,
                conglomerados=stints_locales,
            )

            fila = {
                "session_key": c["sesion"].get("session_key"),
                "year": c["sesion"].get("year"),
                "circuito": c["sesion"].get("circuit_short_name") or c["sesion"].get("location"),
                "compound": compuesto,
                "vueltas_limpias": len(suyas),
                "stints": len(set(stints_locales)),
                "pilotos_con_dos_stints": con_dos,
                "identificable_sola": local is not None,
                "degradacion_neta_seg_por_vuelta": _redondear(neta[0]),
                "error_neta": _redondear(neta[1]),
                "acople_restantes_por_edad": _redondear(b_r),
                "degradacion_pura_impuesta": _redondear(pura),
                "error_pura_impuesta": _redondear(err_pura),
                "intervalo_95_pura": _intervalo(pura, err_pura),
                "degradacion_pura_local": _redondear(local["coeficientes"][0]) if local else None,
                "error_pura_local": _redondear(local["errores"][0]) if local else None,
                "combustible_local": _redondear(local["coeficientes"][1]) if local else None,
            }
            detalle.append(fila)
            filas_csv.append(fila)

        # --- ¿imponer el combustible reproduce lo que ya se medía solo? ------------------
        comparables = [d for d in detalle if d["identificable_sola"] and d["degradacion_pura_local"] is not None]
        diferencias = [d["degradacion_pura_impuesta"] - d["degradacion_pura_local"] for d in comparables]
        dentro = sum(
            1
            for d in comparables
            if d["error_pura_local"]
            and abs(d["degradacion_pura_impuesta"] - d["degradacion_pura_local"]) <= 1.96 * d["error_pura_local"]
        )
        mediana_dif = statistics.median(diferencias) if diferencias else None
        validacion = {
            "carreras_comparables": len(comparables),
            "diferencia_mediana_seg_por_vuelta": _redondear(mediana_dif),
            "diferencia_absoluta_maxima": _redondear(max(abs(x) for x in diferencias)) if diferencias else None,
            "coinciden_dentro_del_intervalo_95": f"{dentro}/{len(comparables)}" if comparables else None,
            "veredicto": _veredicto_imposicion(len(comparables), dentro, mediana_dif, pendiente),
        }

        # --- ¿es el mismo neumático en todos los circuitos? ----------------------------
        utiles = [d for d in detalle if d["error_pura_impuesta"]]
        heterogeneidad: dict[str, Any] = {"carreras_con_pendiente": len(utiles)}
        if len(utiles) >= 3:
            pesos = [1 / d["error_pura_impuesta"] ** 2 for d in utiles]
            valores = [d["degradacion_pura_impuesta"] for d in utiles]
            suma_p = sum(pesos)
            media_p = sum(w * v for w, v in zip(pesos, valores, strict=True)) / suma_p
            q = sum(w * (v - media_p) ** 2 for w, v in zip(pesos, valores, strict=True))
            gl = len(utiles) - 1
            tau2 = max(0.0, (q - gl) / (suma_p - sum(w * w for w in pesos) / suma_p))
            heterogeneidad |= {
                "promedio_ponderado_seg_por_vuelta": _redondear(media_p),
                "Q": _redondear(q, 1),
                "gl": gl,
                "p_aprox": _chi2_cola(q, gl),
                "I2_por_ciento": _redondear(100 * max(0.0, (q - gl) / q), 1) if q > 0 else None,
                "tau_seg_por_vuelta": _redondear(tau2 ** 0.5),
                "rango_observado": [_redondear(min(valores)), _redondear(max(valores))],
                "circuito_mas_suave": min(utiles, key=lambda d: d["degradacion_pura_impuesta"])["circuito"],
                "circuito_mas_duro": max(utiles, key=lambda d: d["degradacion_pura_impuesta"])["circuito"],
                "nota": "Q muy por encima de sus grados de libertad, o I2 alto, significa que la "
                        "diferencia entre circuitos NO es ruido de muestreo. En ese caso 'la "
                        "degradación del compuesto' no es un número solo: tau es la desviación "
                        "típica REAL entre circuitos y es la que hay que citar junto al promedio.",
            }

        por_compuesto[compuesto] = {
            "vueltas_limpias": len(obs),
            "carreras": len({s["session_key"] for s, _ in obs}),
            "stints": len(set(stint)),
            "degradacion_promedio_seg_por_vuelta": _redondear(pendiente),
            "error_estandar_agrupado_por_stint": _redondear(err_pendiente),
            "intervalo_95": _intervalo(pendiente, err_pendiente),
            "error_estandar_por_vuelta_ingenuo": _redondear(juntado["errores_clasicos"][0]) if juntado else None,
            "stints_en_el_conglomerado": juntado["conglomerados"] if juntado else None,
            "efecto_combustible_seg_por_vuelta_restante": _redondear(combustible),
            "error_combustible": _redondear(err_combustible),
            "combustible_identificado": juntado is not None,
            "grupos_carrera_piloto": juntado["grupos"] if juntado else None,
            "r2_dentro_del_grupo": _redondear(juntado["r2"]) if juntado else None,
            "sin_efectos_fijos_seg_por_vuelta": _redondear(sin_fe[1]) if sin_fe else None,
            "sesgo_de_composicion": (
                _redondear(sin_fe[1] - pendiente) if sin_fe and pendiente is not None else None
            ),
            "validacion_del_metodo": validacion,
            "heterogeneidad_entre_circuitos": heterogeneidad,
            "por_carrera": [
                fila if completo else _fila_compacta(fila)
                for fila in sorted(
                    detalle,
                    key=lambda d: (
                        d["degradacion_pura_impuesta"] is None,
                        d["degradacion_pura_impuesta"] or 0.0,
                    ),
                )
            ],
        }

    archivo = None
    if filas_csv:
        anos = sorted({str(f["year"]) for f in filas_csv})
        nombre = args.get("nombre_archivo") or f"f1_multicarrera_{'_'.join(anos)}_degradacion"
        archivo = _escribir_csv(nombre, filas_csv, COLUMNAS_MULTICARRERA)

    despues = CACHE.resumen()
    return ok(
        {
            "carreras_usadas": len(carreras),
            "carreras_pedidas": len(claves),
            "saltadas": saltadas or None,
            "calendario": [
                {
                    "session_key": c["sesion"].get("session_key"),
                    "year": c["sesion"].get("year"),
                    "circuito": c["sesion"].get("circuit_short_name") or c["sesion"].get("location"),
                    "vueltas_limpias": len(c["limpias"]),
                }
                for c in carreras
            ],
            "metodo": {
                "unidad": "segundos de tiempo de vuelta por cada vuelta de edad del neumático",
                "modelo_juntado": "tiempo = intercepto_de_(carrera, piloto) + b1 * edad_neumatico + "
                                  "b2 * vueltas_restantes. El intercepto por carrera y piloto absorbe el "
                                  "circuito, el carro y el día; b1 y b2 se identifican con la variación "
                                  "dentro de la carrera de cada piloto.",
                "modelo_por_carrera": "pendiente_pura = pendiente(tiempo sobre edad) - b2 * pendiente("
                                      "vueltas_restantes sobre edad), las dos con intercepto por piloto "
                                      "dentro de la carrera. Es una identidad del MCO: imponer b2 equivale "
                                      "a reajustar el modelo con ese coeficiente fijo.",
                "error_estandar": "Agrupado por stint (sandwich). Las vueltas de un stint comparten juego, "
                                  "carga y estado de pista; tratarlas como independientes angosta el "
                                  "intervalo de mentira. Se reporta al lado el error ingenuo por vuelta "
                                  "para que se vea la diferencia.",
                "lo_que_sigue_sin_resolverse": "La evolución de la pista a lo largo de la carrera (se goma y "
                                               "los tiempos bajan para todos) sigue sin modelarse, y empuja "
                                               "las pendientes HACIA ABAJO. Y el filtro de ritmo atípico "
                                               "excluye vueltas por ser lentas, que es la señal de un "
                                               "neumático acabado: las cifras son un piso.",
                "advertencia": "Pérdida de ritmo por edad del neumático, no desgaste físico medido.",
            },
            "peticiones": {
                "a_la_red": LIMITADOR.peticiones,
                "servidas_por_cache": despues["aciertos"] - antes.get("aciertos", 0),
                "backend_cache": despues["backend"],
            },
            "por_compuesto": por_compuesto,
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
            "exceso_de_ritmo": {"type": "number", "minimum": 0.002, "maximum": 0.1, "description": "Tolerancia de ritmo, por defecto 0.01"},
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
    exceso = float(args.get("exceso_de_ritmo") or EXCESO_DE_RITMO)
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
            sesion, filas = await _construir_vueltas(int(clave), exceso)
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
                "exceso_de_ritmo_aplicado": exceso,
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


COLUMNAS_PARADAS = [
    "session_key", "circuito", "driver_number", "piloto", "equipo", "vuelta_entrada",
    "marcada_neutralizada_sin_efecto",
    "compuesto_saliente", "compuesto_entrante", "lane_duration", "pit_duration",
    "bajo_neutralizacion", "referencia_entrada", "referencia_salida",
    "ritmo_referencia_antes", "ritmo_referencia_despues",
    "tiempo_entrada", "tiempo_salida", "tiempo_calentamiento", "perdida_entrada",
    "perdida_salida", "perdida_calentamiento", "costo_neto_seg",
    "costo_neto_con_calentamiento", "diferencia_con_lane_duration",
    "ganancia_por_vuelta_tras_parar", "vueltas_para_amortizar", "amortiza_antes_del_final",
    "gap_antes_de_entrar", "gap_en_la_salida", "gap_en_el_calentamiento", "salio_en_trafico",
    "motivo_no_calculable",
]

UMBRAL_TRAFICO = 1.5     # segundos al carro de adelante: por debajo de esto se pierde carga aerodinámica
VENTANA_REFERENCIA = 5   # vueltas limpias a cada lado: más ancha mete aligeramiento, más angosta mete ruido


def _resumen_distribucion(valores: list[float]) -> dict[str, Any]:
    """Mediana antes que promedio: una parada con bandera roja encima no debe mover la cifra."""
    if not valores:
        return {"paradas": 0}
    ordenados = sorted(valores)
    def cuantil(q: float) -> float:
        if len(ordenados) == 1:
            return ordenados[0]
        pos = q * (len(ordenados) - 1)
        bajo = int(pos)
        alto = min(bajo + 1, len(ordenados) - 1)
        return ordenados[bajo] + (pos - bajo) * (ordenados[alto] - ordenados[bajo])
    return {
        "paradas": len(valores),
        "mediana_seg": _redondear(statistics.median(ordenados), 2),
        "promedio_seg": _redondear(statistics.fmean(ordenados), 2),
        "p25_seg": _redondear(cuantil(0.25), 2),
        "p75_seg": _redondear(cuantil(0.75), 2),
        "minimo_seg": _redondear(ordenados[0], 2),
        "maximo_seg": _redondear(ordenados[-1], 2),
    }


@tool(
    "costo_neto_de_parada",
    "Calcula cuánto tiempo pierde DE VERDAD cada parada en boxes, comparando la vuelta de "
    "entrada y la de salida contra el ritmo propio del piloto, y no con 'lane_duration'.\n"
    "Por qué existe: 'lane_duration' es el tiempo en el carril de boxes, que NO es el tiempo "
    "neto perdido frente a quien no paró, y ese dato no está en la API. El costo neto es lo que "
    "necesita cualquier cálculo de undercut o de ventana de parada; 'lane_duration' no sirve "
    "para eso. El resultado trae 'contra_lane_duration' para que compares las dos cifras y "
    "reportes la diferencia en vez de confundirlas.\n"
    "Cómo lo mide, para que lo expliques así en el informe: la referencia del piloto son sus "
    "hasta 5 vueltas limpias previas DENTRO DEL MISMO STINT para la vuelta de entrada, y sus "
    "hasta 5 vueltas limpias del stint nuevo (saltándose la de salida y la de calentamiento) "
    "para la de salida. Costo neto = (entrada − referencia antes) + (salida − referencia "
    "después). La vuelta de calentamiento va APARTE, porque es neumático frío y no carril de "
    "boxes.\n"
    "Tres bloques que hay que leer antes de usar las cifras:\n"
    "1. 'distribucion' separa las paradas en carrera normal de las hechas bajo safety car o "
    "VSC, y las mide con referencias distintas a propósito: las normales contra el ritmo propio "
    "del piloto, y las de neutralización contra el ritmo del CAMPO en esa misma vuelta (la "
    "mediana de los que no estaban en boxes). Bajo safety car el ritmo propio de carrera no "
    "existe, así que compararlo contra él no mide el costo de parar. 'referencia_entrada' y "
    "'referencia_salida' dicen cuál se usó en cada parada. NUNCA promedies las dos poblaciones "
    "juntas.\n"
    "2. 'perfil_de_vueltas' es lo que necesita un simulador: cuánto se pierde en la vuelta de "
    "entrada, en la de salida y en la de calentamiento, por separado.\n"
    "3. 'no_calculables' dice cuántas paradas se quedaron sin referencia (parada en la vuelta 2, "
    "doble parada seguida, stint demasiado corto). Si son muchas, dilo: la mediana sale de menos "
    "paradas de las que tuvo la carrera. El motivo 'sin_ritmo_de_campo' es el de una vuelta en "
    "que paró media parrilla o hubo bandera roja: ahí no queda nadie con quien comparar y la "
    "parada se descarta a propósito, no por un error.\n"
    "4. Con 'marcar_trafico' aparece el bloque 'trafico': cuántas paradas salieron a menos de "
    "1,5 s del carro de adelante y cómo cambia eso la ganancia por vuelta. Sin ese bloque NO "
    "puedes decir si un undercut funcionó: una parada barata que devuelve al piloto detrás de "
    "otro carro no gana nada.\n"
    "5. 'advertencias' trae en texto lo que no se puede reportar como si fuera firme. Si viene "
    "lleno, cítalo.\n"
    "Sesgo conocido, decláralo: la referencia de 5 vueltas se toma con el carro más pesado que "
    "en la vuelta de entrada, así que el costo neto queda subestimado en el orden de 0,1-0,2 s "
    "(cinco vueltas de aligeramiento). No se corrige aquí. Y 'ganancia_por_vuelta_tras_parar' "
    "mezcla el neumático nuevo con el carro más liviano y la pista más engomada: no la llames "
    "ganancia del neumático.",
    {
        "type": "object",
        "properties": {
            "session_key": {"type": "integer", "description": "La carrera (de buscar_sesiones)"},
            "exceso_de_ritmo": {"type": "number", "minimum": 0.002, "maximum": 0.1, "description": "El mismo de tabla_vueltas (0.01 por defecto): define qué vuelta cuenta como referencia limpia"},
            "umbral_neutralizacion": {"type": "number", "minimum": 1.0, "maximum": 2.0, "description": "Cuánto más lento que lo normal tiene que ir el campo para contar como neutralización de verdad (1.15 por defecto)"},
            "marcar_trafico": {"type": "boolean", "description": "Cruza 'intervals' para medir el gap al carro de adelante en la vuelta previa, la de salida y la de calentamiento. Cuesta una petición extra de ~25.000 filas por carrera: pídelo solo si vas a usar el tráfico"},
            "nombre_archivo": {"type": "string", "description": "CSV de salida sin extensión"},
        },
        "required": ["session_key"],
    },
    annotations=ESCRIBE,
)
async def costo_neto_de_parada(args: dict[str, Any]) -> dict[str, Any]:
    exceso = float(args.get("exceso_de_ritmo") or EXCESO_DE_RITMO)
    umbral_neutro = float(args.get("umbral_neutralizacion") or 1.15)
    try:
        sesion, filas = await _construir_vueltas(int(args["session_key"]), exceso)
    except (ErrorDatos, TypeError, ValueError) as e:
        return error(str(e))

    circuito = sesion.get("circuit_short_name") or sesion.get("location")
    neutralizadas = set(sesion.get("neutralizadas") or [])
    por_vuelta = {(f["driver_number"], f["lap_number"]): f for f in filas}

    # Tráfico: el gap al carro de ADELANTE en cada vuelta, de 'intervals'. Es opcional porque
    # 'intervals' trae ~25.000 filas por carrera (una muestra cada ~3 s) frente a las ~1.000 de
    # 'laps': se pide solo cuando se va a usar. La muestra se asigna a la vuelta cuya ventana
    # [date_start, date_start + lap_duration) la contiene, y se resume con la MEDIANA de la
    # vuelta: el mínimo lo marca cualquier instante de frenada y el promedio lo arrastra un
    # valor suelto.
    gap_por_vuelta: dict[tuple[Any, int], float] = {}
    if args.get("marcar_trafico"):
        muestras = await _pedir(
            "intervals", f"session_key={int(args['session_key'])}", fin_sesion=sesion.get("date_end")
        )
        por_piloto: dict[Any, list[tuple[datetime, float]]] = {}
        for m in muestras:
            intervalo = m.get("interval")
            if not isinstance(intervalo, (int, float)):
                continue           # el líder no tiene carro adelante: viene en null
            momento = _a_fecha(m.get("date"))
            if momento is not None:
                por_piloto.setdefault(m.get("driver_number"), []).append((momento, float(intervalo)))
        for numero, serie in por_piloto.items():
            serie.sort()
            tiempos = [t for t, _ in serie]
            for f in filas:
                if f["driver_number"] != numero or not f["lap_duration"]:
                    continue
                arranque = _a_fecha(f.get("date_start"))
                if arranque is None:
                    continue
                final = arranque + timedelta(seconds=f["lap_duration"])
                i = bisect.bisect_left(tiempos, arranque)
                j = bisect.bisect_left(tiempos, final)
                if j > i:
                    gap_por_vuelta[(numero, f["lap_number"])] = statistics.median(
                        v for _, v in serie[i:j]
                    )

    def gap_de(numero: Any, numero_vuelta: int) -> float | None:
        valor = gap_por_vuelta.get((numero, numero_vuelta))
        return _redondear(valor, 2) if valor is not None else None
    # Para la REFERENCIA sigue sin servir el filtro 'limpia' de tabla_vueltas, aunque en la
    # etapa 8b haya dejado de ser el 107 % del mejor de la carrera: la regla nueva descarta la
    # vuelta que pasa de la mediana de su propio stint, y la referencia de una parada necesita
    # justo las vueltas de alrededor, lentas incluidas, o el stint se queda sin con qué
    # comparar —en Silverstone 2024, con el filtro viejo, dejaba 1 parada de 45 calculable—.
    # Aquí la regla es otra: vale cualquier vuelta cronometrada del mismo stint que no sea
    # de entrada, de salida, la primera, ni una vuelta en que el campo iba frenado.
    utilizables_de: dict[Any, list[dict[str, Any]]] = {}

    # Ritmo del CAMPO en cada vuelta: mediana de los que NO estaban entrando ni saliendo de
    # boxes. Es la referencia correcta bajo safety car, donde el ritmo propio de carrera deja
    # de existir: comparar una vuelta de SC contra el ritmo de carrera del piloto no mide el
    # costo de parar, mide la diferencia entre ir a ritmo de SC y ir a ritmo de carrera.
    campo: dict[int, float] = {}
    por_numero_de_vuelta: dict[int, list[float]] = {}
    for f in filas:
        if f["lap_duration"] and not f["is_pit_out_lap"] and not f["entrada_a_pits"] and f["lap_number"] != 1:
            por_numero_de_vuelta.setdefault(f["lap_number"], []).append(f["lap_duration"])
    for numero_vuelta, tiempos in por_numero_de_vuelta.items():
        if len(tiempos) >= 5:      # con menos de 5 carros la mediana del campo no dice nada
            campo[numero_vuelta] = statistics.median(tiempos)
    # Ritmo de referencia del campo: la mediana de la mitad más rápida de las vueltas. La
    # mediana a secas se contamina en una carrera con muchas vueltas de safety car, que es
    # justo cuando esto importa. El aligeramiento sesga esta cifra ~2 s; el umbral son ~13 s.
    ordenado_campo = sorted(campo.values())
    tipico = statistics.median(ordenado_campo[: max(1, len(ordenado_campo) // 2)]) if campo else None

    def campo_frenado(numero_vuelta: int) -> bool:
        """¿En esa vuelta iba TODO EL MUNDO lento? Se mide, no se cree.

        race_control marca amarillas locales igual que safety cars, y al revés: hay vueltas
        de cola de safety car que no quedan marcadas en la vuelta exacta. Confiar en la
        bandera produjo costos netos de 120 s en Yeda, comparando una vuelta tras el safety
        car contra el ritmo de carrera del piloto. Lo que decide es el reloj del campo.
        """
        if not tipico:
            return False
        return campo.get(numero_vuelta, 0) > umbral_neutro * tipico

    def sin_ritmo_de_campo(numero_vuelta: int) -> bool:
        """No hay con qué comparar esa vuelta: menos de 5 carros con tiempo fuera de boxes.

        Es lo que pasa en una bandera roja, donde todo el mundo entra al pit lane: la vuelta
        de la suspensión le queda a cada quien en cientos de segundos y nadie hace de
        referencia. Antes de este chequeo, Interlagos 2024 reportaba un costo neto de
        1.540 s con toda seriedad.
        """
        return numero_vuelta not in campo

    for f in filas:
        if (
            f["lap_duration"]
            and f["lap_number"] != 1
            and not f["is_pit_out_lap"]
            and not f["entrada_a_pits"]
            and not campo_frenado(f["lap_number"])
            and not sin_ritmo_de_campo(f["lap_number"])
        ):
            utilizables_de.setdefault(f["driver_number"], []).append(f)

    def referencia(numero: Any, stint: Any, desde: int | None, hasta: int | None) -> float | None:
        """Mediana de las vueltas utilizables del mismo stint en una ventana de vueltas."""
        if stint is None:
            return None
        suyas = [
            f for f in utilizables_de.get(numero, [])
            if f["stint_number"] == stint
            and (desde is None or f["lap_number"] >= desde)
            and (hasta is None or f["lap_number"] <= hasta)
        ]
        if len(suyas) < 2:
            return None
        suyas.sort(key=lambda f: f["lap_number"])
        tomadas = suyas[-VENTANA_REFERENCIA:] if hasta is not None else suyas[:VENTANA_REFERENCIA]
        return statistics.median(f["lap_duration"] for f in tomadas)

    detalle: list[dict[str, Any]] = []
    for parada in sesion.get("paradas") or []:
        numero, vuelta = parada.get("driver_number"), parada.get("lap_number")
        if not isinstance(vuelta, int):
            continue
        entrada = por_vuelta.get((numero, vuelta))
        salida = por_vuelta.get((numero, vuelta + 1))
        calentamiento = por_vuelta.get((numero, vuelta + 2))
        # El stint saliente se lee de la vuelta ANTERIOR a la de entrada, no de la de entrada.
        # OpenF1 no es consistente: en Hungría la vuelta de entrada queda en el stint viejo,
        # pero en Melbourne la parada de la vuelta 5 ya aparece con stint_number=2 (lap_start=5).
        # Leyéndola de la vuelta de entrada, las 4 vueltas previas quedaban en otro stint y la
        # referencia salía vacía: 33 de 36 paradas de Melbourne eran "sin_referencia_antes".
        previa = por_vuelta.get((numero, vuelta - 1))
        stint_viejo = (previa or entrada or {}).get("stint_number")
        stint_nuevo = (salida or {}).get("stint_number")

        def referencia_de_vuelta(
            numero_vuelta: int, stint: Any, hacia_atras: bool, piloto: Any = numero
        ) -> tuple[float | None, str]:
            if sin_ritmo_de_campo(numero_vuelta):
                return None, "sin_ritmo_de_campo"
            if campo_frenado(numero_vuelta):
                return campo[numero_vuelta], "campo_en_neutralizacion"
            if hacia_atras:
                return referencia(piloto, stint, None, numero_vuelta - 1), "propia_en_stint"
            return referencia(piloto, stint, numero_vuelta + 2, None), "propia_en_stint"

        ref_antes, cual_antes = referencia_de_vuelta(vuelta, stint_viejo, True)
        ref_despues, cual_despues = referencia_de_vuelta(vuelta + 1, stint_nuevo, False)
        ref_calentamiento = (
            campo.get(vuelta + 2) if campo_frenado(vuelta + 2) else ref_despues
        )

        motivo = ""
        if entrada is None or not entrada.get("lap_duration"):
            motivo = "sin_tiempo_en_la_vuelta_de_entrada"
        elif salida is None or not salida.get("lap_duration"):
            motivo = "sin_tiempo_en_la_vuelta_de_salida"
        elif ref_antes is None:
            # paró muy temprano, el stint no dejó 2 vueltas utilizables, o fue bandera roja
            motivo = "sin_referencia_antes" if cual_antes == "propia_en_stint" else cual_antes
        elif ref_despues is None:
            motivo = "sin_referencia_despues" if cual_despues == "propia_en_stint" else cual_despues

        fila = {
            "session_key": sesion.get("session_key"),
            "circuito": circuito,
            "driver_number": numero,
            "piloto": (entrada or salida or {}).get("piloto"),
            "equipo": (entrada or salida or {}).get("equipo"),
            "vuelta_entrada": vuelta,
            "compuesto_saliente": (entrada or {}).get("compound"),
            "compuesto_entrante": (salida or {}).get("compound"),
            "lane_duration": parada.get("lane_duration"),
            "pit_duration": parada.get("pit_duration"),
            "bajo_neutralizacion": campo_frenado(vuelta) or campo_frenado(vuelta + 1),
            "marcada_neutralizada_sin_efecto": (
                (vuelta in neutralizadas or (vuelta + 1) in neutralizadas)
                and not (campo_frenado(vuelta) or campo_frenado(vuelta + 1))
            ),
            "referencia_entrada": cual_antes,
            "referencia_salida": cual_despues,
            "ritmo_referencia_antes": _redondear(ref_antes, 2),
            "ritmo_referencia_despues": _redondear(ref_despues, 2),
            "tiempo_entrada": (entrada or {}).get("lap_duration"),
            "tiempo_salida": (salida or {}).get("lap_duration"),
            "tiempo_calentamiento": (calentamiento or {}).get("lap_duration"),
            "gap_antes_de_entrar": gap_de(numero, vuelta - 1),
            "gap_en_la_salida": gap_de(numero, vuelta + 1),
            "gap_en_el_calentamiento": gap_de(numero, vuelta + 2),
            "salio_en_trafico": (
                gap_de(numero, vuelta + 1) is not None and gap_de(numero, vuelta + 1) < UMBRAL_TRAFICO
            ) if gap_por_vuelta else None,
            "motivo_no_calculable": motivo or None,
        }

        if not motivo:
            perdida_entrada = entrada["lap_duration"] - ref_antes
            perdida_salida = salida["lap_duration"] - ref_despues
            neto = perdida_entrada + perdida_salida
            perdida_calentamiento = (
                calentamiento["lap_duration"] - ref_calentamiento
                if calentamiento and calentamiento.get("lap_duration") and ref_calentamiento
                else None
            )
            ganancia = ref_antes - ref_despues
            # Amortizar "en 2.634 vueltas" no es amortizar: sale de una ganancia de 0,01 s que es
            # ruido de medición. Solo cuenta si cabe en las vueltas que quedaban de carrera.
            restantes = (entrada or {}).get("vueltas_restantes")
            amortiza = neto / ganancia if ganancia > 0.05 else None
            # Un costo neto negativo (parar salió gratis, casi siempre bajo neutralización) no se
            # amortiza en "-67,1 vueltas": se amortizó de entrada. Dividir un neto negativo por una
            # ganancia positiva devolvía un número sin sentido que igual se marcaba como amortizado.
            if amortiza is not None and amortiza < 0:
                amortiza = 0.0
            if amortiza is not None and isinstance(restantes, int) and amortiza > restantes:
                amortiza = None
            fila |= {
                "perdida_entrada": _redondear(perdida_entrada, 2),
                "perdida_salida": _redondear(perdida_salida, 2),
                "perdida_calentamiento": _redondear(perdida_calentamiento, 2),
                "costo_neto_seg": _redondear(neto, 2),
                "costo_neto_con_calentamiento": _redondear(
                    neto + perdida_calentamiento if perdida_calentamiento is not None else None, 2
                ),
                "diferencia_con_lane_duration": _redondear(
                    neto - parada["lane_duration"] if parada.get("lane_duration") else None, 2
                ),
                "ganancia_por_vuelta_tras_parar": _redondear(ganancia, 2),
                # Con ganancia nula o negativa no se amortiza nunca: queda en None a propósito.
                "vueltas_para_amortizar": _redondear(amortiza, 1),
                "amortiza_antes_del_final": amortiza is not None,
            }
        detalle.append(fila)

    utiles = [d for d in detalle if d["motivo_no_calculable"] is None]
    if not utiles:
        return error(
            f"Ninguna de las {len(detalle)} paradas de la sesión {sesion.get('session_key')} tiene "
            "referencia utilizable. Revisa si la carrera tuvo bandera roja o si "
            f"'exceso_de_ritmo' ({exceso}) está dejando fuera demasiadas vueltas."
        )

    normales = [d for d in utiles if not d["bajo_neutralizacion"]]
    neutras = [d for d in utiles if d["bajo_neutralizacion"]]
    dist_normal = _resumen_distribucion([d["costo_neto_seg"] for d in normales])
    dist_neutra = _resumen_distribucion([d["costo_neto_seg"] for d in neutras])

    conlane = [d for d in normales if d["diferencia_con_lane_duration"] is not None]
    calentamientos = [d["perdida_calentamiento"] for d in normales if d["perdida_calentamiento"] is not None]
    amortizan = [d["vueltas_para_amortizar"] for d in normales if d["vueltas_para_amortizar"] is not None]

    no_calculables: dict[str, int] = {}
    for d in detalle:
        if d["motivo_no_calculable"]:
            no_calculables[d["motivo_no_calculable"]] = no_calculables.get(d["motivo_no_calculable"], 0) + 1

    # Tráfico: lo que importa no es el costo de la parada (el tráfico no se paga en la vuelta
    # de salida) sino la ganancia por vuelta DESPUÉS. Por eso se reportan las dos.
    bloque_trafico: dict[str, Any] | None = None
    if gap_por_vuelta:
        con_gap = [d for d in normales if d["gap_en_la_salida"] is not None]
        en_trafico = [d for d in con_gap if d["salio_en_trafico"]]
        libres = [d for d in con_gap if not d["salio_en_trafico"]]
        atascados = [d for d in detalle if d["gap_antes_de_entrar"] is not None and d["gap_antes_de_entrar"] < UMBRAL_TRAFICO]

        def mediana_de(grupo: list[dict[str, Any]], clave: str) -> float | None:
            valores = [d[clave] for d in grupo if d.get(clave) is not None]
            return _redondear(statistics.median(valores), 2) if valores else None

        bloque_trafico = {
            "umbral_seg": UMBRAL_TRAFICO,
            "paradas_con_gap_medido": len(con_gap),
            "salieron_en_trafico": len(en_trafico),
            "salieron_a_pista_libre": len(libres),
            "entraron_estando_atascados": len(atascados),
            "costo_neto_mediano_en_trafico_seg": mediana_de(en_trafico, "costo_neto_seg"),
            "costo_neto_mediano_a_pista_libre_seg": mediana_de(libres, "costo_neto_seg"),
            "ganancia_por_vuelta_en_trafico_seg": mediana_de(en_trafico, "ganancia_por_vuelta_tras_parar"),
            "ganancia_por_vuelta_a_pista_libre_seg": mediana_de(libres, "ganancia_por_vuelta_tras_parar"),
            "nota": "El tráfico casi no mueve el costo neto de la parada, y eso no es un error: "
                    "la vuelta de salida se paga en el carril de boxes, no detrás de otro carro. "
                    "Donde sí se ve es en 'ganancia_por_vuelta', que es lo que decide si el "
                    "undercut funciona. 'entraron_estando_atascados' dice cuántos pararon "
                    "estando a menos del umbral del carro de adelante, que suele ser el MOTIVO "
                    "de parar y no una consecuencia. El gap sale de 'intervals', que mide "
                    "contra el carro de adelante en la clasificación, no necesariamente contra "
                    "el que se ve por el espejo.",
        }

    advertencias: list[str] = []
    if len(normales) < 5:
        advertencias.append(
            f"Solo {len(normales)} paradas en carrera normal: la mediana de 'en_carrera_normal' es "
            "anecdótica, no la reportes como el costo de parar en este circuito."
        )
    if len(utiles) * 2 < len(detalle):
        advertencias.append(
            f"Se midieron {len(utiles)} de {len(detalle)} paradas: menos de la mitad. Di el "
            "porcentaje junto a la cifra; la carrera tuvo neutralizaciones o paradas en masa."
        )
    if no_calculables.get("sin_ritmo_de_campo"):
        advertencias.append(
            f"{no_calculables['sin_ritmo_de_campo']} paradas cayeron en vueltas donde menos de 5 "
            "carros tenían tiempo fuera de boxes (parada en masa o bandera roja): ahí no hay con "
            "qué comparar y se descartaron a propósito."
        )

    archivo = _escribir_csv(
        args.get("nombre_archivo") or f"f1_{circuito}_{sesion.get('year')}_paradas",
        detalle,
        COLUMNAS_PARADAS,
    )

    return ok(
        {
            "sesion": {
                "session_key": sesion.get("session_key"),
                "circuito": circuito,
                "year": sesion.get("year"),
                "vueltas_neutralizadas": len(neutralizadas),
            },
            "paradas": {
                "en_la_carrera": len(detalle),
                "con_costo_neto": len(utiles),
                "en_carrera_normal": len(normales),
                "bajo_neutralizacion": len(neutras),
            },
            "distribucion": {
                "en_carrera_normal": dist_normal,
                "bajo_neutralizacion": dist_neutra,
                "ahorro_de_parar_en_neutralizacion_seg": _redondear(
                    dist_normal.get("mediana_seg", 0) - dist_neutra["mediana_seg"], 2
                ) if dist_neutra.get("paradas") and dist_normal.get("paradas") else None,
                "nota": "Son dos poblaciones distintas y con referencias distintas: las paradas "
                        "en carrera normal se comparan contra el ritmo propio del piloto, y las "
                        "de neutralización contra el ritmo del CAMPO en esa misma vuelta, que es "
                        "lo único que tiene sentido cuando todos van detrás del safety car. Si "
                        "'bajo_neutralizacion' tiene pocas paradas, el ahorro es anecdótico y hay "
                        "que decirlo así.",
            },
            "contra_lane_duration": {
                "paradas_comparadas": len(conlane),
                "mediana_costo_neto_seg": dist_normal.get("mediana_seg"),
                "mediana_lane_duration_seg": _redondear(
                    statistics.median(d["lane_duration"] for d in conlane), 2
                ) if conlane else None,
                "diferencia_mediana_seg": _redondear(
                    statistics.median(d["diferencia_con_lane_duration"] for d in conlane), 2
                ) if conlane else None,
                "nota": "Diferencia negativa = el costo neto medido en pista es MENOR que el "
                        "tiempo en el carril. Es lo esperable: parte del carril se recorre en una "
                        "vuelta que de todas formas había que dar. Reporta las dos cifras.",
            },
            "perfil_de_vueltas": {
                "perdida_mediana_entrada_seg": _redondear(
                    statistics.median(d["perdida_entrada"] for d in normales), 2
                ) if normales else None,
                "perdida_mediana_salida_seg": _redondear(
                    statistics.median(d["perdida_salida"] for d in normales), 2
                ) if normales else None,
                "perdida_mediana_calentamiento_seg": _redondear(
                    statistics.median(calentamientos), 2
                ) if calentamientos else None,
                "vueltas_con_calentamiento_medido": len(calentamientos),
                "nota": "Esto es lo que necesita el simulador de la fase 3: el undercut se gana "
                        "justo en estas vueltas, que el análisis de degradación excluye.",
            },
            "amortizacion": {
                "ganancia_mediana_por_vuelta_seg": _redondear(
                    statistics.median(d["ganancia_por_vuelta_tras_parar"] for d in normales), 2
                ) if normales else None,
                "vueltas_para_amortizar_mediana": _redondear(statistics.median(amortizan), 1) if amortizan else None,
                "paradas_que_amortizan": len(amortizan),
                "paradas_que_no_amortizan_en_la_carrera": len(normales) - len(amortizan),
                "nota": "'vueltas_para_amortizar' queda en None cuando la ganancia por vuelta es "
                        "menor a 0,05 s o cuando la amortización no cabe en las vueltas que "
                        "quedaban: en los dos casos esa parada no se paga sola en esta carrera. "
                        "La ganancia mezcla neumático nuevo, carro más liviano y pista más "
                        "engomada. Sirve como cota superior de lo que aporta el neumático, no "
                        "como el aporte del neumático.",
            },
            "neutralizaciones": {
                "vueltas_marcadas_por_race_control": len(neutralizadas),
                "vueltas_en_que_el_campo_se_frenó_de_verdad": sum(1 for v in campo if campo_frenado(v)),
                "ritmo_tipico_del_campo_seg": _redondear(tipico, 2),
                "nota": "race_control marca amarillas locales igual que safety cars. Aquí se "
                        "exige que el campo haya ido al menos un 15 % más lento para tratar la "
                        "vuelta como neutralizada. Si las dos cifras no coinciden, dilo: hubo "
                        "banderas que no frenaron a nadie.",
            },
            "trafico": bloque_trafico,
            "no_calculables": no_calculables or None,
            "advertencias": advertencias or None,
            "archivo": archivo,
            "peticiones": CACHE.resumen(),
        }
    )


# =========================================================================== #
# 8. VALIDACIÓN DEJANDO CARRERAS AFUERA (etapa 8)
# =========================================================================== #

COLUMNAS_VALIDACION = [
    "session_key", "year", "circuito", "compound", "vueltas_evaluadas", "stints_evaluados",
    "stints_con_pendiente", "pendiente_observada", "error_pendiente_observada",
    "pendiente_calendario", "pendiente_circuito", "pendiente_encogida", "peso_al_circuito",
    "ediciones_del_circuito", "years_de_referencia",
    "mae_vuelta_sin_degradacion", "mae_vuelta_calendario", "mae_vuelta_circuito",
    "mae_vuelta_encogido", "mae_stint_sin_degradacion", "mae_stint_calendario",
    "mae_stint_circuito", "mae_stint_encogido", "error_carrera_calendario",
    "error_carrera_circuito", "error_carrera_encogido", "error_carrera_sin_degradacion",
    "ganador_en_la_carrera",
]

MIN_VUELTAS_STINT = 4            # un stint más corto no aporta nada a una pendiente
MIN_VUELTAS_STINT_PENDIENTE = 6  # y por debajo de esto su pendiente propia es puro ruido
MODELOS = ("sin_degradacion", "calendario", "circuito", "circuito_encogido")


def _vueltas_de_csv(rutas: list[Path]) -> list[dict[str, Any]]:
    """Lee vueltas limpias de los CSV de temporada ya construidos. No toca la red.

    Volver a pedirle 71 carreras a OpenF1 para validar es gastar la cuota en datos que ya
    están en el repo. El filtro de ritmo (EXCESO_DE_RITMO) quedó aplicado cuando se construyó
    el CSV: validar sobre otro umbral exige reconstruir la temporada, no releer el archivo.
    Reaplicarlo no necesita red —scripts/refiltrar_temporadas.py lo hace sobre el CSV— porque
    la regla solo mira el tiempo, el stint y la edad, y las tres columnas están guardadas.
    """
    filas: list[dict[str, Any]] = []
    for ruta in rutas:
        with ruta.open(encoding="utf-8-sig", newline="") as archivo:
            for cruda in csv.DictReader(archivo):
                if str(cruda.get("limpia", "")).strip().lower() not in ("true", "1", "si", "sí"):
                    continue
                compuesto = str(cruda.get("compound") or "").strip()
                if not compuesto:
                    continue
                try:
                    filas.append({
                        "session_key": int(cruda["session_key"]),
                        "year": int(cruda["year"]),
                        "circuito": str(cruda.get("circuito") or "").strip(),
                        "compound": compuesto,
                        "driver_number": int(cruda["driver_number"]),
                        "stint_number": int(cruda["stint_number"]),
                        "edad_neumatico": int(cruda["edad_neumatico"]),
                        "lap_duration": float(cruda["lap_duration"]),
                    })
                except (TypeError, ValueError, KeyError):
                    continue
    return filas


def _suficientes(filas: list[dict[str, Any]], min_stint: int) -> tuple[dict, dict, dict, dict]:
    """Estadísticos suficientes por (carrera, compuesto), centrando DENTRO de cada stint.

    Con un intercepto por stint la pendiente es Sxy/Sxx, y los dos sumandos son ADITIVOS
    entre carreras. Dejar una carrera afuera es RESTAR la suya, no reajustar el modelo: la
    cifra que sale es idéntica a la del reajuste completo, no una aproximación. Eso vuelve
    las 71 particiones un recorrido lineal en vez de 71 regresiones sobre 57.000 vueltas.
    """
    info: dict[int, dict[str, Any]] = {}
    por_stint: dict[tuple, list[tuple[int, float]]] = {}
    for f in filas:
        info[f["session_key"]] = {"year": f["year"], "circuito": f["circuito"]}
        clave = (f["session_key"], f["compound"], f["driver_number"], f["stint_number"])
        por_stint.setdefault(clave, []).append((f["edad_neumatico"], f["lap_duration"]))

    suf: dict[tuple, list[float]] = {}        # (sk, comp) -> [n, g, Sxx, Sxy, Syy]
    pares: dict[tuple, list[tuple[float, float]]] = {}
    pendientes: dict[tuple, list[float]] = {}  # pendiente observada de cada stint largo
    for (sk, comp, _dn, _st), v in por_stint.items():
        if len(v) < min_stint:
            continue
        media_a = sum(x[0] for x in v) / len(v)
        media_y = sum(x[1] for x in v) / len(v)
        sxx = sum((x[0] - media_a) ** 2 for x in v)
        if sxx <= 0:
            continue
        sxy = sum((x[0] - media_a) * (x[1] - media_y) for x in v)
        syy = sum((x[1] - media_y) ** 2 for x in v)
        s = suf.setdefault((sk, comp), [0.0] * 5)
        s[0] += len(v)
        s[1] += 1
        s[2] += sxx
        s[3] += sxy
        s[4] += syy
        destino = pares.setdefault((sk, comp), [])
        for edad, dur in v:
            destino.append((edad - media_a, dur - media_y))
        if len(v) >= MIN_VUELTAS_STINT_PENDIENTE:
            pendientes.setdefault((sk, comp), []).append(sxy / sxx)
    return suf, pares, pendientes, info


def _pendiente_de(suf: dict, claves: list[tuple]) -> dict[str, Any] | None:
    """Pendiente neta y su error sumando los estadísticos suficientes de varias carreras."""
    n = g = 0.0
    sxx = sxy = syy = 0.0
    for k in claves:
        s = suf.get(k)
        if not s:
            continue
        n += s[0]
        g += s[1]
        sxx += s[2]
        sxy += s[3]
        syy += s[4]
    gl = n - g - 1
    if sxx <= 0 or gl < 1:
        return None
    b = sxy / sxx
    sigma2 = max(syy - sxy * sxy / sxx, 0.0) / gl
    return {"b": b, "se": (sigma2 / sxx) ** 0.5, "n": int(n), "stints": int(g)}


def _tau_entre_circuitos(estimaciones: list[tuple[float, float]]) -> float:
    """Varianza ENTRE circuitos por encima del error de muestreo (DerSimonian-Laird).

    Es la misma que la etapa 6b usó para el I² de 97,7 %. Aquí tiene otro oficio: fija
    cuánto se le puede creer a la pendiente propia de un circuito frente al promedio del
    calendario. Si la dispersión entre circuitos es grande, el promedio no informa.
    """
    utiles = [(b, se) for b, se in estimaciones if se and se > 0]
    if len(utiles) < 2:
        return 0.0
    pesos = [1 / se ** 2 for _b, se in utiles]
    suma = sum(pesos)
    media = sum(w * b for w, (b, _se) in zip(pesos, utiles, strict=True)) / suma
    q = sum(w * (b - media) ** 2 for w, (b, _se) in zip(pesos, utiles, strict=True))
    c = suma - sum(w * w for w in pesos) / suma
    return max((q - (len(utiles) - 1)) / c, 0.0) if c > 0 else 0.0


def _prueba_de_signo(mejores: int, total: int) -> float | None:
    """Valor p a dos colas de que un modelo gane 'mejores' de 'total' carreras por azar."""
    if total < 1 or mejores > total:
        return None
    cola = sum(math.comb(total, i) for i in range(mejores, total + 1)) / 2 ** total
    return _redondear(min(1.0, 2 * cola), 4)


@tool(
    "validar_por_carreras",
    "Valida el modelo de degradación DEJANDO CARRERAS AFUERA: para cada carrera estima la "
    "pendiente con las OTRAS y mide el error contra lo que esa carrera hizo de verdad. "
    "Responde la única pregunta que vuelve publicable un número de degradación: ¿predice una "
    "carrera que el modelo no vio? Compara cuatro modelos — 'sin_degradacion' (el neumático "
    "no se degrada, la línea base honesta), 'calendario' (una pendiente agrupada de todas las "
    "demás carreras), 'circuito' (la pendiente de las OTRAS ediciones del mismo circuito) y "
    "'circuito_encogido' (el circuito encogido hacia el calendario según cuánta dispersión "
    "real haya entre circuitos) — en tres niveles: el tiempo de cada vuelta, la pendiente de "
    "cada stint y la pendiente de la carrera entera, cada uno con su piso de ruido para saber "
    "si la comparación discrimina algo o solo mide azar. Nunca parte las vueltas de una misma "
    "carrera entre entrenamiento y prueba. Lee los CSV de temporada que ya construyó "
    "construir_temporada y NO le pide nada a OpenF1: pásale 'years'. OJO con la lectura: lo "
    "que se valida es la pendiente NETA (degradación menos aligeramiento), porque dentro de "
    "un stint la edad del neumático y las vueltas que faltan son colineales exactas y la "
    "degradación pura no se identifica fuera de muestra.",
    {
        "type": "object",
        "properties": {
            "years": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Temporadas a validar, ej. [2024, 2025, 2026]. Lee "
                               "salidas/f1_temporada_AÑO_Race_vueltas.csv, que construye construir_temporada.",
            },
            "archivos": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Alternativa a 'years': nombres de CSV de vueltas dentro de salidas/.",
            },
            "compuestos": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Compuestos a validar, ej. ['SOFT','MEDIUM','HARD']. Por defecto todos los que alcancen.",
            },
            "min_vueltas_carrera": {
                "type": "integer",
                "description": "Vueltas limpias mínimas de un compuesto en una carrera para evaluarla (por defecto 30).",
            },
            "nombre_archivo": {"type": "string", "description": "Nombre del CSV de salida (sin .csv)."},
        },
    },
    annotations=ESCRIBE,
)
async def validar_por_carreras(args: dict[str, Any]) -> dict[str, Any]:
    minimo = int(args.get("min_vueltas_carrera") or 30)

    rutas: list[Path] = []
    for nombre in args.get("archivos") or []:
        rutas.append(CARPETA_SALIDAS / f"{nombre_archivo_seguro(str(nombre).removesuffix('.csv'))}.csv")
    for year in args.get("years") or []:
        try:
            rutas.append(CARPETA_SALIDAS / f"f1_temporada_{int(year)}_Race_vueltas.csv")
        except (TypeError, ValueError):
            return error("'years' debe ser una lista de enteros, ej. [2024, 2025, 2026].")
    if not rutas:
        return error(
            "Pasa 'years' (ej. [2024, 2025, 2026]) o 'archivos'. Esta herramienta valida sobre los CSV "
            "de temporada ya construidos: si no existen, córrelos antes con construir_temporada."
        )
    faltan = [r.name for r in rutas if not r.is_file()]
    if faltan:
        return error(
            f"No están en salidas/: {faltan}. Constrúyelos con construir_temporada antes de validar; "
            "esta herramienta no le pide nada a OpenF1."
        )

    filas = _vueltas_de_csv(rutas)
    if not filas:
        return error("Los CSV no traen ninguna vuelta limpia con compuesto, edad de neumático y tiempo.")

    suf, pares, pendientes_stint, info = _suficientes(filas, MIN_VUELTAS_STINT)
    if not suf:
        return error(
            f"Ningún stint llegó a {MIN_VUELTAS_STINT} vueltas limpias: no hay nada que validar."
        )

    pedidos = {str(c).strip().upper() for c in (args.get("compuestos") or [])}
    compuestos = sorted({c for _sk, c in suf} & pedidos) if pedidos else sorted({c for _sk, c in suf})

    por_circuito: dict[str, list[int]] = {}
    for sk, datos in info.items():
        por_circuito.setdefault(datos["circuito"], []).append(sk)

    filas_csv: list[dict[str, Any]] = []
    resumen: dict[str, Any] = {}

    for compuesto in compuestos:
        claves = [k for k in suf if k[1] == compuesto]
        vueltas_totales = int(sum(suf[k][0] for k in claves))
        if vueltas_totales < 200:
            resumen[compuesto] = {
                "vueltas": vueltas_totales,
                "nota": "Menos de 200 vueltas limpias en todo el conjunto: no se valida nada.",
            }
            continue

        # tau² se recalcula dejando afuera la carrera evaluada, no una sola vez al principio:
        # usarlo con la carrera adentro le pasa información del conjunto de prueba al modelo.
        evaluadas: list[dict[str, Any]] = []
        for sk, _c in claves:
            if suf[(sk, compuesto)][0] < minimo:
                continue
            observada = _pendiente_de(suf, [(sk, compuesto)])
            calendario = _pendiente_de(suf, [k for k in claves if k[0] != sk])
            if observada is None or calendario is None:
                continue
            circuito = info[sk]["circuito"]
            otras = [(o, compuesto) for o in por_circuito.get(circuito, []) if o != sk and (o, compuesto) in suf]
            del_circuito = _pendiente_de(suf, otras)

            entre = []
            for sks in por_circuito.values():
                p = _pendiente_de(suf, [(o, compuesto) for o in sks if o != sk])
                if p:
                    entre.append((p["b"], p["se"]))
            tau2 = _tau_entre_circuitos(entre)
            if del_circuito and del_circuito["se"] > 0:
                peso = tau2 / (tau2 + del_circuito["se"] ** 2)
                encogida = calendario["b"] + peso * (del_circuito["b"] - calendario["b"])
            else:
                peso, encogida = 0.0, calendario["b"]

            betas = {
                "sin_degradacion": 0.0,
                "calendario": calendario["b"],
                "circuito": del_circuito["b"] if del_circuito else None,
                "circuito_encogido": encogida,
            }
            centrados = pares[(sk, compuesto)]
            suyas = pendientes_stint.get((sk, compuesto), [])

            def mae_vuelta(b: float | None, _c: list = centrados) -> float | None:
                return sum(abs(cy - b * ca) for ca, cy in _c) / len(_c) if b is not None else None

            def mae_stint(b: float | None, _p: list = suyas) -> float | None:
                return sum(abs(s - b) for s in _p) / len(_p) if b is not None and _p else None

            # Al nivel de carrera 'sin_degradacion' compite de verdad: su error es el tamaño
            # de la pendiente observada. Un modelo que no le gane no sabe nada.
            errores_carrera = {m: abs(observada["b"] - b) if b is not None else None for m, b in betas.items()}
            # min() devuelve el PRIMER mínimo y MODELOS va de simple a complejo: ante empate
            # gana el modelo más simple. Sin esto, un circuito sin otra edición deja encogido
            # idéntico al calendario y el empate se le adjudicaba a uno de los dos al azar.
            comparables = {m: errores_carrera[m] for m in MODELOS if errores_carrera.get(m) is not None}
            evaluadas.append({
                "session_key": sk, "year": info[sk]["year"], "circuito": circuito,
                "observada": observada, "betas": betas, "peso": peso, "tau": tau2 ** 0.5,
                "ediciones": len(otras),
                "years_ref": sorted({info[o]["year"] for o, _ in otras}),
                "mae_vuelta": {m: mae_vuelta(b) for m, b in betas.items()},
                "mae_stint": {m: mae_stint(b) for m, b in betas.items()},
                "error_carrera": errores_carrera,
                "stints_con_pendiente": len(suyas),
                "ganador": min(comparables, key=comparables.get) if comparables else None,
            })

        if len(evaluadas) < 5:
            resumen[compuesto] = {
                "carreras_evaluadas": len(evaluadas),
                "nota": f"Menos de 5 carreras con {minimo}+ vueltas limpias: la validación no diría nada.",
            }
            continue

        for e in evaluadas:
            fila = {
                "session_key": e["session_key"], "year": e["year"], "circuito": e["circuito"],
                "compound": compuesto, "vueltas_evaluadas": e["observada"]["n"],
                "stints_evaluados": e["observada"]["stints"],
                "stints_con_pendiente": e["stints_con_pendiente"],
                # Seis decimales y no cuatro, a propósito: dos modelos pueden diferir en 1e-5
                # s/vuelta y el CSV tiene que poder reproducir cuál ganó. Redondeando a cuatro,
                # MEDIUM salía con 4 victorias del calendario en vez de 8, puros empates
                # fabricados por el redondeo. El CSV es registro del cálculo, no una vista.
                "pendiente_observada": _redondear(e["observada"]["b"], 6),
                "error_pendiente_observada": _redondear(e["observada"]["se"], 6),
                "pendiente_calendario": _redondear(e["betas"]["calendario"], 6),
                "pendiente_circuito": _redondear(e["betas"]["circuito"], 6),
                "pendiente_encogida": _redondear(e["betas"]["circuito_encogido"], 6),
                "peso_al_circuito": _redondear(e["peso"], 3),
                "ediciones_del_circuito": e["ediciones"],
                "years_de_referencia": " ".join(str(y) for y in e["years_ref"]),
                "ganador_en_la_carrera": e["ganador"],
            }
            for modelo in MODELOS:
                sufijo = modelo.replace("circuito_encogido", "encogido")
                fila[f"mae_vuelta_{sufijo}"] = _redondear(e["mae_vuelta"][modelo], 6)
                fila[f"mae_stint_{sufijo}"] = _redondear(e["mae_stint"][modelo], 6)
                fila[f"error_carrera_{sufijo}"] = _redondear(e["error_carrera"][modelo], 6)
            filas_csv.append(fila)

        def medianas(campo: str, _ev: list = evaluadas) -> dict[str, Any]:
            salida = {}
            for modelo in MODELOS:
                valores = [e[campo][modelo] for e in _ev if e[campo].get(modelo) is not None]
                salida[modelo] = _redondear(statistics.median(valores), 4) if valores else None
            return salida

        # Comparación pareada: la misma carrera bajo los dos modelos. Comparar medianas
        # sueltas escondería que un modelo gana en promedio perdiendo en casi todas.
        comparaciones = {}
        for modelo, contra in (("calendario", "sin_degradacion"), ("circuito", "calendario"),
                               ("circuito_encogido", "calendario")):
            duplas = []
            for e in evaluadas:
                propio = e["error_carrera"].get(modelo)
                rival = e["error_carrera"].get(contra)
                if propio is not None and rival is not None:
                    duplas.append((propio, rival))
            if not duplas:
                continue
            gana = sum(1 for propio, rival in duplas if propio < rival)
            comparaciones[f"{modelo}_contra_{contra}"] = {
                "carreras": len(duplas),
                "gana": gana,
                "p_signo": _prueba_de_signo(gana, len(duplas)),
                "mejora_mediana_seg_por_vuelta": _redondear(
                    statistics.median(rival - propio for propio, rival in duplas), 4
                ),
            }

        errores_carrera_mediana = {}
        for modelo in MODELOS:
            valores = [e["error_carrera"][modelo] for e in evaluadas if e["error_carrera"].get(modelo) is not None]
            errores_carrera_mediana[modelo] = _redondear(statistics.median(valores), 4) if valores else None

        piso_carrera = statistics.median(e["observada"]["se"] for e in evaluadas)
        mejor = min(
            (m for m in MODELOS if errores_carrera_mediana.get(m) is not None),
            key=lambda m: errores_carrera_mediana[m],
        )
        resumen[compuesto] = {
            "carreras_evaluadas": len(evaluadas),
            "vueltas_evaluadas": int(sum(e["observada"]["n"] for e in evaluadas)),
            "pendiente_calendario_tipica_seg_por_vuelta": _redondear(
                statistics.median(e["betas"]["calendario"] for e in evaluadas), 4
            ),
            "dispersion_entre_circuitos_tau": _redondear(
                statistics.median(e["tau"] for e in evaluadas), 4
            ),
            "peso_mediano_al_circuito": _redondear(statistics.median(e["peso"] for e in evaluadas), 3),
            "nivel_carrera": {
                "error_mediano_de_la_pendiente_seg_por_vuelta": errores_carrera_mediana,
                "piso_de_ruido_seg_por_vuelta": _redondear(piso_carrera, 4),
                "mejor_modelo": mejor,
                "discrimina": bool(errores_carrera_mediana[mejor] > piso_carrera * 1.5),
            },
            "nivel_stint": {
                "mae_mediano_de_la_pendiente_seg_por_vuelta": medianas("mae_stint"),
                "stints_con_pendiente": sum(e["stints_con_pendiente"] for e in evaluadas),
            },
            "nivel_vuelta": {"mae_mediano_seg": medianas("mae_vuelta")},
            "comparaciones": comparaciones,
        }

    if not filas_csv:
        return error(
            "Ningún compuesto llegó al mínimo para validarse. Revisa 'resumen' y baja "
            "'min_vueltas_carrera', o valida más temporadas a la vez."
        )

    archivo = _escribir_csv(
        args.get("nombre_archivo")
        or f"f1_validacion_{'_'.join(str(y) for y in (args.get('years') or [])) or 'temporadas'}",
        filas_csv, COLUMNAS_VALIDACION,
    )
    ganadores = {m: sum(1 for f in filas_csv if f["ganador_en_la_carrera"] == m) for m in MODELOS}
    sin_otra_edicion = sum(1 for f in filas_csv if f["pendiente_circuito"] is None)
    return ok({
        "que_se_valido": "La pendiente NETA por vuelta (degradación menos aligeramiento), dejando "
                         "cada carrera afuera del entrenamiento que la predice.",
        "carreras": len({f["session_key"] for f in filas_csv}),
        "temporadas": sorted({f["year"] for f in filas_csv}),
        "filas": len(filas_csv),
        "por_compuesto": resumen,
        "ganador_por_carrera": ganadores,
        "filas_sin_otra_edicion_del_circuito": sin_otra_edicion,
        "como_leerlo": [
            "El nivel que discrimina es 'nivel_carrera': el error de la pendiente de la carrera "
            "dejada afuera. Los otros dos están dominados por ruido y se reportan para que se vea.",
            "'piso_de_ruido' es el error estándar mediano de la pendiente OBSERVADA. Si el error "
            "del mejor modelo no le saca al menos la mitad, la comparación no discrimina: estaría "
            "midiendo el azar del muestreo y no el modelo.",
            "'sin_degradacion' en el nivel carrera es el tamaño de la pendiente observada: un "
            "modelo que no le gane a eso no sabe nada que no supiera un cronómetro apagado.",
            "El peso al circuito sale de la dispersión entre circuitos. Cerca de 1 significa que "
            "el promedio del calendario no informa, que es lo que midió la etapa 6b con I² 97,7 %.",
        ],
        "limites": [
            "No valida la degradación PURA: dentro de un stint la edad y las vueltas restantes "
            "son colineales exactas, así que fuera de muestra solo se identifica la neta.",
            "El intercepto de una carrera no se estima sin esa carrera, así que la evaluación "
            "va sobre desviaciones centradas dentro del stint, no sobre tiempos absolutos.",
            "El modelo 'circuito' se apoya en otras ediciones del mismo circuito, que son de otra "
            "temporada y otro carro. Revisa 'years_de_referencia' antes de creerle de más.",
            f"Solo entran stints de {MIN_VUELTAS_STINT}+ vueltas limpias, y al nivel de stint los "
            f"de {MIN_VUELTAS_STINT_PENDIENTE}+. Los stints cortos no tienen pendiente estimable.",
        ],
        "archivo": archivo,
    })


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
            degradacion_multicarrera,
            costo_neto_de_parada,
            validar_por_carreras,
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
