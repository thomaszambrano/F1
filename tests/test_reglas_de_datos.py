"""Las reglas que deciden qué dato entra y qué dato se descarta, con filas sintéticas.

Son las funciones donde un cambio aparentemente inocuo mueve todas las cifras del repo: qué
vuelta cuenta como neutralizada, cómo se leen las fechas de OpenF1, qué columnas se tiran antes
de mostrarle una fila al modelo, y con qué nombre salen los resúmenes.
"""

from __future__ import annotations

import pytest

from cache import TTL_HISTORICO, TTL_LISTADOS, TTL_RECIENTE, recien_corrida, ttl_de
from comun import nombre_archivo_seguro
from datos_f1 import (
    _a_fecha,
    _resumen_distribucion,
    _sin_segmentos,
    _veredicto_imposicion,
    _vueltas_neutralizadas,
)

# --------------------------------------------------------------------------- #
# Vueltas neutralizadas
# --------------------------------------------------------------------------- #

def _evento(vuelta: int, mensaje: str = "", bandera: str = "", categoria: str = "") -> dict:
    return {"lap_number": vuelta, "message": mensaje, "flag": bandera, "category": categoria,
            "date": f"2024-07-21T14:{vuelta:02d}:00+00:00"}


def test_safety_car_desplegado_y_retirado_ensucia_el_tramo_entero() -> None:
    eventos = [_evento(10, "SAFETY CAR DEPLOYED"), _evento(14, "SAFETY CAR IN THIS LAP")]
    assert _vueltas_neutralizadas(eventos, 50) == {10, 11, 12, 13, 14, 15}


def test_safety_car_sin_retiro_ensucia_hasta_el_final() -> None:
    """Si la carrera termina bajo safety car, no hay mensaje de retiro: no se puede asumir que
    se limpió en la vuelta siguiente."""
    assert _vueltas_neutralizadas([_evento(48, "SAFETY CAR DEPLOYED")], 50) == {48, 49, 50}


def test_bandera_amarilla_ensucia_la_vuelta_y_la_siguiente() -> None:
    assert _vueltas_neutralizadas([_evento(7, bandera="YELLOW")], 50) == {7, 8}


def test_no_se_sale_del_rango_de_la_carrera() -> None:
    """La vuelta 51 de una carrera de 50 no existe: marcarla rompería cualquier join posterior."""
    assert _vueltas_neutralizadas([_evento(50, bandera="YELLOW")], 50) == {50}


def test_eventos_sin_numero_de_vuelta_se_ignoran() -> None:
    """OpenF1 manda mensajes de pista sin lap_number; no se pueden atribuir a ninguna vuelta."""
    assert _vueltas_neutralizadas([{"message": "SAFETY CAR DEPLOYED", "lap_number": None}], 50) == set()


# --------------------------------------------------------------------------- #
# Fechas y filas crudas
# --------------------------------------------------------------------------- #

def test_a_fecha_lee_el_formato_de_openf1() -> None:
    fecha = _a_fecha("2024-07-21T13:05:33.123000+00:00")
    assert fecha is not None and (fecha.year, fecha.month, fecha.day) == (2024, 7, 21)


@pytest.mark.parametrize("valor", [None, "", "no es una fecha", 0, [], {}])
def test_a_fecha_devuelve_none_en_vez_de_reventar(valor: object) -> None:
    """Una fecha rara en una fila de 25.000 no puede tumbar la carrera entera."""
    assert _a_fecha(valor) is None


def test_sin_segmentos_quita_las_columnas_de_sectores() -> None:
    """`segments_sector_1` son listas de códigos por microsector: llenan el contexto y no se usan."""
    fila = {"driver_number": 1, "lap_duration": 80.1, "segments_sector_1": [2049, 2049], "segments_sector_2": []}
    limpia = _sin_segmentos(fila)
    assert "segments_sector_1" not in limpia and "segments_sector_2" not in limpia
    assert limpia["driver_number"] == 1 and limpia["lap_duration"] == 80.1


def test_nombre_archivo_seguro_no_deja_salir_de_salidas() -> None:
    """El nombre lo propone el modelo: una ruta relativa ahí escribiría fuera de la carpeta."""
    for intento in ("../../etc/passwd", "/tmp/fuga", "..\\..\\windows"):
        assert "/" not in nombre_archivo_seguro(intento)
        assert "\\" not in nombre_archivo_seguro(intento)
        assert ".." not in nombre_archivo_seguro(intento)


# --------------------------------------------------------------------------- #
# Nombres de los resúmenes: son contrato con el agente y con los informes
# --------------------------------------------------------------------------- #

def test_resumen_distribucion_tiene_las_claves_que_citan_los_informes() -> None:
    resumen = _resumen_distribucion([18.0, 20.0, 22.0, 24.0, 30.0])
    assert set(resumen) == {"paradas", "mediana_seg", "promedio_seg", "p25_seg", "p75_seg",
                            "minimo_seg", "maximo_seg"}
    assert resumen["paradas"] == 5
    assert resumen["mediana_seg"] == 22.0


def test_resumen_distribucion_prefiere_la_mediana_al_promedio() -> None:
    """Una parada con bandera roja encima no debe mover la cifra que se reporta."""
    normales = [20.0, 21.0, 22.0, 23.0, 24.0]
    con_atipico = [*normales, 1540.0]
    assert _resumen_distribucion(con_atipico)["mediana_seg"] == pytest.approx(22.5, abs=0.01)
    assert _resumen_distribucion(con_atipico)["promedio_seg"] > 250


def test_resumen_distribucion_vacio_no_inventa_cifras() -> None:
    assert _resumen_distribucion([]) == {"paradas": 0}


def test_veredicto_de_la_imposicion_dice_la_verdad_en_los_tres_casos() -> None:
    assert _veredicto_imposicion(2, 2, 0.001, 0.05).startswith("SIN EVIDENCIA")
    assert _veredicto_imposicion(10, 9, 0.005, 0.05).startswith("DEFENDIBLE")
    assert _veredicto_imposicion(11, 5, 0.030, 0.047).startswith("NO VALIDADA")


def test_veredicto_no_valida_aunque_coincidan_si_el_sesgo_es_grande() -> None:
    """Coincidir en el 90 % de las carreras no basta si el sesgo mediano es del tamaño del efecto."""
    assert _veredicto_imposicion(10, 9, 0.040, 0.047).startswith("NO VALIDADA")


# --------------------------------------------------------------------------- #
# Caché: el TTL por edad de sesión (etapa 6c)
# --------------------------------------------------------------------------- #

def test_una_sesion_historica_no_vence() -> None:
    assert ttl_de("laps", "2024-07-21T15:00:00+00:00") == TTL_HISTORICO


def test_una_sesion_de_hace_horas_vence_en_una_hora() -> None:
    """OpenF1 todavía está completando una carrera recién corrida: guardarla para siempre
    congela datos a medias."""
    from datetime import UTC, datetime, timedelta

    hace_tres_horas = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    assert recien_corrida(hace_tres_horas) is True
    assert ttl_de("laps", hace_tres_horas) == TTL_RECIENTE


def test_los_listados_siempre_vencen() -> None:
    """`sessions` y `meetings` crecen durante la temporada en curso."""
    assert ttl_de("sessions") == TTL_LISTADOS
    assert ttl_de("meetings", "2024-07-21T15:00:00+00:00") == TTL_LISTADOS


def test_recien_corrida_con_fecha_invalida_es_falso() -> None:
    assert recien_corrida(None) is False
    assert recien_corrida("no es fecha") is False
