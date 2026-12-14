"""Cada cifra que afirman CLAUDE.md, el README y el plan, recalculada desde los CSV.

Esta es la prueba que más falta hacía. Revisando la PR de la etapa 7 aparecieron tres números
mal en los documentos —la amortización mediana era del subgrupo y no del total, la diferencia
con `lane_duration` decía −0,12 cuando es −0,13, y el CSV tenía 33 columnas y no 32— y los tres
habían pasado por una lectura mía sin que nada los atajara. Un documento que cita un número que
los datos no respaldan es peor que no citarlo.

Cada prueba recalcula la cifra y además exige que el texto exacto aparezca en el documento. Así
se cae de los dos lados: si cambian los datos sin actualizar el texto, y si alguien edita el
texto sin mirar los datos.
"""

from __future__ import annotations

import statistics as est

import pytest
from conftest import RAIZ, leer_csv, numero

from datos_f1 import _prueba_de_signo

PARADAS = "f1_paradas_2024_2026.csv"
CLAUDE = (RAIZ / "CLAUDE.md").read_text(encoding="utf-8")
LEEME = (RAIZ / "README.md").read_text(encoding="utf-8")
PLAN = (RAIZ / "docs" / "plan-de-ejecucion.md").read_text(encoding="utf-8")
DOCUMENTOS = {"CLAUDE.md": CLAUDE, "README.md": LEEME, "plan-de-ejecucion.md": PLAN}


def _paradas_normales() -> list[dict[str, str]]:
    _, filas = leer_csv(PARADAS)
    return [f for f in filas
            if numero(f, "costo_neto_seg") is not None and f["bajo_neutralizacion"].strip().lower() != "true"]


def _mediana(filas: list[dict[str, str]], columna: str) -> float:
    valores = [v for v in (numero(f, columna) for f in filas) if v is not None]
    return est.median(valores)


def _citado(texto: str, *documentos: str) -> None:
    """El texto tiene que estar tal cual en al menos uno de los documentos indicados."""
    assert any(texto in DOCUMENTOS[d] for d in documentos), (
        f"ningún documento de {list(documentos)} cita «{texto}». Si la cifra cambió, actualiza "
        "el documento; si el documento cambió, revisa el dato."
    )


# --------------------------------------------------------------------------- #
# Cobertura
# --------------------------------------------------------------------------- #

