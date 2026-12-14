"""
Utilidades compartidas por el servidor MCP y el agente.

Aquí vive lo que no es específico de F1: la forma de una respuesta MCP, el error
que el agente puede leer y corregir, los nombres de archivo seguros y el "modo
prueba" que permite llamar cualquier herramienta sin agente (y sin gastar tokens).
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

CARPETA_SALIDAS = Path(__file__).resolve().parent / "salidas"
MAX_CARACTERES = 40_000  # tope de texto por respuesta, para no llenar el contexto del modelo


def ok(datos: Any) -> dict[str, Any]:
    """Respuesta MCP exitosa: una lista de bloques de contenido (aquí, un texto)."""
    texto = datos if isinstance(datos, str) else json.dumps(datos, ensure_ascii=False, indent=1, default=str)
    if len(texto) > MAX_CARACTERES:
        texto = texto[:MAX_CARACTERES] + "\n[... recortado. Pide menos datos: usa filtros o un limit menor.]"
    return {"content": [{"type": "text", "text": texto}]}


def error(mensaje: str) -> dict[str, Any]:
    """Respuesta MCP de error: is_error le dice al agente que corrija y reintente."""
    return {"content": [{"type": "text", "text": mensaje}], "is_error": True}


class ErrorDatos(Exception):
    """Un problema que el agente puede leer y usar para corregir su siguiente intento."""


def nombre_archivo_seguro(nombre: Any) -> str:
    """'Imola 2024!' -> 'Imola_2024' (sin tildes, espacios ni rutas)."""
    sin_tildes = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", sin_tildes).strip("_")[:80] or "datos"


def leer_argumentos(pares: list[str]) -> dict[str, Any]:
    """['session_key=9515', 'limit=5']  ->  {'session_key': 9515, 'limit': 5}

    También entiende listas y objetos en JSON ('session_keys=[9515,9566]') y booleanos, que es
    lo que hace falta para probar desde la terminal una herramienta cuyo esquema pide un array:
    sin esto, el servidor la rechaza por tipo y la herramienta solo se puede ejercitar a través
    del agente, que es caro y lento para verificar.
    """
    argumentos: dict[str, Any] = {}
    for par in pares:
        if "=" not in par:
            raise ValueError(f"'{par}' no tiene la forma clave=valor")
        clave, valor = par.split("=", 1)
        limpio = valor.strip()
        if limpio[:1] in "[{" or limpio in ("true", "false", "null"):
            try:
                argumentos[clave.strip()] = json.loads(limpio)
                continue
            except json.JSONDecodeError as e:
                raise ValueError(f"'{clave.strip()}' parece JSON pero no se puede leer: {e}") from e
        if limpio.lstrip("-").isdigit():
            argumentos[clave.strip()] = int(limpio)
        else:
            try:
                argumentos[clave.strip()] = float(limpio)
            except ValueError:
                argumentos[clave.strip()] = valor
    return argumentos


async def probar(comando: list[str], servidor: dict) -> int:
    """Modo prueba: habla con el servidor MCP en este mismo proceso, sin agente."""
    from mcp import Client

    async with Client(servidor["instance"]) as cliente:
        herramientas = {h.name: h for h in (await cliente.list_tools()).tools}

        if not comando:
            print(f"tools/list → el servidor '{servidor['name']}' expone {len(herramientas)} herramientas:\n")
            for h in herramientas.values():
                esquema = h.input_schema or {}
                requeridos = set(esquema.get("required", []))
                parametros = ", ".join(
                    nombre if nombre in requeridos else f"{nombre}?" for nombre in esquema.get("properties", {})
                )
                print(f"  {h.name}({parametros})")
            print("\n  (? = opcional)   Detalle de una:  uv run datos_f1.py ver <herramienta>")
            return 0

        if comando[0] == "ver":
            h = herramientas.get(comando[1] if len(comando) > 1 else "")
            if not h:
                print(f"Indica una herramienta: {', '.join(herramientas)}")
                return 1
            print(json.dumps(h.model_dump(by_alias=True, exclude_none=True), indent=2, ensure_ascii=False))
            return 0

        nombre, pares = comando[0], comando[1:]
        if nombre not in herramientas:
            print(f"No existe '{nombre}'. Disponibles: {', '.join(herramientas)}")
            return 1
        try:
            argumentos = leer_argumentos(pares)
        except ValueError as e:
            print(e)
            return 1

        print(f"tools/call → {nombre} {json.dumps(argumentos, ensure_ascii=False)}\n")
        resultado = await cliente.call_tool(nombre, argumentos)
        print("← ERROR (isError: true)\n" if resultado.is_error else "← OK\n")
        print("\n".join(getattr(bloque, "text", str(bloque)) for bloque in resultado.content))
        return 1 if resultado.is_error else 0


def correr_modo_prueba(servidor: dict) -> None:
    """Punto de entrada de `uv run datos_f1.py [herramienta clave=valor ...]`."""
    try:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parent / ".env")
    except ImportError:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # tildes en consolas de Windows
    except (AttributeError, ValueError):
        pass
    sys.exit(asyncio.run(probar(sys.argv[1:], servidor)))
