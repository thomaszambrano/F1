"""Etapa 8: la validación dejando carreras afuera.

Lo que se comprueba aquí no es que el modelo sea bueno —el resultado de la etapa 8 es más bien
que casi no lo es— sino que la validación esté bien hecha: que dejar una carrera afuera la deje
afuera de verdad, que restar sus estadísticos suficientes dé exactamente lo mismo que reajustar
el modelo entero, y que la prueba de signo no regale significancia.
"""

from __future__ import annotations

import csv

import pytest
from conftest import leer_csv, numero

from datos_f1 import (
    COLUMNAS_VALIDACION,
    MIN_VUELTAS_STINT,
    MIN_VUELTAS_STINT_PENDIENTE,
    MODELOS,
    _efectos_fijos,
    _pendiente_de,
    _prueba_de_signo,
    _suficientes,
    _tau_entre_circuitos,
    _vueltas_de_csv,
)

CSV_VALIDACION = "f1_validacion_2024_2025_2026.csv"


def _vuelta(sk: int, year: int, circuito: str, dn: int, st: int, edad: int, dur: float) -> dict:
    return {
        "session_key": sk, "year": year, "circuito": circuito, "compound": "MEDIUM",
        "driver_number": dn, "stint_number": st, "edad_neumatico": edad, "lap_duration": dur,
    }


def _carrera(sk: int, circuito: str, pendiente: float, base: float = 90.0, pilotos: int = 3) -> list[dict]:
    """Carrera sintética: cada piloto con un stint de 8 vueltas y su propio nivel de ritmo."""
    return [
        _vuelta(sk, 2024, circuito, dn, 1, edad, base + dn * 0.4 + pendiente * edad)
        for dn in range(1, pilotos + 1)
        for edad in range(1, 9)
    ]


# --------------------------------------------------------------------------- #
# Estadísticos suficientes: la pieza de la que depende todo lo demás
# --------------------------------------------------------------------------- #

def test_la_pendiente_recupera_exactamente_la_que_se_simulo() -> None:
    suf, _pares, _pend, _info = _suficientes(_carrera(1, "Monza", 0.05), MIN_VUELTAS_STINT)
    ajuste = _pendiente_de(suf, [(1, "MEDIUM")])
    assert ajuste is not None
    assert ajuste["b"] == pytest.approx(0.05, abs=1e-12)
    assert ajuste["stints"] == 3
    assert ajuste["n"] == 24


def test_restar_una_carrera_es_identico_a_reajustar_el_modelo() -> None:
    """La afirmación que vuelve barata la validación: los sumandos son aditivos, no aproximados.

    Si esto fallara, cada partición tendría que reajustarse sobre 57.000 vueltas y el resultado
    publicado no sería el mismo que el de un reajuste honesto.
    """
    filas = _carrera(1, "Monza", 0.05) + _carrera(2, "Spa", 0.02) + _carrera(3, "Imola", 0.09)
    suf, _p, _pe, _i = _suficientes(filas, MIN_VUELTAS_STINT)

    restando = _pendiente_de(suf, [(1, "MEDIUM"), (2, "MEDIUM")])

    sin_la_tercera = [f for f in filas if f["session_key"] != 3]
    stints = [(f["session_key"], f["driver_number"], f["stint_number"]) for f in sin_la_tercera]
    reajuste = _efectos_fijos(
        stints,
        [[float(f["edad_neumatico"])] for f in sin_la_tercera],
        [f["lap_duration"] for f in sin_la_tercera],
    )
    assert restando is not None and reajuste is not None
    assert restando["b"] == pytest.approx(reajuste["coeficientes"][0], abs=1e-10)


def test_la_carrera_dejada_afuera_no_entra_en_su_propia_prediccion() -> None:
    """Una carrera con una pendiente absurda no puede mover la predicción que la juzga."""
    normales = _carrera(1, "Monza", 0.05) + _carrera(2, "Spa", 0.05)
    suf_limpio, _p, _pe, _i = _suficientes(normales, MIN_VUELTAS_STINT)
    suf_con_rara, _p2, _pe2, _i2 = _suficientes(normales + _carrera(3, "Imola", 5.0), MIN_VUELTAS_STINT)

    entrenamiento = [(1, "MEDIUM"), (2, "MEDIUM")]
    assert _pendiente_de(suf_con_rara, entrenamiento)["b"] == pytest.approx(
        _pendiente_de(suf_limpio, entrenamiento)["b"], abs=1e-12
    )


def test_los_stints_cortos_no_entran() -> None:
    cortas = [_vuelta(1, 2024, "Monza", 7, 1, edad, 90.0 + 0.05 * edad) for edad in range(1, MIN_VUELTAS_STINT)]
    suf, pares, _pend, _info = _suficientes(_carrera(1, "Monza", 0.05) + cortas, MIN_VUELTAS_STINT)
    assert suf[(1, "MEDIUM")][1] == 3, "el stint corto se coló como cuarto stint"
    assert len(pares[(1, "MEDIUM")]) == 24


def test_la_pendiente_de_stint_exige_mas_vueltas_que_el_stint_mismo() -> None:
    assert MIN_VUELTAS_STINT_PENDIENTE > MIN_VUELTAS_STINT
    medianos = [
        _vuelta(1, 2024, "Monza", 9, 1, edad, 90.0 + 0.05 * edad)
        for edad in range(1, MIN_VUELTAS_STINT_PENDIENTE)
    ]
    _suf, _pares, pendientes, _info = _suficientes(_carrera(1, "Monza", 0.05) + medianos, MIN_VUELTAS_STINT)
    assert len(pendientes[(1, "MEDIUM")]) == 3, "un stint de 5 vueltas no tiene pendiente reportable"


