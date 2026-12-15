#!/usr/bin/env python3
"""
Vuelve a decidir qué vueltas son limpias en los CSV de temporada ya versionados.

La etapa 8b cambió la regla de ritmo: antes una vuelta se descartaba por pasar del 107 % del
MEJOR TIEMPO DEL PILOTO EN TODA LA CARRERA, y ahora por pasar de la MEDIANA DE SU PROPIO
STINT. Los CSV de 2024, 2025 y 2026 ya en el repo traen la decisión vieja en su columna
'limpia'.

Volvérsela a pedir a OpenF1 sería gastar la cuota en datos que ya están en el disco, y son
tres temporadas: 71 carreras por cinco endpoints. No hace falta. La regla nueva solo mira el
tiempo de vuelta, el número de stint y el piloto, y las tres columnas están guardadas, así
que la decisión se recalcula leyendo el archivo.

El filtro no se reimplementa aquí: se importa `_marcar_lentas_para_su_stint` de datos_f1,
que es el mismo código que corre cuando los datos vienen de la API. Dos implementaciones de
la misma regla se desalinean el día que alguien toque una sola.

Del CSV de vueltas solo reescribe dos columnas, 'limpia' y 'motivo_exclusion'; todo lo demás
se copia tal cual, byte por byte, para que el diff muestre únicamente lo que de verdad cambió.

Del CSV índice reescribe 'vueltas_limpias' y 'porcentaje_limpias', que son la misma cuenta
vista por carrera. La primera versión de este script no lo hacía y las dos mitades del dato
quedaron contradiciéndose en 68 de 71 carreras: el índice decía 73,0 % donde las vueltas
decían 68,7 %. Hay una prueba que compara las dos cuentas para que no vuelva a pasar.

Uso, desde la raíz del repo:
    uv run python scripts/refiltrar_temporadas.py            # 2024, 2025 y 2026
    uv run python scripts/refiltrar_temporadas.py 2026       # una sola
    uv run python scripts/refiltrar_temporadas.py --simular  # dice qué haría y no escribe
"""

from __future__ import annotations

import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datos_f1 import EXCESO_DE_RITMO, _marcar_lentas_para_su_stint  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
SALIDAS = RAIZ / "salidas"
# Motivos que NO dependen de la regla de ritmo: si una vuelta salió de pits, salió de pits,
# la decida quien la decida. Solo se vuelve a juzgar lo que el filtro de ritmo tocaba.
AJENOS_AL_RITMO = {
    "sin_tiempo", "vuelta_1_arrancada_parada", "salida_de_pits", "entrada_a_pits",
    "neutralizada_sc_o_bandera", "sin_compuesto_en_stints",
}


def refiltrar(ruta: Path, exceso: float, simular: bool) -> dict[str, int]:
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.reader(archivo)
        encabezado = next(lector)
        crudas = list(lector)

    col = {nombre: i for i, nombre in enumerate(encabezado)}
    faltan = [c for c in ("session_key", "driver_number", "stint_number", "lap_duration",
                          "limpia", "motivo_exclusion") if c not in col]
    if faltan:
        raise SystemExit(f"{ruta.name} no tiene las columnas {faltan}: ¿es un CSV de temporada?")

    por_carrera: dict[str, list[dict]] = defaultdict(list)
    vistas: list[dict] = []
    for cruda in crudas:
        motivo_viejo = cruda[col["motivo_exclusion"]]
        try:
            duracion = float(cruda[col["lap_duration"]]) if cruda[col["lap_duration"]] else None
            stint = int(cruda[col["stint_number"]]) if cruda[col["stint_number"]] else None
        except ValueError:
            duracion, stint = None, None
        vista = {
            "cruda": cruda,
            "motivo_viejo": motivo_viejo,
            "driver_number": cruda[col["driver_number"]],
            "stint_number": stint,
            "lap_duration": duracion,
            # Se parte de limpia salvo que el motivo viejo sea ajeno al ritmo. Así la vuelta
            # que el 107 % botaba vuelve a entrar en juego y la juzga la regla nueva.
            "limpia": motivo_viejo in ("", None) or motivo_viejo not in AJENOS_AL_RITMO,
            "motivo_exclusion": motivo_viejo if motivo_viejo in AJENOS_AL_RITMO else "",
        }
        vistas.append(vista)
        por_carrera[cruda[col["session_key"]]].append(vista)

    for filas in por_carrera.values():
        _marcar_lentas_para_su_stint(filas, exceso)

    cuenta = Counter()
    for vista in vistas:
        antes = vista["motivo_viejo"]
        ahora = vista["motivo_exclusion"]
        if antes != ahora:
            cuenta[f"{antes or 'limpia'} -> {ahora or 'limpia'}"] += 1
        vista["cruda"][col["limpia"]] = "True" if vista["limpia"] else "False"
        vista["cruda"][col["motivo_exclusion"]] = ahora

    if not simular:
        # utf-8-sig para conservar la marca de orden de bytes que ya traía el archivo, y
        # newline="" para que csv no duplique los saltos de línea en Windows.
        with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
            escritor = csv.writer(archivo)
            escritor.writerow(encabezado)
            escritor.writerows(v["cruda"] for v in vistas)

    limpias = sum(1 for v in vistas if v["limpia"])
    print(f"\n{ruta.name}: {len(vistas)} vueltas, {len(por_carrera)} carreras")
    print(f"  limpias: {limpias} ({100 * limpias / len(vistas):.1f} %)")
    for cambio, n in cuenta.most_common():
        print(f"  {n:6d}  {cambio}")
    por_sesion = {clave: sum(1 for v in filas if v["limpia"]) for clave, filas in por_carrera.items()}
    totales_sesion = {clave: len(filas) for clave, filas in por_carrera.items()}
    return {"vueltas": len(vistas), "limpias": limpias,
            "_por_sesion": por_sesion, "_totales_sesion": totales_sesion}


