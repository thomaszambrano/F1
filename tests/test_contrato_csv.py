"""Los CSV versionados en `salidas/` contra las listas de columnas que declara el código.

Un CSV de este repo no es un archivo temporal: es el resultado que citan los informes y el
que va a leer el dashboard. Si alguien renombra una columna en `datos_f1.py` y no regenera el
CSV, o al revés, aquí se cae. También se comprueban las identidades aritméticas de cada fila,
que es lo que convierte un número en un dato verificable.
"""

from __future__ import annotations

import pytest
from conftest import booleano, leer_csv, numero

from datos_f1 import (
    COLUMNAS_INDICE_TEMPORADA,
    COLUMNAS_MULTICARRERA,
    COLUMNAS_PARADAS,
    COLUMNAS_TEMPORADA,
)

PARADAS = "f1_paradas_2024_2026.csv"
TEMPORADAS = (2024, 2025, 2026)


# --------------------------------------------------------------------------- #
# Encabezados
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ano", TEMPORADAS)
def test_el_csv_de_vueltas_trae_las_columnas_declaradas(ano: int) -> None:
    encabezado, _ = leer_csv(f"f1_temporada_{ano}_Race_vueltas.csv")
    assert encabezado == COLUMNAS_TEMPORADA


@pytest.mark.parametrize("ano", TEMPORADAS)
def test_el_indice_de_carreras_trae_las_columnas_declaradas(ano: int) -> None:
    encabezado, _ = leer_csv(f"f1_temporada_{ano}_Race_carreras.csv")
    assert encabezado == COLUMNAS_INDICE_TEMPORADA


@pytest.mark.parametrize("ano", TEMPORADAS)
def test_el_csv_de_degradacion_trae_las_columnas_declaradas(ano: int) -> None:
    encabezado, _ = leer_csv(f"f1_multicarrera_{ano}_degradacion.csv")
    assert encabezado == COLUMNAS_MULTICARRERA


def test_el_csv_de_paradas_trae_las_columnas_declaradas() -> None:
    encabezado, _ = leer_csv(PARADAS)
    assert encabezado == COLUMNAS_PARADAS


# --------------------------------------------------------------------------- #
# Identidades de cada fila de paradas
# --------------------------------------------------------------------------- #

def test_el_costo_neto_es_la_suma_de_las_dos_perdidas() -> None:
    """costo_neto = pérdida en la vuelta de entrada + pérdida en la de salida. Sin excepción:
    si una fila no cuadra, el número que se publicó no es el que se calculó."""
    _, filas = leer_csv(PARADAS)
    revisadas = 0
    for fila in filas:
        neto, entrada, salida = (numero(fila, c) for c in ("costo_neto_seg", "perdida_entrada", "perdida_salida"))
        if None in (neto, entrada, salida):
            continue
        revisadas += 1
        assert neto == pytest.approx(entrada + salida, abs=0.011), fila["session_key"]
    assert revisadas > 1500, "la comprobación tiene que correr sobre casi todas las paradas"


def test_el_costo_con_calentamiento_suma_la_tercera_vuelta() -> None:
    _, filas = leer_csv(PARADAS)
    for fila in filas:
        total, neto, calent = (numero(fila, c) for c in
                               ("costo_neto_con_calentamiento", "costo_neto_seg", "perdida_calentamiento"))
        if None in (total, neto, calent):
            continue
        assert total == pytest.approx(neto + calent, abs=0.011)


def test_la_diferencia_con_lane_duration_es_la_resta_declarada() -> None:
    _, filas = leer_csv(PARADAS)
    for fila in filas:
        dif, neto, lane = (numero(fila, c) for c in ("diferencia_con_lane_duration", "costo_neto_seg", "lane_duration"))
        if None in (dif, neto, lane):
            continue
        assert dif == pytest.approx(neto - lane, abs=0.011)


def test_toda_parada_sin_costo_tiene_un_motivo_y_ninguna_con_costo_lo_tiene() -> None:
    """La herramienta no se puede quedar callada: o da la cifra, o dice por qué no la da."""
    _, filas = leer_csv(PARADAS)
    sin_cifra = [f for f in filas if numero(f, "costo_neto_seg") is None]
    assert sin_cifra, "si no hay ninguna sin cifra, el filtro dejó de funcionar"
    for fila in sin_cifra:
        assert fila["motivo_no_calculable"].strip(), f"parada sin cifra y sin motivo: {fila['session_key']}"
    for fila in filas:
        if numero(fila, "costo_neto_seg") is not None:
            assert not fila["motivo_no_calculable"].strip()


