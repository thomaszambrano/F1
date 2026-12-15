#!/usr/bin/env python3
"""
Calcula los JSON que lee el tablero público y los escribe en web/public/data/.

Por qué un exportador y no una API: el tablero se despliega estático en Vercel. Si el sitio
le pidiera cifras a OpenF1 en cada visita, cada reclutador que lo abra gastaría cuota de un
plan gratuito de 3 peticiones por segundo, y el sitio se caería justo cuando alguien lo mira.
Acá las cifras se calculan una vez, desde los CSV ya versionados, sin tocar la red.

Lo que NO hace: reimplementar la econometría. Importa de datos_f1 las mismas funciones que
usan las herramientas —`_pendiente_fe` para la pendiente con un intercepto por grupo,
`_vueltas_de_csv` para leer, `_prueba_de_signo` para los pareados— y de comparar_filtros la
medición de concordancia entre mitades. Si alguien cambia el estimador, el tablero cambia con
él. Dos implementaciones de la misma cuenta se desalinean el día que alguien toque una sola.

Lo que publica es la pendiente NETA (neumático más aligeramiento del tanque), que es la que
se ve en pista y la única que la etapa 8 validó fuera de muestra. La pendiente PURA no se
publica acá: dentro de un stint la edad y las vueltas restantes son colineales exactas, y
separarlas exige comparar stints dentro de la misma carrera. Está en el repo, con su
advertencia, y el tablero enlaza allá en vez de repetir una cifra que no se puede validar.

Uso, desde la raíz del repo:
    uv run python scripts/exportar_tablero.py
    uv run python scripts/exportar_tablero.py --verificar   # no escribe; falla si algo cambió
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datos_f1 import (  # noqa: E402
    EXCESO_DE_RITMO,
    MIN_VUELTAS_STINT,
    _intervalo,
    _pendiente_de,
    _prueba_de_signo,
    _resumen_distribucion,
    _suficientes,
    _vueltas_de_csv,
)

RAIZ = Path(__file__).resolve().parent.parent
SALIDAS = RAIZ / "salidas"
DESTINO = RAIZ / "web" / "public" / "data"
YEARS = (2024, 2025, 2026)
COMPUESTOS = ("SOFT", "MEDIUM", "HARD", "INTERMEDIATE")
MODELOS = ("sin_degradacion", "calendario", "circuito", "encogido")
# Un stint más corto que esto no aporta nada a una pendiente, y con menos de este número de
# vueltas limpias un compuesto no tiene con qué: son los mismos mínimos de las herramientas.
MIN_VUELTAS_COMPUESTO = 20


def _leer(nombre: str) -> list[dict[str, str]]:
    with (SALIDAS / nombre).open(encoding="utf-8-sig", newline="") as archivo:
        return list(csv.DictReader(archivo))


def _mediana(valores: list[float]) -> float | None:
    return statistics.median(valores) if valores else None


def _numero(fila: dict[str, str], clave: str) -> float | None:
    valor = (fila.get(clave) or "").strip()
    try:
        return float(valor)
    except ValueError:
        return None


def _redondo(valor: float | None, decimales: int = 4) -> float | None:
    return None if valor is None else round(valor, decimales)


# --------------------------------------------------------------------------- #
# Cobertura: cuántas vueltas hay, cuántas sirven y por qué se cae cada una
# --------------------------------------------------------------------------- #

def temporadas() -> dict[str, Any]:
    por_year = []
    motivos_totales: Counter[str] = Counter()
    carreras_totales = 0
    for year in YEARS:
        vueltas = _leer(f"f1_temporada_{year}_Race_vueltas.csv")
        indice = _leer(f"f1_temporada_{year}_Race_carreras.csv")
        motivos = Counter(v["motivo_exclusion"] or "limpia" for v in vueltas)
        # Las vueltas bajo safety car o bandera, contadas por carrera. La columna 'nota' del CSV
        # índice trae algo parecido en texto, pero se escribió cuando se bajaron los datos y el
        # filtro de ritmo cambió después: publicarla sería publicar una cifra vieja. Esta se
        # recuenta desde las vueltas, que es lo que el tablero ya promete.
        neutralizadas = Counter(
            v["session_key"] for v in vueltas if v["motivo_exclusion"] == "neutralizada_sc_o_bandera"
        )
        motivos_totales.update(motivos)
        carreras_totales += len(indice)
        por_year.append({
            "year": year,
            "carreras": len(indice),
            "vueltas": len(vueltas),
            "limpias": motivos["limpia"],
            "porcentaje_limpias": round(100 * motivos["limpia"] / len(vueltas), 1),
            "motivos": dict(motivos.most_common()),
            "carreras_detalle": [{
                "circuito": fila["circuito"],
                "pais": fila["pais"],
                "fecha": fila["fecha"],
                "vueltas": int(fila["vueltas_totales"]),
                "limpias": int(fila["vueltas_limpias"]),
                "porcentaje": float(fila["porcentaje_limpias"]),
                "lluvia": fila["lluvia"].strip().lower() in ("true", "1", "si", "sí"),
                "paradas": int(fila["paradas"]) if fila["paradas"] else 0,
                "neutralizadas": neutralizadas[fila["session_key"]],
            } for fila in indice],
        })
    vueltas_totales = sum(y["vueltas"] for y in por_year)
    limpias_totales = sum(y["limpias"] for y in por_year)
    return {
        "por_temporada": por_year,
        "carreras": carreras_totales,
        "vueltas": vueltas_totales,
        "limpias": limpias_totales,
        "porcentaje_limpias": round(100 * limpias_totales / vueltas_totales, 1),
        "motivos": dict(motivos_totales.most_common()),
        "exceso_de_ritmo": EXCESO_DE_RITMO,
    }


# --------------------------------------------------------------------------- #
# Degradación neta, con un intercepto por stint
# --------------------------------------------------------------------------- #

def _pendiente(filas: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pendiente neta de una colección de vueltas, con el MISMO estimador que la validación.

    El intercepto va **por stint**, no por piloto, y eso no es un detalle: con un intercepto
    por piloto, vueltas de stints distintos del mismo piloto entran en la misma comparación, y
    entre stints el tanque más liviano y la pista engomada empujan los tiempos hacia abajo
    mientras la edad del neumático vuelve a arrancar de cero. El primer intento de este
    exportador lo hizo así; daba cifras parecidas pero no era el estimador publicado, y con
    stints cortos adentro ni siquiera el mismo conjunto de vueltas. Así como está, reproduce
    exactamente las pendientes de calendario de la etapa 8 (HARD −0,0099, MEDIUM −0,0011,
    SOFT −0,0041 s/vuelta), que es la prueba de que es la misma cuenta y no una parecida.

    Dentro del stint la edad y las vueltas restantes son colineales exactas, así que lo que
    queda identificado es la pendiente NETA. Que salga **negativa** en el agregado no es un
    error: el aligeramiento del tanque le gana a la pérdida de goma, y por eso la etapa 8
    encontró que «el neumático no se degrada» es una línea base difícil de superar. Lo que
    quiere decir es que un promedio de calendario no describe ninguna carrera concreta.
    """
    suf, _, _, _ = _suficientes(filas, MIN_VUELTAS_STINT)
    ajuste = _pendiente_de(suf, list(suf))
    if ajuste is None:
        return None
    intervalo = _intervalo(ajuste["b"], ajuste["se"])
    return {
        "pendiente_neta": _redondo(ajuste["b"]),
        "error": _redondo(ajuste["se"]),
        "intervalo": [_redondo(v) for v in intervalo] if intervalo else None,
        "vueltas": ajuste["n"],
        "stints": ajuste["stints"],
        "pilotos": len({f["driver_number"] for f in filas}),
        "carreras": len({f["session_key"] for f in filas}),
    }