def actualizar_indice(ruta: Path, por_sesion: dict[str, int], totales: dict[str, int],
                      simular: bool) -> int:
    """Pone en el índice de carreras la cuenta de limpias que acaba de quedar en las vueltas.

    El porcentaje se recalcula contra las vueltas TOTALES de esa carrera, igual que lo hace
    construir_temporada, no contra las de la temporada.
    """
    if not ruta.exists():
        print(f"  {ruta.name} no existe; el índice no se tocó.")
        return 0
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.reader(archivo)
        encabezado = next(lector)
        filas = list(lector)
    col = {nombre: i for i, nombre in enumerate(encabezado)}
    faltan = [c for c in ("session_key", "vueltas_limpias", "porcentaje_limpias") if c not in col]
    if faltan:
        raise SystemExit(f"{ruta.name} no tiene las columnas {faltan}: ¿es un CSV índice?")

    cambiadas = 0
    for fila in filas:
        clave = fila[col["session_key"]]
        if clave not in por_sesion:
            continue
        limpias = por_sesion[clave]
        total = totales.get(clave) or 0
        nuevo_pct = f"{round(100 * limpias / total, 1)}" if total else ""
        if fila[col["vueltas_limpias"]] != str(limpias):
            cambiadas += 1
        fila[col["vueltas_limpias"]] = str(limpias)
        fila[col["porcentaje_limpias"]] = nuevo_pct
    if not simular:
        with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
            escritor = csv.writer(archivo)
            escritor.writerow(encabezado)
            escritor.writerows(filas)
    print(f"  {ruta.name}: {cambiadas} de {len(filas)} carreras con otra cuenta de limpias")
    return cambiadas


def main() -> None:
    argumentos = [a for a in sys.argv[1:] if a != "--simular"]
    simular = "--simular" in sys.argv
    years = [int(a) for a in argumentos] or [2024, 2025, 2026]
    totales = Counter()
    for year in years:
        ruta = SALIDAS / f"f1_temporada_{year}_Race_vueltas.csv"
        if not ruta.exists():
            print(f"{ruta.name} no existe; se salta.")
            continue
        resultado = refiltrar(ruta, EXCESO_DE_RITMO, simular)
        actualizar_indice(SALIDAS / f"f1_temporada_{year}_Race_carreras.csv",
                          resultado.pop("_por_sesion"), resultado.pop("_totales_sesion"), simular)
        for clave, valor in resultado.items():
            totales[clave] += valor
    if totales:
        print(f"\nTOTAL: {totales['limpias']} limpias de {totales['vueltas']} "
              f"({100 * totales['limpias'] / totales['vueltas']:.1f} %), "
              f"exceso_de_ritmo = {EXCESO_DE_RITMO}")
    if simular:
        print("Simulación: no se escribió ningún archivo.")


if __name__ == "__main__":
    main()
