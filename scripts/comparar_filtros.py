#!/usr/bin/env python3
"""
Compara el filtro de ritmo nuevo contra el viejo, sobre los CSV de temporada del repo.

La etapa 8b cambió la regla: antes una vuelta se descartaba por pasar del 107 % del mejor
tiempo del piloto en TODA la carrera, ahora por pasar de la mediana de SU PROPIO STINT. Este
script es la evidencia de que el cambio no es cuestión de gusto.

El juez NO puede ser el residuo del ajuste: quitar las vueltas que peor ajustan siempre baja
el residuo, así que medirlo así es circular. Tampoco sirve el error fuera de muestra de la
etapa 8: ahí manda la variación real entre carreras (~0,02 s/vuelta) y el filtro toca ruido
diez veces más pequeño.

El juez es el ACUERDO ENTRE DOS MITADES de la misma carrera. Se parten los pilotos al azar en
dos mitades, se estima la pendiente del mismo compuesto en cada una, y se mira cuánto
difieren. Recortar vueltas se hace stint por stint, así que no puede fabricar acuerdo entre
carros distintos: si el filtro de verdad quita ruido y no señal, las dos mitades se tienen que
parecer más.

El umbral del 1 % se escogió mirando SOLO 2024 y 2025. 2026 nunca participó en la elección,
así que su columna es confirmación de verdad y no un recuerdo del tanteo.

Uso, desde la raíz del repo:
    uv run python scripts/comparar_filtros.py
    uv run python scripts/comparar_filtros.py --particiones 50   # más lento, menos ruido
"""

from __future__ import annotations

import csv
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datos_f1 import EXCESO_DE_RITMO, _prueba_de_signo  # noqa: E402

SALIDAS = Path(__file__).resolve().parent.parent / "salidas"
UMBRAL_VIEJO = 1.07        # la regla que se reemplazó, para poder volver a medirla
MIN_VUELTAS_STINT = 4      # el mismo de validar_por_carreras
MIN_PARA_MEDIANA = 5
AJENOS_AL_RITMO = {
    "sin_tiempo", "vuelta_1_arrancada_parada", "salida_de_pits", "entrada_a_pits",
    "neutralizada_sc_o_bandera", "sin_compuesto_en_stints",
}
COMPUESTOS = ("SOFT", "MEDIUM", "HARD")