def _curva(filas: list[dict[str, Any]], max_edad: int = 40) -> list[dict[str, Any]]:
    """Tiempo de vuelta por edad del neumático, centrado dentro de cada stint.

    Sin centrar, la curva mezcla carros y circuitos y no dice nada: un stint de Mónaco pesa
    sobre uno de Monza. Centrando dentro del stint, cada punto es «cuánto más lenta que el
    promedio de su propio stint fue una vuelta con esta edad», que es lo que el estimador ve.
    """
    por_stint: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for f in filas:
        por_stint[(f["session_key"], f["driver_number"], f["stint_number"])].append(f)
    por_edad: dict[int, list[float]] = defaultdict(list)
    for grupo in por_stint.values():
        if len(grupo) < 5:
            continue
        media = statistics.fmean(g["lap_duration"] for g in grupo)
        for g in grupo:
            if g["edad_neumatico"] <= max_edad:
                por_edad[g["edad_neumatico"]].append(g["lap_duration"] - media)
    return [{
        "edad": edad,
        "delta": round(statistics.fmean(por_edad[edad]), 4),
        "vueltas": len(por_edad[edad]),
    } for edad in sorted(por_edad) if len(por_edad[edad]) >= 30]


def degradacion() -> dict[str, Any]:
    filas = _vueltas_de_csv([SALIDAS / f"f1_temporada_{y}_Race_vueltas.csv" for y in YEARS])
    por_compuesto: dict[str, Any] = {}
    for compuesto in COMPUESTOS:
        propias = [f for f in filas if f["compound"] == compuesto]
        entrada = {"compuesto": compuesto, "total": _pendiente(propias), "por_temporada": []}
        for year in YEARS:
            del_year = [f for f in propias if f["year"] == year]
            ajuste = _pendiente(del_year)
            if ajuste:
                entrada["por_temporada"].append({"year": year, **ajuste})
        entrada["curva"] = _curva(propias)
        por_compuesto[compuesto] = entrada
    return {
        "por_compuesto": por_compuesto,
        "nota": (
            "Pendiente NETA: neumático más aligeramiento del tanque. Es la que se observa en "
            "pista y la única validada fuera de muestra. La pendiente PURA necesita comparar "
            "stints dentro de la misma carrera y no se publica acá."
        ),
    }