def test_el_total_de_paradas_y_carreras_es_el_declarado() -> None:
    _, filas = leer_csv(PARADAS)
    assert len(filas) == 2586
    assert len({f["session_key"] for f in filas}) == 71
    _citado("2.586 paradas", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("71 carreras", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")


def test_la_cobertura_declarada_es_la_real() -> None:
    _, filas = leer_csv(PARADAS)
    medibles = [f for f in filas if numero(f, "costo_neto_seg") is not None]
    assert len(medibles) == 1828
    assert round(len(medibles) / len(filas) * 100, 1) == 70.7
    _citado("1.828 medibles (70,7 %)", "CLAUDE.md", "plan-de-ejecucion.md")


def test_el_reparto_entre_carrera_normal_y_neutralizacion_es_el_declarado() -> None:
    _, filas = leer_csv(PARADAS)
    normales = _paradas_normales()
    neutras = [f for f in filas
               if numero(f, "costo_neto_seg") is not None and f["bajo_neutralizacion"].strip().lower() == "true"]
    assert (len(normales), len(neutras)) == (1497, 331)
    _citado("1.497", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("331", "CLAUDE.md", "plan-de-ejecucion.md")


# --------------------------------------------------------------------------- #
# Las cifras de titular
# --------------------------------------------------------------------------- #

def test_el_costo_neto_mediano_es_2285() -> None:
    assert round(_mediana(_paradas_normales(), "costo_neto_seg"), 2) == 22.85
    for documento in ("CLAUDE.md", "README.md", "plan-de-ejecucion.md"):
        assert "22,85" in DOCUMENTOS[documento], f"{documento} dejó de citar el costo neto mediano"


def test_el_perfil_de_vueltas_es_el_declarado() -> None:
    """+3,98 entrada, +19,14 salida, −0,11 calentamiento. El tercero es el hallazgo: la vuelta
    de calentamiento no cuesta nada medible."""
    normales = _paradas_normales()
    assert round(_mediana(normales, "perdida_entrada"), 2) == 3.98
    assert round(_mediana(normales, "perdida_salida"), 2) == 19.14
    assert round(_mediana(normales, "perdida_calentamiento"), 2) == -0.11
    for texto in ("3,98", "19,14", "−0,11"):
        _citado(texto, "CLAUDE.md", "plan-de-ejecucion.md")


def test_la_parada_bajo_neutralizacion_cuesta_2196() -> None:
    _, filas = leer_csv(PARADAS)
    neutras = [f for f in filas
               if numero(f, "costo_neto_seg") is not None and f["bajo_neutralizacion"].strip().lower() == "true"]
    assert round(est.median([numero(f, "costo_neto_seg") for f in neutras]), 2) == 21.96
    _citado("21,96", "CLAUDE.md", "plan-de-ejecucion.md")


def test_la_diferencia_con_lane_duration_es_013() -> None:
    """La cifra que estaba mal en la PR de la etapa 7. Ahora no puede volver a estarlo."""
    assert round(_mediana(_paradas_normales(), "diferencia_con_lane_duration"), 2) == -0.13
    _citado("−0,13", "CLAUDE.md", "plan-de-ejecucion.md")


def test_el_rango_por_circuito_va_de_spa_a_imola() -> None:
    normales = _paradas_normales()
    por_circuito: dict[str, list[float]] = {}
    for fila in normales:
        por_circuito.setdefault(fila["circuito"], []).append(numero(fila, "costo_neto_seg"))
    grandes = {c: est.median(v) for c, v in por_circuito.items() if len(v) >= 15}
    assert len(grandes) == 25, "cambió cuántos circuitos tienen 15 paradas o más"
    barato = min(grandes, key=lambda c: grandes[c])
    caro = max(grandes, key=lambda c: grandes[c])
    assert barato.startswith("Spa") and round(grandes[barato], 2) == 19.14
    assert caro == "Imola" and round(grandes[caro], 2) == 28.22
    _citado("19,1", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")
    _citado("28,2", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")


# --------------------------------------------------------------------------- #
# El resultado negativo del tráfico: lo más fácil de citar mal
# --------------------------------------------------------------------------- #

def test_apretar_el_umbral_de_trafico_no_agranda_el_efecto() -> None:
    """El resultado que desmiente la explicación aerodinámica.

    Si una edición futura del código o de los datos hiciera que a 0,5 s el efecto SÍ fuera mayor,
    la conclusión publicada ('no es aerodinámica, es composición') dejaría de ser cierta y esta
    prueba tiene que avisar.
    """
    normales = [f for f in _paradas_normales()
                if numero(f, "gap_en_la_salida") is not None
                and numero(f, "ganancia_por_vuelta_tras_parar") is not None]
    assert len(normales) == 1493

    def ganancias(umbral: float) -> tuple[float, float, int]:
        cerca = [numero(f, "ganancia_por_vuelta_tras_parar") for f in normales if numero(f, "gap_en_la_salida") < umbral]
        lejos = [numero(f, "ganancia_por_vuelta_tras_parar") for f in normales if numero(f, "gap_en_la_salida") >= umbral]
        return round(est.median(cerca), 2), round(est.median(lejos), 2), len(cerca)

    cerca_05, lejos_05, n_05 = ganancias(0.5)
    cerca_15, lejos_15, n_15 = ganancias(1.5)
    assert (n_05, n_15) == (61, 285)
    assert cerca_05 == lejos_05 == 1.27, "a 0,5 s no hay diferencia: ese es el resultado"
    assert (cerca_15, lejos_15) == (1.20, 1.29)
    assert lejos_15 - cerca_15 > lejos_05 - cerca_05, (
        "el efecto crece al AFLOJAR el umbral, no al apretarlo: por eso no es aerodinámica"
    )
    _citado("1,27 contra 1,27", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")


def test_el_reparto_de_trafico_es_el_declarado() -> None:
    normales = [f for f in _paradas_normales() if numero(f, "gap_en_la_salida") is not None]
    en_trafico = [f for f in normales if f["salio_en_trafico"].strip().lower() == "true"]
    assert (len(normales), len(en_trafico)) == (1493, 285)
    _citado("285", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")


def test_la_amortizacion_mediana_es_del_total_y_no_de_un_subgrupo() -> None:
    """El error exacto que se coló en la etapa 7: la fila del total traía la cifra del grupo que
    salió a pista libre."""
    normales = _paradas_normales()
    total = round(_mediana(normales, "vueltas_para_amortizar"), 1)
    libre = round(est.median([numero(f, "vueltas_para_amortizar") for f in normales
                              if f["salio_en_trafico"].strip().lower() == "false"
                              and numero(f, "vueltas_para_amortizar") is not None]), 1)
    trafico = round(est.median([numero(f, "vueltas_para_amortizar") for f in normales
                                if f["salio_en_trafico"].strip().lower() == "true"
                                and numero(f, "vueltas_para_amortizar") is not None]), 1)
    assert total == 16.0 and libre == 15.6 and trafico == 17.4, (total, libre, trafico)
    _citado("16,0 vueltas (15,6 a pista libre · 17,4 en tráfico)", "CLAUDE.md", "plan-de-ejecucion.md")


# --------------------------------------------------------------------------- #
# Temporadas
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    ("ano", "vueltas", "limpias", "porcentaje", "carreras"),
    [(2024, 26629, 18293, "68,7 %", 24), (2025, 26265, 18520, "70,5 %", 24), (2026, 26907, 17309, "64,3 %", 23)],
)
def test_las_vueltas_de_cada_temporada_son_las_declaradas(
    ano: int, vueltas: int, limpias: int, porcentaje: str, carreras: int
) -> None:
    _, filas = leer_csv(f"f1_temporada_{ano}_Race_vueltas.csv")
    _, indice = leer_csv(f"f1_temporada_{ano}_Race_carreras.csv")
    assert len(filas) == vueltas
    assert sum(1 for f in filas if f["limpia"].strip().lower() == "true") == limpias
    assert len(indice) == carreras
    _citado(f"{vueltas:,}".replace(",", "."), "CLAUDE.md", "plan-de-ejecucion.md")
    _citado(porcentaje, "CLAUDE.md", "plan-de-ejecucion.md")


def test_el_readme_declara_bien_el_total_de_las_tres_temporadas() -> None:
    total = limpias = 0
    for ano in (2024, 2025, 2026):
        _, filas = leer_csv(f"f1_temporada_{ano}_Race_vueltas.csv")
        total += len(filas)
        limpias += sum(1 for f in filas if f["limpia"].strip().lower() == "true")
    assert (total, limpias) == (79801, 54122)
    _citado("79.801", "README.md")
    _citado("54.122", "README.md")


# --------------------------------------------------------------------------- #
# Etapa 8: la validación dejando carreras afuera
# --------------------------------------------------------------------------- #

VALIDACION = "f1_validacion_2024_2025_2026.csv"


def _validacion(compuesto: str | None = None) -> list[dict[str, str]]:
    _, filas = leer_csv(VALIDACION)
    return [f for f in filas if compuesto is None or f["compound"] == compuesto]


def test_el_alcance_de_la_validacion_es_el_declarado() -> None:
    filas = _validacion()
    assert len(filas) == 165
    assert len({f["session_key"] for f in filas}) == 68
    assert len({f["circuito"] for f in filas}) == 26
    assert sum(int(f["vueltas_evaluadas"]) for f in filas) == 53473
    assert sum(int(f["stints_evaluados"]) for f in filas) == 3130
    _citado("68 carreras", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")
    _citado("26 circuitos", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("53.473 vueltas", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("3.130 stints", "plan-de-ejecucion.md")
    _citado("165 filas", "plan-de-ejecucion.md")


@pytest.mark.parametrize(
    ("compuesto", "carreras", "nada", "calendario", "circuito", "encogido", "piso"),
    [
        ("SOFT", 37, "0,0186", "0,0173", "0,0124", "0,0128", "0,0059"),
        ("MEDIUM", 64, "0,0180", "0,0194", "0,0193", "0,0193", "0,0032"),
        ("HARD", 58, "0,0183", "0,0186", "0,0191", "0,0171", "0,0022"),
        ("INTERMEDIATE", 6, "0,1096", "0,0859", "0,0894", "0,0859", "0,0107"),
    ],
)
def test_la_tabla_de_errores_por_compuesto_sale_del_csv(
    compuesto: str, carreras: int, nada: str, calendario: str, circuito: str, encogido: str, piso: str
) -> None:
    """La tabla que publican los tres documentos, recalculada fila por fila."""
    filas = _validacion(compuesto)
    assert len(filas) == carreras
    esperado = {
        "error_carrera_sin_degradacion": nada,
        "error_carrera_calendario": calendario,
        "error_carrera_circuito": circuito,
        "error_carrera_encogido": encogido,
        "error_pendiente_observada": piso,
    }
    for columna, texto in esperado.items():
        mediana = _mediana(filas, columna)
        assert f"{mediana:.4f}".replace(".", ",") == texto, f"{compuesto}/{columna}: {mediana:.4f}"
        _citado(texto, "CLAUDE.md", "plan-de-ejecucion.md")


def test_el_promedio_del_calendario_no_le_gana_a_no_degradarse() -> None:
    """El hallazgo de la etapa 8: si esto dejara de ser cierto, hay que reescribir los tres documentos."""
    victorias = {}
    for compuesto in ("SOFT", "MEDIUM", "HARD"):
        filas = _validacion(compuesto)
        victorias[compuesto] = (
            sum(1 for f in filas
                if numero(f, "error_carrera_calendario") < numero(f, "error_carrera_sin_degradacion")),
            len(filas),
        )
    assert victorias["MEDIUM"] == (30, 64)
    assert victorias["HARD"] == (31, 58)
    assert victorias["SOFT"] == (14, 37)
    # El reclamo no es que el calendario pierda siempre, sino que no le gana: en HARD gana 31
    # de 58, medio punto por encima del azar. Lo que se exige es que la prueba de signo pareada
    # no lo respalde en ningún compuesto.
    for compuesto, (gana, total) in victorias.items():
        p_valor = _prueba_de_signo(gana, total)
        assert p_valor > 0.05, (
            f"{compuesto}: el calendario empezó a ganarle a no degradarse (p = {p_valor}). "
            "La conclusión de la etapa 8 cambió y hay que reescribir los tres documentos."
        )
    _citado("30 de 64", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")
    _citado("31 de 58", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("14 de 37", "plan-de-ejecucion.md")


def test_el_circuito_ya_no_le_gana_al_calendario_en_ningun_compuesto() -> None:
    """Esto lo cambió la etapa 8b, y es el dato más caro del proyecto hasta ahora.

    Con el filtro del 107 % el circuito le ganaba al calendario en HARD 36 de 55 veces, con
    p = 0,030: era el único hallazgo significativo de la etapa 8. Midiendo las vueltas mejor,
    la ventaja se deshizo —32 de 55, p = 0,281—. No es que el filtro nuevo esconda la señal:
    el piso de ruido bajó de 0,0033 a 0,0022 s/vuelta, o sea que cada carrera quedó MEJOR
    medida, y con mejor medición resultó que la ventaja no estaba.
    """
    esperado = {"SOFT": (16, 30), "MEDIUM": (34, 60), "HARD": (32, 55)}
    for compuesto, cuenta in esperado.items():
        filas = [f for f in _validacion(compuesto) if f["pendiente_circuito"]]
        gana = sum(1 for f in filas
                   if numero(f, "error_carrera_circuito") < numero(f, "error_carrera_calendario"))
        assert (gana, len(filas)) == cuenta
        p_valor = _prueba_de_signo(gana, len(filas))
        assert p_valor > 0.05, (
            f"{compuesto}: el circuito volvió a ganarle al calendario (p = {p_valor}). "
            "Si eso pasa, la conclusión de la etapa 8b cambió y hay que reescribir los documentos."
        )
    _citado("32 de 55", "CLAUDE.md", "README.md", "plan-de-ejecucion.md")


def test_el_reparto_de_victorias_por_fila_es_el_declarado() -> None:
    filas = _validacion()
    victorias = {m: sum(1 for f in filas if f["ganador_en_la_carrera"] == m)
                 for m in ("sin_degradacion", "calendario", "circuito", "circuito_encogido")}
    assert victorias == {"sin_degradacion": 44, "calendario": 45, "circuito": 52,
                         "circuito_encogido": 24}
    assert sum(1 for f in filas if not f["pendiente_circuito"]) == 16
    _citado("`sin_degradacion` gana 44", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("16 de 165 filas", "plan-de-ejecucion.md")


def test_el_peso_que_se_le_da_al_circuito_es_el_declarado() -> None:
    """0,90 a 0,99: si la dispersión entre circuitos bajara, el encogimiento cambiaría de sentido."""
    pesos = {c: _mediana(_validacion(c), "peso_al_circuito") for c in ("SOFT", "MEDIUM", "HARD")}
    assert min(pesos.values()) >= 0.90 and max(pesos.values()) <= 0.995
    _citado("0,90 a 0,99", "CLAUDE.md", "plan-de-ejecucion.md")


# --------------------------------------------------------------------------- #
# Etapa 8b: el filtro de ritmo
# --------------------------------------------------------------------------- #

def test_el_filtro_nuevo_deja_de_acuerdo_a_las_dos_mitades_de_la_carrera() -> None:
    """La evidencia de la etapa 8b, recalculada entera: 1,3 s de cómputo bien gastados.

    No alcanza con citar el resultado en un documento: la afirmación «este filtro mide mejor»
    es la que justifica haber rehecho los tres CSV de temporada y haber cambiado la conclusión
    de la etapa 8. Si algún día deja de ser cierta, esta prueba lo dice antes que nadie.
    """
    from scripts.comparar_filtros import EXCESO_DE_RITMO as exceso
    from scripts.comparar_filtros import (
        UMBRAL_VIEJO,
        aplicar,
        cargar,
        desacuerdos,
    )

    esperado = {
        # compuesto -> (gana, total) con las tres temporadas y 20 particiones
        "SOFT": (26, 38),
        "MEDIUM": (49, 64),
        "HARD": (44, 53),
    }
    carreras = cargar([2024, 2025, 2026])
    assert len(carreras) == 71
    for filas in carreras.values():
        aplicar(filas, "viejo", UMBRAL_VIEJO)
    viejos = desacuerdos(carreras, 20)
    # Reconstruir la regla vieja desde el CSV tiene que devolver las 57.894 vueltas limpias que
    # el archivo traía antes de la etapa 8b: si no, la comparación sería contra otra cosa.
    assert sum(1 for v in carreras.values() for f in v if f["limpia"]) == 57894
    for filas in carreras.values():
        aplicar(filas, "nuevo", exceso)
    nuevos = desacuerdos(carreras, 20)
    assert sum(1 for v in carreras.values() for f in v if f["limpia"]) == 54122

    for compuesto, (gana_esperado, total_esperado) in esperado.items():
        comunes = [k for k in nuevos if k[1] == compuesto and k in viejos]
        gana = sum(1 for k in comunes if nuevos[k] < viejos[k])
        assert (gana, len(comunes)) == (gana_esperado, total_esperado), compuesto
        p_valor = _prueba_de_signo(gana, len(comunes))
        assert p_valor < 0.05, (
            f"{compuesto}: el filtro nuevo dejó de mejorar el acuerdo entre mitades "
            f"(p = {p_valor}). Sin eso, el cambio de la etapa 8b no se sostiene."
        )
    _citado("49 de 64", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("44 de 53", "CLAUDE.md", "plan-de-ejecucion.md")
    _citado("15 de 16", "CLAUDE.md", "plan-de-ejecucion.md")


def test_las_vueltas_que_el_filtro_nuevo_corta_y_rescata_son_las_declaradas() -> None:
    """Cuántas vueltas cambiaron de bando, que es el costo y el beneficio del cambio."""
    total = limpias = 0
    for ano in (2024, 2025, 2026):
        _, filas = leer_csv(f"f1_temporada_{ano}_Race_vueltas.csv")
        total += len(filas)
        limpias += sum(1 for f in filas if f["limpia"].strip().lower() == "true")
        assert "ritmo_atipico" not in {f["motivo_exclusion"] for f in filas}
    assert (total, limpias) == (79801, 54122)
    # El filtro nuevo es MÁS estricto en total, no menos: la queja del plan era que el viejo
    # borraba vueltas buenas, y es cierto, pero también dejaba pasar vueltas malas en mitad
    # del stint. Decir solo la mitad de eso sería vender el cambio.
    assert limpias < 57894
    _citado("67,8 %", "CLAUDE.md", "plan-de-ejecucion.md")
