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
from pathlib import Path
from typing import Any

import httpx
from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool

# Reutilizamos las utilidades del otro servidor para no duplicarlas.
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

_CACHE: dict[str, list[dict[str, Any]]] = {}  # el plan gratuito es de 30 peticiones/minuto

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


async def _pedir(endpoint: str, filtros: str, csv_plano: bool = False, timeout: float = 90.0):
    """GET a OpenF1. Devuelve una lista de filas (o el texto CSV). Lanza ErrorDatos legible."""
    url = f"{URL_BASE}/{endpoint}"
    if filtros:
        url += f"?{filtros}"
    if csv_plano:
        url += ("&" if filtros else "?") + "csv=true"
    if not csv_plano and url in _CACHE:
        return _CACHE[url]
    try:
        async with httpx.AsyncClient(
            timeout=timeout, headers={"User-Agent": "taller-agentes-f1/1.0"}, follow_redirects=True
        ) as cliente:
            respuesta = await cliente.get(url)
    except httpx.TimeoutException:
        raise ErrorDatos("OpenF1 tardó demasiado. Filtra por session_key y, si hace falta, por driver_number.")
    except httpx.HTTPError as e:
        raise ErrorDatos(f"No se pudo conectar a OpenF1 ({type(e).__name__}).")

    if respuesta.status_code == 429:
        raise ErrorDatos(
            "Límite de peticiones de OpenF1 (3 por segundo, 30 por minuto en el plan gratuito). "
            "Espera unos segundos y evita repetir consultas que ya hiciste."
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
    _CACHE[url] = filas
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


def _redondear(valor: Any, decimales: int = 3) -> Any:
    return round(valor, decimales) if isinstance(valor, (int, float)) else valor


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
    "segundos por vuelta pierde cada compuesto a medida que envejece el neumático. "
    "Calcula (a) la pendiente de cada piloto con cada compuesto y reporta su mediana "
    "entre pilotos (robusta a que un piloto sea más rápido que otro), (b) una pendiente "
    "agrupada que incluye vueltas_restantes como proxy del combustible (el carro se "
    "aligera y eso disfraza el desgaste) y (c) la mediana de tiempo por cada edad de "
    "neumático. Guarda un CSV con la pendiente de cada piloto. OJO: esto NO es desgaste "
    "físico medido, es pérdida de ritmo por edad del neumático, que es lo que sí se "
    "puede estimar con datos públicos.",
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
                    "pendiente_seg_por_vuelta": _redondear(ajuste[1]),
                }
            )

        agrupada = _regresion(
            [[f["edad_neumatico"], f["vueltas_restantes"]] for f in del_compuesto],
            [f["lap_duration"] for f in del_compuesto],
        )
        por_edad: dict[int, list[float]] = {}
        for f in del_compuesto:
            por_edad.setdefault(f["edad_neumatico"], []).append(f["lap_duration"])

        resultado[compuesto] = {
            "vueltas_limpias": len(del_compuesto),
            "pilotos_con_pendiente": len(pendientes),
            "pendiente_mediana_seg_por_vuelta": _redondear(statistics.median(pendientes)) if pendientes else None,
            "pendiente_min": _redondear(min(pendientes)) if pendientes else None,
            "pendiente_max": _redondear(max(pendientes)) if pendientes else None,
            "pendiente_agrupada_ajustada_por_combustible": _redondear(agrupada[1]) if agrupada else None,
            "efecto_combustible_seg_por_vuelta_restante": _redondear(agrupada[2]) if agrupada else None,
            "mediana_por_edad": [
                {"edad": edad, "n": len(ts), "mediana_seg": _redondear(statistics.median(ts))}
                for edad, ts in sorted(por_edad.items())
                if len(ts) >= 3
            ],
            "concluyente": len(del_compuesto) >= 20 and len(pendientes) >= 3,
        }

    duraciones = [p.get("lane_duration") for p in sesion["paradas"] if isinstance(p.get("lane_duration"), (int, float))]
    mediana_parada = statistics.median(duraciones) if duraciones else None

    archivo = None
    if por_piloto:
        nombre = args.get("nombre_archivo") or f"f1_{sesion.get('location') or sesion['session_key']}_{sesion.get('year')}_degradacion"
        archivo = _escribir_csv(
            nombre,
            por_piloto,
            ["compound", "driver_number", "piloto", "equipo", "vueltas_limpias", "edad_min", "edad_max", "mejor_vuelta", "pendiente_seg_por_vuelta"],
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
                "advertencia": "Pérdida de ritmo, no desgaste físico. Una sola carrera y un solo circuito no generalizan.",
            },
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


def crear_servidor_f1():
    """👉 TALLER: si creas una herramienta nueva, defínela arriba con @tool y agrégala aquí."""
    return create_sdk_mcp_server(
        name="f1",
        version="1.0.0",
        tools=[buscar_sesiones, consultar_openf1, exportar_openf1_csv, tabla_vueltas, degradacion_por_compuesto],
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