def test_los_motivos_son_los_que_el_codigo_sabe_explicar() -> None:
    """Un motivo nuevo sin documentar es un motivo que el agente va a citar sin entender."""
    conocidos = {
        "sin_tiempo_en_la_vuelta_de_entrada", "sin_tiempo_en_la_vuelta_de_salida",
        "sin_referencia_antes", "sin_referencia_despues", "sin_ritmo_de_campo",
        "campo_en_neutralizacion",
    }
    _, filas = leer_csv(PARADAS)
    vistos = {f["motivo_no_calculable"].strip() for f in filas if f["motivo_no_calculable"].strip()}
    assert vistos <= conocidos, f"motivos nuevos sin documentar: {sorted(vistos - conocidos)}"


def test_la_bandera_de_trafico_concuerda_con_el_gap_medido() -> None:
    """`salio_en_trafico` es exactamente gap_en_la_salida < 1,5 s, no una heurística aparte."""
    from datos_f1 import UMBRAL_TRAFICO

    _, filas = leer_csv(PARADAS)
    comparadas = 0
    for fila in filas:
        gap = numero(fila, "gap_en_la_salida")
        marca = fila["salio_en_trafico"].strip()
        if gap is None or not marca:
            continue
        comparadas += 1
        assert booleano(marca) == (gap < UMBRAL_TRAFICO), fila["session_key"]
    assert comparadas > 1000


def test_la_amortizacion_cabe_en_la_carrera_y_nunca_es_negativa() -> None:
    """Dos sinsentidos que esta prueba cierra:

    1. Amortizar 'en 2.634 vueltas' no es amortizar: salía de una ganancia de 0,01 s, puro ruido.
    2. Amortizar en '-67,1 vueltas' tampoco: era un costo neto negativo (parar salió gratis bajo
       neutralización) dividido por una ganancia positiva. Eso ahora se reporta como 0 vueltas.
    """
    _, filas = leer_csv(PARADAS)
    for fila in filas:
        vueltas = numero(fila, "vueltas_para_amortizar")
        if vueltas is None:
            assert not booleano(fila["amortiza_antes_del_final"])
            continue
        assert 0 <= vueltas <= 80, f"{fila['circuito']}: {vueltas} vueltas para amortizar"
        assert booleano(fila["amortiza_antes_del_final"])


def test_un_costo_neto_negativo_se_amortiza_de_entrada() -> None:
    """Parar sin perder tiempo pasa de verdad —casi siempre bajo neutralización— y la columna
    tiene que decir 0, no un número negativo que luego alguien promedia."""
    _, filas = leer_csv(PARADAS)
    negativas = [f for f in filas if (numero(f, "costo_neto_seg") or 1) < 0]
    assert negativas, "si no hay ninguna, el barrido cambió y esta prueba dejó de mirar el caso"
    for fila in negativas:
        vueltas = numero(fila, "vueltas_para_amortizar")
        assert vueltas is None or vueltas == 0, f"{fila['circuito']} {fila['piloto']}: {vueltas}"


# --------------------------------------------------------------------------- #
# Coherencia entre archivos
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ano", TEMPORADAS)
def test_el_indice_cuadra_con_las_vueltas_de_la_temporada(ano: int) -> None:
    """Las vueltas que el índice dice por carrera tienen que ser las que están en el CSV grande."""
    _, indice = leer_csv(f"f1_temporada_{ano}_Race_carreras.csv")
    _, vueltas = leer_csv(f"f1_temporada_{ano}_Race_vueltas.csv")
    por_carrera: dict[str, int] = {}
    for fila in vueltas:
        por_carrera[fila["circuito"]] = por_carrera.get(fila["circuito"], 0) + 1
    for carrera in indice:
        declaradas = numero(carrera, "vueltas_totales")
        if declaradas is None:
            continue
        assert por_carrera.get(carrera["circuito"]) == declaradas, carrera["circuito"]


def test_las_paradas_cubren_las_tres_temporadas() -> None:
    _, filas = leer_csv(PARADAS)
    claves = {f["session_key"] for f in filas}
    assert len(claves) == 71, f"se esperaban 71 carreras y hay {len(claves)}"