def cargar(years: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Todas las vueltas, con su motivo de exclusión ajeno al ritmo, por carrera."""
    por_carrera: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for year in years:
        ruta = SALIDAS / f"f1_temporada_{year}_Race_vueltas.csv"
        if not ruta.exists():
            continue
        with ruta.open(encoding="utf-8-sig", newline="") as archivo:
            for cruda in csv.DictReader(archivo):
                try:
                    fila = {
                        "session_key": int(cruda["session_key"]),
                        "year": int(cruda["year"]),
                        "driver_number": int(cruda["driver_number"]),
                        "lap_duration": float(cruda["lap_duration"]) if cruda["lap_duration"] else None,
                        "compound": (cruda["compound"] or "").strip(),
                        "stint_number": int(cruda["stint_number"]) if cruda["stint_number"] else None,
                        "edad_neumatico": int(cruda["edad_neumatico"]) if cruda["edad_neumatico"] else None,
                        # Los motivos ajenos al ritmo valen para las dos reglas; el de ritmo se
                        # vuelve a decidir aquí, así que no se lee del archivo.
                        "base": cruda["motivo_exclusion"] if cruda["motivo_exclusion"] in AJENOS_AL_RITMO else "",
                    }
                except (KeyError, ValueError):
                    continue
                por_carrera[fila["session_key"]].append(fila)
    return por_carrera


def aplicar(filas: list[dict[str, Any]], regla: str, valor: float) -> None:
    """Pone 'limpia' según 'viejo' (107 % del mejor de la carrera) o 'nuevo' (mediana del stint)."""
    for f in filas:
        f["limpia"] = f["base"] == "" and bool(f["lap_duration"])
    if regla == "viejo":
        mejor: dict[int, float] = {}
        for f in filas:
            if f["limpia"]:
                mejor[f["driver_number"]] = min(mejor.get(f["driver_number"], 1e9), f["lap_duration"])
        for f in filas:
            if f["limpia"] and f["lap_duration"] > mejor[f["driver_number"]] * valor:
                f["limpia"] = False
        return
    stints: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for f in filas:
        if f["limpia"] and f["stint_number"] is not None:
            stints[(f["driver_number"], f["stint_number"])].append(f)
    for grupo in stints.values():
        if len(grupo) < MIN_PARA_MEDIANA:
            continue
        tope = statistics.median(g["lap_duration"] for g in grupo) * (1 + valor)
        for g in grupo:
            if g["lap_duration"] > tope:
                g["limpia"] = False


def pendiente(stints: dict[tuple, list[tuple[float, float]]]) -> float | None:
    """Efectos fijos por stint: centrar dentro de cada stint y sumar Sxy/Sxx."""
    sxx = sxy = 0.0
    for v in stints.values():
        if len(v) < MIN_VUELTAS_STINT:
            continue
        media_a = sum(x for x, _ in v) / len(v)
        media_y = sum(y for _, y in v) / len(v)
        s = sum((x - media_a) ** 2 for x, _ in v)
        if s > 0:
            sxx += s
            sxy += sum((x - media_a) * (y - media_y) for x, y in v)
    return sxy / sxx if sxx > 0 else None


def desacuerdos(carreras: dict[int, list[dict[str, Any]]], particiones: int,
                semilla: int = 7) -> dict[tuple, float]:
    """Desacuerdo medio entre dos mitades de pilotos, por (carrera, compuesto)."""
    azar = random.Random(semilla)
    salida: dict[tuple, float] = {}
    for clave, filas in carreras.items():
        por_compuesto: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in filas:
            if (f["limpia"] and f["compound"] and f["stint_number"] is not None
                    and f["edad_neumatico"] is not None):
                por_compuesto[f["compound"]].append(f)
        for compuesto, grupo in por_compuesto.items():
            if compuesto not in COMPUESTOS:
                continue
            pilotos = sorted({f["driver_number"] for f in grupo})
            if len(pilotos) < 4:
                continue
            puntos: dict[int, dict[tuple, list]] = defaultdict(lambda: defaultdict(list))
            for f in grupo:
                puntos[f["driver_number"]][(f["driver_number"], f["stint_number"])].append(
                    (f["edad_neumatico"], f["lap_duration"]))
            brechas = []
            for _ in range(particiones):
                mezcla = pilotos[:]
                azar.shuffle(mezcla)
                mitad = set(mezcla[: len(mezcla) // 2])
                a = pendiente({k: v for d in mitad for k, v in puntos[d].items()})
                b = pendiente({k: v for d in pilotos if d not in mitad for k, v in puntos[d].items()})
                if a is not None and b is not None:
                    brechas.append(abs(a - b))
            if brechas:
                salida[(clave, compuesto)] = statistics.mean(brechas)
    return salida


def comparar(years: list[int], etiqueta: str, particiones: int) -> None:
    carreras = cargar(years)
    if not carreras:
        print(f"{etiqueta}: no hay CSV de temporada para {years}; se salta.")
        return
    total = sum(len(v) for v in carreras.values())

    for filas in carreras.values():
        aplicar(filas, "viejo", UMBRAL_VIEJO)
    viejos = desacuerdos(carreras, particiones)
    limpias_viejas = sum(1 for v in carreras.values() for f in v if f["limpia"])

    for filas in carreras.values():
        aplicar(filas, "nuevo", EXCESO_DE_RITMO)
    nuevos = desacuerdos(carreras, particiones)
    limpias_nuevas = sum(1 for v in carreras.values() for f in v if f["limpia"])

    print(f"\n=== {etiqueta}: {len(carreras)} carreras, {total} vueltas ===")
    print(f"  107 % del mejor de la carrera: {limpias_viejas} limpias ({100 * limpias_viejas / total:.1f} %)")
    print(f"  mediana del stint + {EXCESO_DE_RITMO * 100:.0f} %:      {limpias_nuevas} limpias "
          f"({100 * limpias_nuevas / total:.1f} %)")
    print(f"  {'compuesto':12} {'viejo':>8} {'nuevo':>8} {'gana':>9} {'p':>8}")
    for compuesto in COMPUESTOS:
        comunes = [k for k in nuevos if k[1] == compuesto and k in viejos]
        if not comunes:
            continue
        gana = sum(1 for k in comunes if nuevos[k] < viejos[k])
        p = _prueba_de_signo(gana, len(comunes))
        print(f"  {compuesto:12} {statistics.median(viejos[k] for k in comunes):8.4f} "
              f"{statistics.median(nuevos[k] for k in comunes):8.4f} "
              f"{gana:4d}/{len(comunes):<4d} {p:8.4f}")


def main() -> None:
    particiones = 20
    if "--particiones" in sys.argv:
        particiones = int(sys.argv[sys.argv.index("--particiones") + 1])
    print("DESACUERDO ENTRE DOS MITADES DE LA MISMA CARRERA, en s/vuelta (menos es mejor).")
    print(f"Mediana sobre {particiones} particiones aleatorias de los pilotos. 'gana' = en cuántas")
    print("carreras el filtro nuevo deja a las dos mitades más de acuerdo que el viejo.")
    comparar([2024, 2025], "ELECCIÓN DEL UMBRAL (2024-2025)", particiones)
    comparar([2026], "CONFIRMACIÓN (2026: no participó en elegir el umbral)", particiones)
    comparar([2024, 2025, 2026], "LAS TRES TEMPORADAS", particiones)


if __name__ == "__main__":
    main()