def stint_de_ejemplo() -> dict[str, Any]:
    """Un stint real, vuelta por vuelta, para que la pendiente se vea en vez de solo leerse.

    Se elige sin azar: el stint de HARD más largo de las tres temporadas, desempatado por
    session_key y piloto, para que el archivo no cambie entre corridas.
    """
    filas = _vueltas_de_csv([SALIDAS / f"f1_temporada_{y}_Race_vueltas.csv" for y in YEARS])
    por_stint: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for f in filas:
        if f["compound"] == "HARD":
            por_stint[(f["session_key"], f["driver_number"], f["stint_number"])].append(f)
    if not por_stint:
        return {}
    clave = max(por_stint, key=lambda k: (len(por_stint[k]), -k[0], -k[1]))
    grupo = sorted(por_stint[clave], key=lambda f: f["edad_neumatico"])
    suf, _, _, _ = _suficientes(grupo, MIN_VUELTAS_STINT)
    ajuste = _pendiente_de(suf, list(suf))
    return {
        "circuito": grupo[0]["circuito"],
        "year": grupo[0]["year"],
        "piloto": grupo[0]["driver_number"],
        "compuesto": "HARD",
        "pendiente": _redondo(ajuste["b"]) if ajuste else None,
        "error": _redondo(ajuste["se"]) if ajuste else None,
        "vueltas": [{"edad": f["edad_neumatico"], "tiempo": round(f["lap_duration"], 3)}
                    for f in grupo],
    }


# --------------------------------------------------------------------------- #
# La validación dejando una carrera afuera
# --------------------------------------------------------------------------- #

