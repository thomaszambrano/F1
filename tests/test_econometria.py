"""La aritmética de la que cuelgan todas las cifras del proyecto.

Aquí no se prueba F1: se prueba que los mínimos cuadrados escritos a mano —sin numpy, sin
pandas— den lo que da el álgebra. Se usan datos sintéticos con respuesta conocida, porque una
prueba contra datos reales no distingue un estimador roto de una carrera rara.
"""

from __future__ import annotations

import random

import pytest

from datos_f1 import (
    _chi2_cola,
    _efectos_fijos,
    _intervalo,
    _minimos_cuadrados,
    _redondear,
    _regresion,
    _resolver,
)

APROX = 1e-9


# --------------------------------------------------------------------------- #
# Gauss
# --------------------------------------------------------------------------- #

def test_resolver_sistema_con_solucion_conocida() -> None:
    # 2x + y = 5 ; x + 3y = 10  =>  x = 1, y = 3
    assert _resolver([[2.0, 1.0], [1.0, 3.0]], [5.0, 10.0]) == pytest.approx([1.0, 3.0], abs=APROX)


def test_resolver_devuelve_none_si_es_singular() -> None:
    """Fila 2 = 2 x fila 1: no hay solución única. Debe decir None, no un número cualquiera."""
    assert _resolver([[1.0, 2.0], [2.0, 4.0]], [3.0, 6.0]) is None


def test_resolver_pivotea() -> None:
    """Con un cero en la diagonal, sin pivoteo habría división por cero."""
    assert _resolver([[0.0, 2.0], [3.0, 1.0]], [4.0, 5.0]) == pytest.approx([1.0, 2.0], abs=APROX)


# --------------------------------------------------------------------------- #
# Regresión simple
# --------------------------------------------------------------------------- #

def test_regresion_recupera_los_coeficientes_exactos() -> None:
    """Sin ruido, el ajuste tiene que devolver los coeficientes que generaron los datos."""
    xs = [[float(i), float(i % 3)] for i in range(12)]
    ys = [2.0 + 3.0 * a - 1.5 * b for a, b in xs]
    assert _regresion(xs, ys) == pytest.approx([2.0, 3.0, -1.5], abs=1e-7)


def test_regresion_exige_grados_de_libertad() -> None:
    """Con 3 puntos y 2 variables no hay con qué estimar nada: None, no un ajuste perfecto falso."""
    assert _regresion([[1.0, 1.0], [2.0, 4.0], [3.0, 9.0]], [1.0, 2.0, 3.0]) is None


# --------------------------------------------------------------------------- #
# MCO con errores estándar
# --------------------------------------------------------------------------- #

def _diseno(filas: list[tuple[float, float]]) -> list[list[float]]:
    return [[1.0, x, z] for x, z in filas]


def test_minimos_cuadrados_ajuste_perfecto() -> None:
    filas = [(float(i), float(i % 4)) for i in range(15)]
    ys = [1.0 + 0.5 * x + 2.0 * z for x, z in filas]
    ajuste = _minimos_cuadrados(_diseno(filas), ys)
    assert ajuste is not None
    assert ajuste["coeficientes"] == pytest.approx([1.0, 0.5, 2.0], abs=1e-7)
    assert ajuste["r2"] == pytest.approx(1.0, abs=1e-9)
    assert ajuste["n"] == 15
    assert ajuste["gl"] == 15 - 3


def test_minimos_cuadrados_descuenta_los_grados_absorbidos() -> None:
    """Los efectos fijos no son columnas de X pero sí se estimaron: tienen que costar gl."""
    filas = [(float(i), float(i % 4)) for i in range(20)]
    ys = [1.0 + 0.5 * x + 2.0 * z + (i % 5) * 0.01 for i, (x, z) in enumerate(filas)]
    ajuste = _minimos_cuadrados(_diseno(filas), ys, gl_absorbidos=5)
    assert ajuste is not None and ajuste["gl"] == 20 - 3 - 5


def test_minimos_cuadrados_sin_grados_de_libertad_devuelve_none() -> None:
    filas = [(1.0, 2.0), (2.0, 1.0), (3.0, 7.0)]
    assert _minimos_cuadrados(_diseno(filas), [1.0, 2.0, 3.0]) is None


def test_error_agrupado_es_mas_ancho_que_el_clasico() -> None:
    """El punto entero de agrupar por stint.

    Se fabrican 20 grupos de 20 observaciones donde el ruido es IDÉNTICO dentro del grupo. El
    error clásico cree que hay 400 observaciones independientes; el agrupado sabe que hay 20.
    Si el sandwich estuviera mal, el error agrupado saldría igual o más angosto.
    """
    rng = random.Random(11)
    X: list[list[float]] = []
    ys: list[float] = []
    grupos: list[int] = []
    for g in range(20):
        choque = rng.gauss(0, 1.5)  # el shock del stint: no cambia dentro del grupo
        for i in range(20):
            x = float(i)
            X.append([1.0, x])
            ys.append(1.0 + 0.05 * x + choque)
            grupos.append(g)
    ajuste = _minimos_cuadrados(X, ys, conglomerados=grupos)
    assert ajuste is not None
    assert ajuste["conglomerados"] == 20
    assert ajuste["gl"] == 19, "con conglomerados los gl los manda G, no n"
    assert ajuste["errores"][0] > ajuste["errores_clasicos"][0]


