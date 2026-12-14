"""Arreglos comunes de las pruebas.

Dos garantías que valen más que cualquier aserción de este paquete:

1. **Ninguna prueba toca la red.** OpenF1 es un servicio comunitario gratuito con un tope real
   de 24 peticiones por minuto. Una suite que lo consulte en cada corrida de CI se gana un 429
   y, peor, le gasta la cuota a quien esté bajando una temporada. El arreglo `sin_red` cambia
   el cliente de httpx por uno que revienta: si una prueba intenta salir, falla en vez de pedir.
2. **Ninguna prueba escribe en `salidas/`.** Los CSV de esa carpeta son el resultado versionado
   del proyecto; una prueba que los sobrescriba borra el trabajo que se está verificando.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
SALIDAS = RAIZ / "salidas"
sys.path.insert(0, str(RAIZ))


@pytest.fixture(autouse=True)
def sin_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cualquier intento de llamar a OpenF1 desde una prueba es un error de la prueba."""
    import httpx

    async def prohibido(*_args, **_kwargs):
        raise AssertionError(
            "Una prueba intentó salir a la red. Las pruebas corren sobre datos sintéticos o "
            "sobre los CSV ya versionados en salidas/, nunca contra OpenF1."
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", prohibido)
    monkeypatch.setattr(httpx.AsyncClient, "request", prohibido)


def leer_csv(nombre: str) -> tuple[list[str], list[dict[str, str]]]:
    """Encabezado y filas de un CSV de `salidas/`. utf-8-sig porque los escribe así para Excel."""
    ruta = SALIDAS / nombre
    if not ruta.exists():
        pytest.skip(f"falta {ruta.relative_to(RAIZ)}: se regenera con las herramientas, no con las pruebas")
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo)
        return list(lector.fieldnames or []), list(lector)


def numero(fila: dict[str, str], clave: str) -> float | None:
    """El valor como float, o None si la celda viene vacía (que es información, no un error)."""
    try:
        return float(fila[clave])
    except (KeyError, TypeError, ValueError):
        return None


def booleano(valor: str | None) -> bool:
    return str(valor).strip().lower() == "true"