def validacion() -> dict[str, Any]:
    filas = _leer("f1_validacion_2024_2025_2026.csv")
    columna = {
        "sin_degradacion": "error_carrera_sin_degradacion",
        "calendario": "error_carrera_calendario",
        "circuito": "error_carrera_circuito",
        "encogido": "error_carrera_encogido",
    }
    por_compuesto = []
    for compuesto in COMPUESTOS:
        propias = [f for f in filas if f["compound"] == compuesto]
        if not propias:
            continue
        errores = {m: _redondo(_mediana([v for f in propias
                                         if (v := _numero(f, c)) is not None]))
                   for m, c in columna.items()}
        con_circuito = [f for f in propias if (f.get("pendiente_circuito") or "").strip()]
        gana_calendario = sum(
            1 for f in propias
            if (a := _numero(f, columna["calendario"])) is not None
            and (b := _numero(f, columna["sin_degradacion"])) is not None and a < b
        )
        gana_circuito = sum(
            1 for f in con_circuito
            if (a := _numero(f, columna["circuito"])) is not None
            and (b := _numero(f, columna["calendario"])) is not None and a < b
        )
        por_compuesto.append({
            "compuesto": compuesto,
            "carreras": len(propias),
            "errores": errores,
            "piso_de_ruido": _redondo(_mediana(
                [v for f in propias if (v := _numero(f, "error_pendiente_observada")) is not None]
            )),
            "peso_al_circuito": _redondo(_mediana(
                [v for f in propias if (v := _numero(f, "peso_al_circuito")) is not None]
            ), 3),
            "calendario_vs_nada": {
                "gana": gana_calendario, "de": len(propias),
                "p": _redondo(_prueba_de_signo(gana_calendario, len(propias)), 4),
            },
            "circuito_vs_calendario": {
                "gana": gana_circuito, "de": len(con_circuito),
                "p": _redondo(_prueba_de_signo(gana_circuito, len(con_circuito)), 4),
            },
        })
    ganadores = Counter(f["ganador_en_la_carrera"] for f in filas)
    return {
        "por_compuesto": por_compuesto,
        "filas": len(filas),
        "carreras": len({f["session_key"] for f in filas}),
        "circuitos": len({f["circuito"] for f in filas}),
        "vueltas": sum(int(f["vueltas_evaluadas"]) for f in filas),
        "stints": sum(int(f["stints_evaluados"]) for f in filas),
        "sin_otra_edicion": sum(1 for f in filas if not (f.get("pendiente_circuito") or "").strip()),
        "ganadores": dict(ganadores.most_common()),
        # Ojo con los nombres: 'circuito' es el nombre del circuito y 'circuito' es también uno
        # de los cuatro modelos. La primera versión puso los dos en la misma clave y el número
        # del modelo pisó el nombre, con lo que la tabla del tablero se quedó sin circuitos.
        # Los errores de modelo van con prefijo 'error_' para que no se vuelvan a chocar.
        "detalle": [{
            "circuito": f["circuito"],
            "year": int(f["year"]),
            "compuesto": f["compound"],
            "pendiente_observada": _numero(f, "pendiente_observada"),
            "pendiente_calendario": _numero(f, "pendiente_calendario"),
            "pendiente_circuito": _numero(f, "pendiente_circuito"),
            "ganador": f["ganador_en_la_carrera"],
            **{f"error_{m}": _numero(f, c) for m, c in columna.items()},
        } for f in filas],
    }


# --------------------------------------------------------------------------- #
# El costo de una parada en boxes
# --------------------------------------------------------------------------- #

