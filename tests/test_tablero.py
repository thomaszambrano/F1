"""Los JSON del tablero público contra los CSV de los que salieron.

El tablero es lo que ve un desconocido, y es la única parte del proyecto que se mira sin leer
el código. Si sus cifras se despegan de los CSV, el repo queda afirmando dos cosas distintas y
la que se ve es la que no se revisa.

Hay dos maneras de que se despeguen: que alguien regenere los CSV y se olvide de reexportar, o
que alguien edite un JSON a mano. La primera prueba ataja las dos: vuelve a correr el
exportador y exige que lo que sale sea byte por byte lo que está publicado. Las demás atan las
cifras de portada a las mismas que ya verifica test_cifras_documentadas, para que el sitio no
pueda contar una historia distinta a la de CLAUDE.md.
"""

from __future__ import annotations

import json
import sys

import pytest
from conftest import RAIZ

sys.path.insert(0, str(RAIZ / "scripts"))

from exportar_tablero import DESTINO, degradacion, filtro, paradas, temporadas, validacion  # noqa: E402

PIEZAS = {
    "temporadas.json": temporadas,
    "degradacion.json": degradacion,
    "validacion.json": validacion,
    "paradas.json": paradas,
    "filtro.json": filtro,
}


def _publicado(nombre: str) -> dict:
    ruta = DESTINO / nombre
    if not ruta.exists():
        pytest.skip(f"falta {nombre}: corre scripts/exportar_tablero.py")
    return json.loads(ruta.read_text(encoding="utf-8"))


@pytest.mark.parametrize("nombre", sorted(PIEZAS))
def test_lo_publicado_es_lo_que_calcula_el_exportador(nombre: str) -> None:
    """Reexportar no puede cambiar nada: si cambia, el JSON del sitio está viejo o editado."""
    recalculado = json.loads(json.dumps(PIEZAS[nombre](), ensure_ascii=False, sort_keys=True))
    assert recalculado == _publicado(nombre), (
        f"{nombre} no coincide con lo que sale de los CSV de hoy. "
        "Corre 'uv run python scripts/exportar_tablero.py'."
    )


def test_la_cobertura_del_tablero_es_la_de_los_documentos() -> None:
    """71 carreras, 54.122 limpias, 67,8 %: las mismas que afirma CLAUDE.md."""
    t = _publicado("temporadas.json")
    assert t["carreras"] == 71
    assert t["vueltas"] == 79801
    assert t["limpias"] == 54122
    assert t["porcentaje_limpias"] == 67.8
    assert [y["limpias"] for y in t["por_temporada"]] == [18293, 18520, 17309]


def test_el_costo_de_parada_del_tablero_es_el_documentado() -> None:
    """22,85 s en carrera normal y 21,96 bajo neutralización, sobre 1.497 y 331 paradas."""
    p = _publicado("paradas.json")
    assert (p["paradas"], p["medibles"], p["en_carrera_normal"]) == (2586, 1828, 1497)
    assert p["bajo_neutralizacion"] == 331
    assert p["costo_mediano"] == 22.85
    assert p["costo_mediano_bajo_neutralizacion"] == 21.96
    assert p["diferencia_con_lane_duration"] == -0.13
    assert p["perfil"]["calentamiento"]["mediana_seg"] == -0.11


def test_el_tablero_no_vende_el_trafico_como_efecto_causal() -> None:
    """Al apretar el umbral de 1,5 a 0,5 s el efecto desaparece, y el JSON tiene que mostrarlo.

    Es la cifra que más fácil sería maquillar: publicar solo 1,29 contra 1,20 cuenta una
    historia aerodinámica que los propios datos desmienten.
    """
    apretado = _publicado("paradas.json")["trafico"]["apretado"]
    assert apretado["umbral_segundos"] == 0.5
    assert (apretado["en_trafico"]["ganancia_por_vuelta"]
            == apretado["a_pista_libre"]["ganancia_por_vuelta"])


def test_la_validacion_del_tablero_conserva_el_resultado_incomodo() -> None:
    """El circuito ya no le gana al calendario: 32 de 55 en HARD, p = 0,2806."""
    v = _publicado("validacion.json")
    assert v["filas"] == 165
    assert v["carreras"] == 68
    assert v["vueltas"] == 53473
    duro = next(c for c in v["por_compuesto"] if c["compuesto"] == "HARD")
    assert duro["circuito_vs_calendario"]["gana"] == 32
    assert duro["circuito_vs_calendario"]["de"] == 55
    assert duro["piso_de_ruido"] == 0.0022
    # Ningún modelo domina: el reparto de ganadores es lo que lo dice.
    assert v["ganadores"] == {"circuito": 52, "calendario": 45,
                              "sin_degradacion": 44, "circuito_encogido": 24}


def test_el_filtro_publica_la_confirmacion_fuera_de_la_eleccion() -> None:
    """Publicar solo las tres temporadas juntas escondería que 2026 no eligió el umbral."""
    f = _publicado("filtro.json")
    bloques = {b["nombre"]: b for b in f["conjuntos"]}
    assert set(bloques) == {"eleccion", "confirmacion", "todas"}
    assert bloques["confirmacion"]["years"] == [2026]
    duro = next(r for r in bloques["confirmacion"]["por_compuesto"] if r["compuesto"] == "HARD")
    assert (duro["gana"], duro["de"], duro["p"]) == (15, 16, 0.0005)
    # El filtro nuevo deja MENOS vueltas, no más: eso va publicado.
    assert bloques["todas"]["limpias_nuevo"] < bloques["todas"]["limpias_viejo"]


def test_la_degradacion_neta_del_tablero_es_la_pendiente_de_calendario_de_la_etapa_8() -> None:
    """Mismo estimador, misma cifra: intercepto por stint, no por piloto.

    Con un intercepto por piloto el exportador daba HARD −0,0094 en vez de −0,0099. Parecido
    de más para notarlo a ojo, y mal. Estas tres cifras lo fijan.
    """
    d = _publicado("degradacion.json")["por_compuesto"]
    assert d["HARD"]["total"]["pendiente_neta"] == -0.0099
    assert d["MEDIUM"]["total"]["pendiente_neta"] == -0.0011
    assert d["SOFT"]["total"]["pendiente_neta"] == -0.0041
