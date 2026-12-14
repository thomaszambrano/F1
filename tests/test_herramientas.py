"""Las herramientas como contrato con el modelo: nombres, esquemas y descripciones.

La descripción de una herramienta ES prompt. Si cita una columna que el CSV no tiene, el agente
la va a buscar, no la va a encontrar, y va a improvisar. Por eso aquí se comprueba que cada
nombre con pinta de columna que aparece en una descripción exista de verdad en alguna lista de
columnas, en algún esquema o en el vocabulario declarado de OpenF1.
"""

from __future__ import annotations

import inspect
import re

import pytest

import datos_f1
from datos_f1 import (
    COLUMNAS_INDICE_TEMPORADA,
    COLUMNAS_MULTICARRERA,
    COLUMNAS_PARADAS,
    COLUMNAS_TEMPORADA,
    COLUMNAS_VUELTAS,
    ENDPOINTS,
    crear_servidor_f1,
)


def _herramientas_del_modulo() -> list:
    """Toda herramienta definida en datos_f1, sacada del módulo y no de una lista a mano.

    Escribirla a mano era el agujero: la prueba de registro comparaba esa lista consigo misma,
    así que una herramienta nueva sin registrar pasaba igual. Sacándola del módulo, agregar una
    herramienta obliga a registrarla y a que cumpla todo lo que se comprueba más abajo.
    """
    vistos = {}
    for nombre in dir(datos_f1):
        objeto = getattr(datos_f1, nombre)
        if all(hasattr(objeto, campo) for campo in ("name", "description", "input_schema", "handler")):
            vistos[objeto.name] = objeto
    return [vistos[n] for n in sorted(vistos)]


HERRAMIENTAS = _herramientas_del_modulo()

TODAS_LAS_COLUMNAS = set(
    COLUMNAS_VUELTAS + COLUMNAS_TEMPORADA + COLUMNAS_INDICE_TEMPORADA
    + COLUMNAS_MULTICARRERA + COLUMNAS_PARADAS
)

# Nombres que no son columnas de un CSV pero sí vocabulario legítimo de las descripciones:
# campos crudos de OpenF1, parámetros, claves de los resúmenes que devuelve cada herramienta y
# nombres de las propias herramientas. Agregar uno aquí es una decisión consciente, no un parche.
VOCABULARIO = {
    # campos de OpenF1
    "session_key", "meeting_key", "driver_number", "lap_number", "lap_duration", "date_start",
    "is_pit_out_lap", "stint_number", "tyre_age_at_start", "lap_start", "lap_end", "compound",
    "pit_duration", "lane_duration", "session_name", "session_type", "country_name", "location",
    "circuit_short_name", "date_end", "is_cancelled", "full_name", "name_acronym", "team_name",
    "gap_to_leader", "race_control", "air_temperature", "track_temperature", "segments_sector_1",
    # parámetros de las herramientas
    "umbral_ritmo", "umbral_neutralizacion", "marcar_trafico", "nombre_archivo", "session_keys",
    "min_vueltas", "solo_compuesto", "incluir_crudo", "max_filas", "min_vueltas_carrera",
    "detalle_por_carrera", "max_carreras",
    # claves y modelos de la validación (etapa 8)
    "sin_degradacion", "circuito_encogido", "nivel_carrera", "nivel_stint", "nivel_vuelta",
    "piso_de_ruido_seg_por_vuelta", "error_mediano_de_la_pendiente_seg_por_vuelta",
    "ganador_en_la_carrera", "p_signo", "years_de_referencia",
    # claves de los resúmenes
    "mediana_seg", "promedio_seg", "p25_seg", "p75_seg", "minimo_seg", "maximo_seg",
    "mediana_lane_duration_seg", "en_carrera_normal", "bajo_neutralizacion_real",
    "degradacion_pura_seg_por_vuelta", "degradacion_neta_seg_por_vuelta", "error_estandar",
    "intervalo_95", "vueltas_limpias", "identificable_sola", "degradacion_pura_impuesta",
    "degradacion_pura_local", "error_pura_impuesta", "error_pura_local", "combustible_local",
    "acople_restantes_por_edad", "pilotos_con_dos_stints", "error_neta", "vueltas_restantes",
    "edad_neumatico", "ritmo_atipico", "motivo_exclusion", "motivo_no_calculable",
    "sin_ritmo_de_campo", "campo_en_neutralizacion", "propia_en_stint",
    "sin_referencia_antes", "sin_referencia_despues",
    "perfil_de_vueltas", "contra_lane_duration", "no_calculables", "advertencias",
    # nombres de herramientas y del servidor
    *ENDPOINTS, *(h.name for h in HERRAMIENTAS), "crear_servidor_f1", "datos_f1", "cache",
}