def paradas() -> dict[str, Any]:
    filas = _leer("f1_paradas_2024_2026.csv")
    medibles = [f for f in filas if _numero(f, "costo_neto_seg") is not None]
    bajo = [f for f in medibles if f["bajo_neutralizacion"].strip().lower() == "true"]
    normales = [f for f in medibles if f not in bajo]
    costos = lambda grupo: [v for f in grupo if (v := _numero(f, "costo_neto_seg")) is not None]  # noqa: E731

    por_circuito: dict[str, list[float]] = defaultdict(list)
    for f in normales:
        valor = _numero(f, "costo_neto_seg")
        if valor is not None:
            por_circuito[f["circuito"]].append(valor)
    circuitos = sorted(
        ({"circuito": c, "mediana": _redondo(_mediana(v), 2), "paradas": len(v)}
         for c, v in por_circuito.items() if len(v) >= 10),
        key=lambda d: d["mediana"],
    )

    # El folclore dice que salir en tráfico arruina la parada. La herramienta lo mide con el
    # gap A LA SALIDA, no con el de la entrada, y el contraste que importa es la ganancia por
    # vuelta tras parar. Se publica también el umbral apretado a 0,5 s porque ahí el efecto se
    # desarma: si fuera pérdida aerodinámica, más cerca tendría que ser peor, y no lo es.
    def _trafico(umbral: float) -> dict[str, Any]:
        pares = [(g, v) for f in normales
                 if (g := _numero(f, "gap_en_la_salida")) is not None
                 and (v := _numero(f, "ganancia_por_vuelta_tras_parar")) is not None]
        cerca = [v for g, v in pares if g < umbral]
        lejos = [v for g, v in pares if g >= umbral]
        return {
            "umbral_segundos": umbral,
            "con_gap_medido": len(pares),
            "en_trafico": {"paradas": len(cerca), "ganancia_por_vuelta": _redondo(_mediana(cerca), 2)},
            "a_pista_libre": {"paradas": len(lejos), "ganancia_por_vuelta": _redondo(_mediana(lejos), 2)},
        }

    def _perfil(columna: str) -> dict[str, Any]:
        # El mismo resumen que devuelve la herramienta, no uno parecido: los cuantiles de
        # statistics.quantiles interpolan distinto y la cifra publicada cambiaba en el segundo
        # decimal (p25 de calentamiento, −0,50 contra −0,51).
        return _resumen_distribucion(
            [v for f in normales if (v := _numero(f, columna)) is not None])

    amortiza = [v for f in normales if (v := _numero(f, "vueltas_para_amortizar")) is not None]
    en_trafico_amortiza = [v for f in normales
                           if f["salio_en_trafico"].strip().lower() == "true"
                           and (v := _numero(f, "vueltas_para_amortizar")) is not None]
    libre_amortiza = [v for f in normales
                      if f["salio_en_trafico"].strip().lower() == "false"
                      and (v := _numero(f, "vueltas_para_amortizar")) is not None]

    return {
        "paradas": len(filas),
        "medibles": len(medibles),
        "porcentaje_medible": round(100 * len(medibles) / len(filas), 1),
        "en_carrera_normal": len(normales),
        "bajo_neutralizacion": len(bajo),
        "costo_mediano": _redondo(_mediana(costos(normales)), 2),
        "costo_mediano_bajo_neutralizacion": _redondo(_mediana(costos(bajo)), 2),
        "diferencia_con_lane_duration": _redondo(_mediana(
            [v for f in normales if (v := _numero(f, "diferencia_con_lane_duration")) is not None]
        ), 2),
        "por_circuito": circuitos,
        "perfil": {
            "entrada": _perfil("perdida_entrada"),
            "salida": _perfil("perdida_salida"),
            "calentamiento": _perfil("perdida_calentamiento"),
        },
        "trafico": {"normal": _trafico(1.5), "apretado": _trafico(0.5)},
        "amortizacion": {
            "vueltas": _redondo(_mediana(amortiza), 1),
            "a_pista_libre": _redondo(_mediana(libre_amortiza), 1),
            "en_trafico": _redondo(_mediana(en_trafico_amortiza), 1),
        },
        "motivos_no_calculable": dict(Counter(
            f["motivo_no_calculable"] for f in filas if f["motivo_no_calculable"].strip()
        ).most_common()),
    }


