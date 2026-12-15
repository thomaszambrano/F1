"""El filtro de ritmo de la etapa 8b: mediana del propio stint en vez del 107 % de la carrera.

Lo que estas pruebas cuidan no es que la función corte vueltas, sino QUÉ vuelta corta. El
filtro viejo comparaba cada vuelta con el mejor tiempo del piloto en toda la carrera, y esa
referencia viene de otras condiciones: en una carrera que empieza mojada, el mejor tiempo se
fija al final en seco y el filtro condena la mitad de la carrera. La regla nueva compara cada
vuelta con su propio stint, y hay una prueba por cada forma conocida de romperla:

  - no puede cortar la tendencia de degradación, que es la señal que se quiere medir;
  - no puede dejar que una vuelta ya excluida contamine la mediana con la que juzga al resto;
  - no puede tocar un stint demasiado corto para tener mediana;
  - y tiene que dejar pasar el stint entero lento, que es el caso que el 107 % aniquilaba.
"""

from __future__ import annotations

from conftest import leer_csv

from datos_f1 import EXCESO_DE_RITMO, MIN_VUELTAS_PARA_MEDIANA, _marcar_lentas_para_su_stint

TEMPORADAS = [f"f1_temporada_{year}_Race_vueltas.csv" for year in (2024, 2025, 2026)]
AJENOS_AL_RITMO = {
    "sin_tiempo", "vuelta_1_arrancada_parada", "salida_de_pits", "entrada_a_pits",
    "neutralizada_sc_o_bandera", "sin_compuesto_en_stints",
}


def _vuelta(numero_vuelta: int, duracion: float | None, *, stint: int = 1, piloto: int = 44,
            limpia: bool = True, motivo: str = "") -> dict:
    return {
        "driver_number": piloto, "lap_number": numero_vuelta, "stint_number": stint,
        "lap_duration": duracion, "limpia": limpia, "motivo_exclusion": motivo,
        "edad_neumatico": numero_vuelta,
    }


def _stint(duraciones: list[float | None], **extra) -> list[dict]:
    return [_vuelta(i + 1, d, **extra) for i, d in enumerate(duraciones)]


# --------------------------------------------------------------------------- #
# Lo que tiene que cortar
# --------------------------------------------------------------------------- #

def test_corta_la_vuelta_que_se_pasa_de_la_mediana_de_su_stint() -> None:
    filas = _stint([90.0, 90.0, 90.0, 90.0, 95.0, 90.0])
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    cortadas = [f for f in filas if not f["limpia"]]
    assert len(cortadas) == 1
    assert cortadas[0]["lap_duration"] == 95.0
    assert cortadas[0]["motivo_exclusion"] == "lenta_para_su_stint"


def test_el_tope_es_relativo_y_no_un_numero_de_segundos() -> None:
    """La misma vuelta sobra en un circuito corto y pasa en uno largo: 1 % no son 1,2 s."""
    corto = _stint([70.0, 70.0, 70.0, 70.0, 71.2, 70.0])
    largo = _stint([120.0, 120.0, 120.0, 120.0, 121.2, 120.0])
    _marcar_lentas_para_su_stint(corto, EXCESO_DE_RITMO)
    _marcar_lentas_para_su_stint(largo, EXCESO_DE_RITMO)
    assert [f["lap_duration"] for f in corto if not f["limpia"]] == [71.2]
    assert all(f["limpia"] for f in largo)


# --------------------------------------------------------------------------- #
# Lo que NO puede cortar
# --------------------------------------------------------------------------- #

def test_no_se_come_la_tendencia_de_degradacion() -> None:
    """Un stint que pierde 0,05 s por vuelta durante 20 vueltas no tiene nada de atípico."""
    filas = _stint([90.0 + 0.05 * i for i in range(20)])
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert all(f["limpia"] for f in filas), "el filtro está amputando la señal que se mide"


def test_deja_pasar_el_stint_entero_lento() -> None:
    """El caso que el 107 % del mejor de la carrera aniquilaba: piso mojado, todo 12 s más lento.

    Con la regla vieja estas seis vueltas se iban enteras, porque el piloto hizo su mejor
    tiempo al final en seco. Con la nueva, el stint se juzga contra sí mismo y sobrevive.
    """
    filas = _stint([102.0, 102.3, 102.1, 102.4, 102.2, 102.5])
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert all(f["limpia"] for f in filas)


def test_no_toca_un_stint_mas_corto_que_el_minimo() -> None:
    filas = _stint([90.0, 90.0, 97.0, 90.0][: MIN_VUELTAS_PARA_MEDIANA - 1])
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert all(f["limpia"] for f in filas), "sin suficientes vueltas no hay mediana que valga"


def test_una_vuelta_ya_excluida_no_contamina_la_mediana() -> None:
    """La vuelta de entrada a boxes es 25 s más lenta y no puede subir el tope de sus vecinas."""
    filas = _stint([90.0, 90.0, 90.0, 90.0, 91.5, 90.0])
    filas.append(_vuelta(7, 115.0, limpia=False, motivo="entrada_a_pits"))
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert [f["lap_duration"] for f in filas if f["motivo_exclusion"] == "lenta_para_su_stint"] == [91.5]
    assert [f for f in filas if f["lap_duration"] == 115.0][0]["motivo_exclusion"] == "entrada_a_pits"