def test_error_agrupado_necesita_mas_grupos_que_parametros() -> None:
    """Con 2 grupos y 2 parámetros el sandwich no es estimable: se queda con el clásico."""
    X = [[1.0, float(i)] for i in range(12)]
    ys = [1.0 + 0.3 * x for _, x in ((0, f) for f in range(12))]
    ajuste = _minimos_cuadrados(X, ys, conglomerados=[0] * 6 + [1] * 6)
    assert ajuste is not None and ajuste["conglomerados"] is None


# --------------------------------------------------------------------------- #
# Efectos fijos (Frisch-Waugh-Lovell)
# --------------------------------------------------------------------------- #

def test_efectos_fijos_recupera_pendiente_e_interceptos() -> None:
    """Tres grupos con niveles muy distintos y una sola pendiente común."""
    niveles = {"VER": 10.0, "HAM": 12.0, "ALO": 15.0}
    claves, xs, ys = [], [], []
    for piloto, nivel in niveles.items():
        for i in range(8):
            claves.append(piloto)
            xs.append([float(i)])
            ys.append(nivel + 0.05 * i)
    ajuste = _efectos_fijos(claves, xs, ys)
    assert ajuste is not None
    assert ajuste["coeficientes"][0] == pytest.approx(0.05, abs=1e-9)
    for piloto, nivel in niveles.items():
        assert ajuste["interceptos"][piloto] == pytest.approx(nivel, abs=1e-7)


def test_efectos_fijos_equivale_a_meter_variables_dummy() -> None:
    """La promesa del centrado por grupo: misma pendiente que la regresión con dummies.

    Si esto falla, el ahorro de no construir 20 columnas salió caro.
    """
    rng = random.Random(7)
    grupos = ["A", "B", "C", "D"]
    nivel = {g: 10.0 + 3.0 * i for i, g in enumerate(grupos)}
    claves, xs, ys = [], [], []
    for g in grupos:
        for i in range(10):
            claves.append(g)
            xs.append([float(i)])
            ys.append(nivel[g] + 0.07 * i + rng.gauss(0, 0.2))

    centrado = _efectos_fijos(claves, xs, ys)
    con_dummies = _regresion(
        [[fila[0]] + [1.0 if c == g else 0.0 for g in grupos[1:]] for fila, c in zip(xs, claves, strict=True)],
        ys,
    )
    assert centrado is not None and con_dummies is not None
    assert centrado["coeficientes"][0] == pytest.approx(con_dummies[1], abs=1e-7)


def test_efectos_fijos_exige_al_menos_dos_grupos() -> None:
    claves = ["VER"] * 10
    assert _efectos_fijos(claves, [[float(i)] for i in range(10)], [float(i) for i in range(10)]) is None


def test_efectos_fijos_descarta_grupos_de_una_sola_observacion() -> None:
    """Un grupo con una vuelta no aporta variación interna: su intercepto la absorbería entera."""
    claves = ["A"] * 6 + ["B"] * 6 + ["C"]
    xs = [[float(i)] for i in range(13)]
    ys = [1.0 + 0.5 * i for i in range(13)]
    ajuste = _efectos_fijos(claves, xs, ys, min_por_grupo=2)
    assert ajuste is not None
    assert ajuste["grupos"] == 2
    assert ajuste["vueltas_descartadas"] == 1


# --------------------------------------------------------------------------- #
# Presentación de cifras
# --------------------------------------------------------------------------- #

def test_intervalo_usa_196_errores_estandar() -> None:
    """Con el factor en 2 en vez de 1,96 el intervalo saldría 2 % más ancho y nadie lo notaría:
    por eso se fija con un error grande, donde el redondeo a 3 decimales no puede tapar la
    diferencia."""
    assert _intervalo(1.0, 0.5) == pytest.approx([0.02, 1.98], abs=1e-6)
    assert _intervalo(0.050, 0.010) == pytest.approx([0.03, 0.07], abs=1e-6)


def test_intervalo_sin_error_no_inventa_intervalo() -> None:
    assert _intervalo(0.05, None) is None


def test_redondear_deja_pasar_lo_que_no_es_numero() -> None:
    assert _redondear("sin_ritmo_de_campo") == "sin_ritmo_de_campo"
    assert _redondear(None) is None
    assert _redondear(1.23456, 2) == 1.23


def test_chi2_cola_cerca_del_valor_de_tabla() -> None:
    """chi2 con 10 gl: el valor crítico al 5 % es 18,307. La aproximación debe rondar 0,05."""
    p = _chi2_cola(18.307, 10)
    assert p is not None and 0.04 < p < 0.06


def test_chi2_cola_rechaza_argumentos_imposibles() -> None:
    assert _chi2_cola(5.0, 0) is None
    assert _chi2_cola(-1.0, 10) is None