CANDIDATO = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")


# --------------------------------------------------------------------------- #
# Registro
# --------------------------------------------------------------------------- #

def test_el_servidor_registra_todas_las_herramientas_del_modulo() -> None:
    """Si se agrega una herramienta y se olvida registrarla, el agente no la ve nunca."""
    servidor = crear_servidor_f1()
    assert servidor["name"] == "f1"
    assert len(HERRAMIENTAS) >= 9, "se esperaban al menos las 9 herramientas de las etapas 0 a 8"
    registro = inspect.getsource(crear_servidor_f1)
    sin_registrar = [h.name for h in HERRAMIENTAS if f"{h.name}," not in registro]
    assert not sin_registrar, (
        f"definidas con @tool pero ausentes de crear_servidor_f1: {sin_registrar}. "
        "El agente solo ve las que estén en esa lista."
    )


@pytest.mark.parametrize("herramienta", HERRAMIENTAS, ids=lambda h: h.name)
def test_cada_herramienta_tiene_nombre_descripcion_y_esquema(herramienta: object) -> None:
    assert herramienta.name and herramienta.name.islower()
    assert len(herramienta.description) > 200, "una descripción corta es un prompt flojo"
    assert herramienta.input_schema["type"] == "object"
    assert herramienta.input_schema["properties"], "sin propiedades el modelo no sabe qué mandarle"


@pytest.mark.parametrize("herramienta", HERRAMIENTAS, ids=lambda h: h.name)
def test_los_parametros_obligatorios_existen_en_el_esquema(herramienta: object) -> None:
    propiedades = set(herramienta.input_schema["properties"])
    for obligatorio in herramienta.input_schema.get("required", []):
        assert obligatorio in propiedades, f"{herramienta.name}: '{obligatorio}' es obligatorio y no existe"


@pytest.mark.parametrize("herramienta", HERRAMIENTAS, ids=lambda h: h.name)
def test_toda_herramienta_que_escribe_acepta_nombre_de_archivo(herramienta: object) -> None:
    """Si escribe un CSV, el modelo tiene que poder decidir cómo se llama; si no, no."""
    escribe = herramienta.annotations is not None and herramienta.annotations.read_only_hint is False
    tiene_nombre = "nombre_archivo" in herramienta.input_schema["properties"]
    assert escribe == tiene_nombre, f"{herramienta.name}: anotación y esquema no concuerdan"


# --------------------------------------------------------------------------- #
# Las descripciones son prompt
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("herramienta", HERRAMIENTAS, ids=lambda h: h.name)
def test_la_descripcion_no_cita_columnas_que_no_existen(herramienta: object) -> None:
    """El error más caro de este repo: prometerle al modelo un campo que el CSV no trae."""
    citados = set(CANDIDATO.findall(herramienta.description))
    propios = set(herramienta.input_schema["properties"])
    desconocidos = sorted(citados - TODAS_LAS_COLUMNAS - VOCABULARIO - propios)
    assert not desconocidos, (
        f"{herramienta.name} cita nombres que no existen en ninguna lista de columnas ni en el "
        f"vocabulario declarado: {desconocidos}. O está mal escrito, o hay que agregarlo a "
        "VOCABULARIO en esta prueba a sabiendas."
    )


def test_las_herramientas_de_escritura_declaran_que_escriben() -> None:
    """`read_only_hint` le dice al cliente MCP si puede llamar la herramienta sin preguntar."""
    for herramienta in HERRAMIENTAS:
        assert herramienta.annotations is not None, f"{herramienta.name} sin anotaciones"
        if "nombre_archivo" in herramienta.input_schema["properties"]:
            assert herramienta.annotations.read_only_hint is False


def test_ninguna_descripcion_promete_datos_anteriores_a_2023() -> None:
    """El plan gratuito de OpenF1 arranca en 2023: ofrecer 2018 es mandar al agente a un 404."""
    for herramienta in HERRAMIENTAS:
        for ano in ("2018", "2019", "2020", "2021", "2022"):
            assert ano not in herramienta.description, f"{herramienta.name} menciona {ano}"