def test_sin_variacion_de_edad_no_hay_pendiente() -> None:
    """Un stint donde todas las vueltas tienen la misma edad no identifica nada."""
    planas = [_vuelta(1, 2024, "Monza", dn, 1, 4, 90.0) for dn in range(1, 6) for _ in range(5)]
    suf, _p, _pe, _i = _suficientes(planas, MIN_VUELTAS_STINT)
    assert _pendiente_de(suf, list(suf)) is None


# --------------------------------------------------------------------------- #
# Dispersión entre circuitos y prueba de signo
# --------------------------------------------------------------------------- #

def test_tau_es_cero_cuando_todos_los_circuitos_coinciden() -> None:
    assert _tau_entre_circuitos([(0.05, 0.01)] * 6) == 0.0


def test_tau_crece_cuando_los_circuitos_se_separan() -> None:
    juntos = _tau_entre_circuitos([(0.04, 0.01), (0.05, 0.01), (0.06, 0.01)])
    separados = _tau_entre_circuitos([(0.00, 0.01), (0.05, 0.01), (0.30, 0.01)])
    assert separados > juntos


def test_tau_necesita_al_menos_dos_estimaciones() -> None:
    assert _tau_entre_circuitos([(0.05, 0.01)]) == 0.0
    assert _tau_entre_circuitos([]) == 0.0


@pytest.mark.parametrize(
    ("mejores", "total", "esperado"),
    [(10, 10, 2 / 1024), (5, 10, 1.0), (0, 10, 1.0), (9, 10, 0.0215)],
)
def test_la_prueba_de_signo_da_los_valores_conocidos(mejores: int, total: int, esperado: float) -> None:
    assert _prueba_de_signo(mejores, total) == pytest.approx(esperado, abs=5e-4)


def test_ganar_la_mitad_nunca_es_significativo() -> None:
    for total in (20, 40, 58, 64):
        assert _prueba_de_signo(total // 2, total) == 1.0


# --------------------------------------------------------------------------- #
# Lectura de los CSV de temporada
# --------------------------------------------------------------------------- #

def test_solo_se_leen_vueltas_limpias(tmp_path) -> None:
    ruta = tmp_path / "vueltas.csv"
    with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
        escritor = csv.writer(archivo)
        escritor.writerow([
            "year", "circuito", "session_key", "driver_number", "lap_duration", "compound",
            "stint_number", "edad_neumatico", "limpia",
        ])
        escritor.writerow([2024, "Monza", 1, 4, 90.5, "MEDIUM", 1, 3, "True"])
        escritor.writerow([2024, "Monza", 1, 4, 99.9, "MEDIUM", 1, 4, "False"])   # sucia
        escritor.writerow([2024, "Monza", 1, 4, 90.7, "", 1, 5, "True"])          # sin compuesto
        escritor.writerow([2024, "Monza", 1, 4, "", "MEDIUM", 1, 6, "True"])      # sin tiempo
        escritor.writerow([2024, "Monza", 1, 4, 90.8, "MEDIUM", 1, "", "True"])   # sin edad
    leidas = _vueltas_de_csv([ruta])
    assert len(leidas) == 1
    assert leidas[0]["lap_duration"] == 90.5


# --------------------------------------------------------------------------- #
# El CSV versionado
# --------------------------------------------------------------------------- #

def test_el_csv_de_validacion_tiene_las_columnas_declaradas() -> None:
    encabezado, _filas = leer_csv(CSV_VALIDACION)
    assert encabezado == COLUMNAS_VALIDACION


def test_ninguna_fila_se_valida_contra_su_propia_carrera() -> None:
    """La referencia de un circuito tiene que venir de OTRA temporada, nunca de esta carrera."""
    for fila in leer_csv(CSV_VALIDACION)[1]:
        if not fila["years_de_referencia"]:
            continue
        assert fila["year"] not in fila["years_de_referencia"].split(), (
            f"{fila['circuito']} {fila['year']}: la referencia incluye su propio año"
        )


def test_el_ganador_declarado_es_el_de_menor_error() -> None:
    for fila in leer_csv(CSV_VALIDACION)[1]:
        errores = {
            m: numero(fila, f"error_carrera_{m.replace('circuito_encogido', 'encogido')}")
            for m in MODELOS
        }
        disponibles = {m: e for m, e in errores.items() if e is not None}
        assert fila["ganador_en_la_carrera"] in disponibles
        assert disponibles[fila["ganador_en_la_carrera"]] == min(disponibles.values())


def test_el_modelo_encogido_queda_entre_el_calendario_y_el_circuito() -> None:
    """Encoger es promediar: salirse de ese intervalo sería un error de signo en el peso."""
    for fila in leer_csv(CSV_VALIDACION)[1]:
        circuito = numero(fila, "pendiente_circuito")
        if circuito is None:
            assert numero(fila, "peso_al_circuito") == 0.0
            assert numero(fila, "pendiente_encogida") == numero(fila, "pendiente_calendario")
            continue
        calendario = numero(fila, "pendiente_calendario")
        encogida = numero(fila, "pendiente_encogida")
        assert min(calendario, circuito) - 1e-3 <= encogida <= max(calendario, circuito) + 1e-3


def test_el_peso_al_circuito_esta_entre_cero_y_uno() -> None:
    for fila in leer_csv(CSV_VALIDACION)[1]:
        assert 0.0 <= numero(fila, "peso_al_circuito") <= 1.0


def test_las_vueltas_evaluadas_cuadran_con_los_stints() -> None:
    for fila in leer_csv(CSV_VALIDACION)[1]:
        vueltas, stints = numero(fila, "vueltas_evaluadas"), numero(fila, "stints_evaluados")
        assert vueltas >= stints * MIN_VUELTAS_STINT
        assert numero(fila, "stints_con_pendiente") <= stints