def test_cada_stint_se_juzga_con_su_propia_mediana() -> None:
    """Dos stints del mismo piloto: uno rápido y otro lento. No se mezclan."""
    filas = _stint([90.0] * 6, stint=1) + _stint([100.0] * 6, stint=2)
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert all(f["limpia"] for f in filas)


def test_no_mezcla_pilotos() -> None:
    filas = _stint([90.0] * 6, piloto=44) + _stint([100.0] * 6, piloto=1)
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert all(f["limpia"] for f in filas)


def test_ignora_la_vuelta_sin_tiempo() -> None:
    filas = _stint([90.0, 90.0, None, 90.0, 90.0, 90.0])
    _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
    assert all(f["motivo_exclusion"] != "lenta_para_su_stint" for f in filas)


# --------------------------------------------------------------------------- #
# Contrato de los CSV ya refiltrados
# --------------------------------------------------------------------------- #

def test_los_csv_de_temporada_ya_no_traen_el_motivo_viejo() -> None:
    for nombre in TEMPORADAS:
        _, filas = leer_csv(nombre)
        motivos = {f["motivo_exclusion"] for f in filas}
        assert "ritmo_atipico" not in motivos, f"{nombre} quedó con el filtro viejo"
        assert "lenta_para_su_stint" in motivos
        assert motivos <= AJENOS_AL_RITMO | {"", "lenta_para_su_stint"}, f"{nombre} trae motivos raros"


def test_volver_a_aplicar_el_filtro_sobre_el_csv_no_cambia_nada() -> None:
    """Idempotencia: refiltrar un CSV ya refiltrado tiene que dar exactamente lo mismo.

    Importa porque el filtro depende de la mediana del stint, y la mediana se mueve cuando se
    cortan vueltas. Si refiltrar dos veces no diera lo mismo, el resultado dependería de cuántas
    veces se corrió el script, que es la peor clase de dato.
    """
    for nombre in TEMPORADAS:
        _, crudas = leer_csv(nombre)
        por_carrera: dict[str, list[dict]] = {}
        for c in crudas:
            motivo = c["motivo_exclusion"]
            fila = {
                "driver_number": c["driver_number"],
                "stint_number": int(c["stint_number"]) if c["stint_number"] else None,
                "lap_duration": float(c["lap_duration"]) if c["lap_duration"] else None,
                # Se vuelve al estado previo al filtro de ritmo: lo demás se respeta.
                "limpia": motivo not in AJENOS_AL_RITMO,
                "motivo_exclusion": motivo if motivo in AJENOS_AL_RITMO else "",
                "esperado": motivo,
            }
            por_carrera.setdefault(c["session_key"], []).append(fila)
        for filas in por_carrera.values():
            _marcar_lentas_para_su_stint(filas, EXCESO_DE_RITMO)
        distintas = [f for v in por_carrera.values() for f in v
                     if f["motivo_exclusion"] != f["esperado"]]
        assert not distintas, f"{nombre}: {len(distintas)} vueltas cambiarían al refiltrar otra vez"


def test_el_indice_de_carreras_cuenta_las_mismas_limpias_que_las_vueltas() -> None:
    """Las dos mitades del mismo dato tienen que decir lo mismo, carrera por carrera.

    El refiltrado de la etapa 8b reescribió los CSV de vueltas y se olvidó del índice: quedaron
    68 de 71 carreras donde el índice decía una cuenta de limpias y las vueltas decían otra —el
    índice afirmaba 73,0 % donde las vueltas daban 68,7 %—. Ninguna prueba lo vio porque ninguna
    comparaba los dos archivos. Esta lo hace.
    """
    for year in (2024, 2025, 2026):
        _, vueltas = leer_csv(f"f1_temporada_{year}_Race_vueltas.csv")
        _, indice = leer_csv(f"f1_temporada_{year}_Race_carreras.csv")
        limpias: dict[str, int] = {}
        totales: dict[str, int] = {}
        for v in vueltas:
            clave = v["session_key"]
            totales[clave] = totales.get(clave, 0) + 1
            if v["limpia"].strip().lower() == "true":
                limpias[clave] = limpias.get(clave, 0) + 1
        for fila in indice:
            clave = fila["session_key"]
            esperadas = limpias.get(clave, 0)
            assert int(fila["vueltas_limpias"]) == esperadas, (
                f"{year} {fila['circuito']}: el índice dice {fila['vueltas_limpias']} limpias y "
                f"las vueltas dicen {esperadas}"
            )
            if totales.get(clave):
                esperado_pct = round(100 * esperadas / totales[clave], 1)
                assert abs(float(fila["porcentaje_limpias"]) - esperado_pct) < 0.05, (
                    f"{year} {fila['circuito']}: porcentaje {fila['porcentaje_limpias']} contra "
                    f"{esperado_pct}"
                )