def filtro() -> dict[str, Any]:
    from comparar_filtros import UMBRAL_VIEJO, aplicar, cargar, desacuerdos  # noqa: PLC0415

    # Las mismas 20 particiones que imprime scripts/comparar_filtros.py, con su misma semilla
    # por defecto: el tablero tiene que mostrar la evidencia que se publicó, no otra corrida.
    particiones = 20
    conjuntos = [
        ("eleccion", "Elección del umbral (2024-2025)", [2024, 2025]),
        ("confirmacion", "Confirmación (2026, no participó en elegir)", [2026]),
        ("todas", "Las tres temporadas", list(YEARS)),
    ]
    bloques = []
    for nombre, titulo, years in conjuntos:
        carreras = cargar(years)
        if not carreras:
            continue
        medidas = {}
        for etiqueta, regla, valor in (("viejo", "viejo", UMBRAL_VIEJO),
                                       ("nuevo", "nuevo", EXCESO_DE_RITMO)):
            for filas in carreras.values():
                aplicar(filas, regla, valor)
            medidas[etiqueta] = desacuerdos(carreras, particiones)
            medidas[f"limpias_{etiqueta}"] = sum(
                1 for v in carreras.values() for f in v if f["limpia"])
        vueltas = sum(len(v) for v in carreras.values())
        resultados = []
        for compuesto in ("SOFT", "MEDIUM", "HARD"):
            pares = [(medidas["viejo"][k], medidas["nuevo"][k]) for k in medidas["nuevo"]
                     if k[1] == compuesto and k in medidas["viejo"]]
            if not pares:
                continue
            gana = sum(1 for a, b in pares if b < a)
            resultados.append({
                "compuesto": compuesto,
                "desacuerdo_viejo": _redondo(_mediana([a for a, _ in pares])),
                "desacuerdo_nuevo": _redondo(_mediana([b for _, b in pares])),
                "gana": gana,
                "de": len(pares),
                "p": _redondo(_prueba_de_signo(gana, len(pares)), 4),
            })
        bloques.append({
            "nombre": nombre,
            "titulo": titulo,
            "years": years,
            "carreras": len(carreras),
            "vueltas": vueltas,
            "limpias_viejo": medidas["limpias_viejo"],
            "limpias_nuevo": medidas["limpias_nuevo"],
            "por_compuesto": resultados,
        })
    return {
        "regla_vieja": "107 % del mejor tiempo del piloto en toda la carrera",
        "regla_nueva": f"mediana del propio stint + {EXCESO_DE_RITMO:.0%}",
        "particiones": particiones,
        "juez": (
            "Concordancia entre dos mitades al azar de la parrilla. Recortar vueltas stint "
            "por stint no puede fabricar acuerdo entre carros distintos."
        ),
        "conjuntos": bloques,
    }


def main() -> None:
    verificar = "--verificar" in sys.argv
    DESTINO.mkdir(parents=True, exist_ok=True)
    piezas = {
        "temporadas.json": temporadas(),
        "degradacion.json": degradacion(),
        "validacion.json": validacion(),
        "paradas.json": paradas(),
        "filtro.json": filtro(),
        "stint.json": stint_de_ejemplo(),
    }
    diferentes = []
    for nombre, contenido in piezas.items():
        texto = json.dumps(contenido, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
        ruta = DESTINO / nombre
        if verificar:
            viejo = ruta.read_text(encoding="utf-8") if ruta.exists() else ""
            if viejo != texto:
                diferentes.append(nombre)
            continue
        ruta.write_text(texto, encoding="utf-8")
        print(f"  {ruta.relative_to(RAIZ)}  {len(texto) / 1024:.1f} KB")
    if verificar:
        if diferentes:
            raise SystemExit(
                f"Los JSON del tablero no están al día: {', '.join(diferentes)}. "
                "Corre 'uv run python scripts/exportar_tablero.py'."
            )
        print("Los JSON del tablero coinciden con los CSV.")


if __name__ == "__main__":
    main()
