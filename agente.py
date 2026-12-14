"""
Agente analista de datos de Fórmula 1, construido con el Claude Agent SDK (Python).

El agente recibe una MISIÓN (no una pregunta), consulta la API de OpenF1 con las
herramientas de datos_f1.py, analiza, y ENTREGA archivos en salidas/: informes en
Markdown y CSV de soporte.

Tres capas, cada una en su lugar:
    datos_f1.py     → CÓMO se consulta (las descripciones de las herramientas)
    agente.py       → CÓMO trabaja un analista (este archivo: método, límites, entregables)
    mision_*.md     → QUÉ se investiga (pregunta, carrera, fases, entregables del caso)

Uso:
    uv run agente.py mision_degradacion.md          # una misión escrita en Markdown
    uv run agente.py degradacion                    # atajo: busca mision_degradacion.md
    uv run agente.py "tu objetivo"                  # misión libre
    uv run agente.py mision_degradacion.md --sin-chat   # sin preguntas de seguimiento al final
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from datetime import date
from pathlib import Path

# Carga variables desde .env si tienes python-dotenv (el SDK no lo hace solo).
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from cache import CACHE
from comun import CARPETA_SALIDAS
from datos_f1 import crear_servidor_f1

CARPETA_PROYECTO = Path(__file__).resolve().parent

# --------------------------------------------------------------------------- #
# Instrucciones del agente: CÓMO trabaja, no qué investiga (eso está en la misión)
# ni cómo se escribe una consulta (eso lo explican las herramientas del MCP).
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT = """Eres un agente analista de datos de Fórmula 1 (API pública OpenF1). \
Trabajas de forma autónoma hasta completar la misión y entregas resultados concretos \
(archivos), no solo respuestas.

Escribe SIEMPRE en español de Colombia: tus mensajes, tus informes y la primera línea \
de tu respuesta. Nunca contestes en inglés, ni al arrancar.

Cómo trabajas (las herramientas explican cómo consultar; tú decides qué y por qué):
- Antes de calcular sobre un endpoint nuevo, inspecciona su forma con un solo piloto y \
pocas vueltas: qué columnas trae de verdad, qué unidades, qué viene vacío.
- Si una consulta falla, lee el error, corrígela y reintenta (máximo 3 intentos).
- El plan gratuito de OpenF1 permite 3 peticiones por segundo y 30 por minuto: no repitas \
una consulta que ya hiciste.
- No inventes cifras ni nombres de columnas: todo número del informe debe salir de una \
consulta. Si algo no se puede calcular con los datos disponibles, dilo explícitamente.
- Distingue la falta de datos de un valor cero, y no presentes una muestra pequeña como \
si fuera concluyente. Si una herramienta te dice que algo no es concluyente, respétalo: \
no des recomendación de estrategia sobre eso.
- Lo que se puede medir con datos públicos es PÉRDIDA DE RITMO por edad del neumático, \
no desgaste físico. No los confundas en el informe.
- Una coincidencia en el tiempo no prueba una causa. Señala los valores atípicos como \
"a revisar" (tráfico, viento, error de registro), nunca como hallazgo.

Entregables:
- Escribe los informes en la carpeta salidas/, en Markdown y en español, con: resumen \
ejecutivo (3 a 5 líneas), cifras clave, hallazgos, y una sección "Fuente y metodología" \
que identifique los endpoints y filtros usados, la fecha de consulta y las limitaciones.
- Usa las herramientas de exportación a CSV para entregar los datos de soporte.
- Al terminar, responde con un resumen breve de lo que encontraste y la lista de archivos creados.

Fecha de hoy: {hoy}."""


# --------------------------------------------------------------------------- #
# Salida por consola: ver al agente trabajar es la mitad de la gracia
# --------------------------------------------------------------------------- #


def _resumen_argumentos(nombre: str, entrada: dict) -> str:
    if nombre in ("Write", "Read", "Edit"):
        return entrada.get("file_path", "")
    texto = json.dumps(entrada, ensure_ascii=False)
    return texto if len(texto) <= 220 else texto[:220] + "…"


def mostrar(mensaje) -> None:
    if isinstance(mensaje, AssistantMessage):
        for bloque in mensaje.content:
            if isinstance(bloque, TextBlock) and bloque.text.strip():
                print(f"\n[Claude] {bloque.text.strip()}", flush=True)
            elif isinstance(bloque, ToolUseBlock):
                nombre = bloque.name.removeprefix("mcp__f1__")
                print(f"\n  -> {nombre}  {_resumen_argumentos(nombre, bloque.input)}", flush=True)

    elif isinstance(mensaje, UserMessage) and isinstance(mensaje.content, list):
        for bloque in mensaje.content:
            if isinstance(bloque, ToolResultBlock) and bloque.is_error:
                print("     (la herramienta devolvió un error; el agente lo va a corregir)", flush=True)

    elif isinstance(mensaje, ResultMessage):
        costo = f"US${mensaje.total_cost_usd:.3f}" if mensaje.total_cost_usd is not None else "N/D"
        print(
            f"\n=== Fin: {mensaje.subtype} | {mensaje.num_turns} turnos | "
            f"{mensaje.duration_ms / 1000:.0f} s | costo aprox. {costo} ===",
            flush=True,
        )
        if mensaje.subtype == "error_max_turns":
            print("El agente llegó al máximo de turnos. Sube MAX_TURNOS o simplifica la misión.")
        elif mensaje.subtype == "error_max_budget_usd":
            print("El agente llegó al presupuesto máximo. Ajusta PRESUPUESTO_USD en tu .env.")


def listar_archivos_nuevos(desde: float) -> None:
    if not CARPETA_SALIDAS.exists():
        return
    nuevos = sorted(p for p in CARPETA_SALIDAS.iterdir() if p.is_file() and p.stat().st_mtime >= desde)
    if nuevos:
        print("\nArchivos entregados:")
        for ruta in nuevos:
            print(f"  - {ruta.relative_to(CARPETA_PROYECTO)}  ({ruta.stat().st_size / 1024:.1f} KB)")


# --------------------------------------------------------------------------- #
# Programa principal
# --------------------------------------------------------------------------- #


def leer_mision_md(ruta: Path) -> tuple[str, str]:
    """Una misión escrita en un archivo Markdown (ver mision_degradacion.md)."""
    if not ruta.is_file():
        print(f"No encuentro el archivo {ruta}. Copia mision_degradacion.md y llénala con tu caso.")
        sys.exit(1)
    texto = ruta.read_text(encoding="utf-8").strip()
    titulo = next(
        (linea.lstrip("# ").strip() for linea in texto.splitlines() if linea.startswith("# ")), ruta.stem
    )
    return titulo, texto


def elegir_mision(argumentos: list[str]) -> tuple[str, str]:
    if not argumentos:
        print(__doc__)
        print("Misiones en esta carpeta:", ", ".join(sorted(p.name for p in CARPETA_PROYECTO.glob("mision_*.md"))))
        sys.exit(0)
    if len(argumentos) == 1:
        # Un archivo .md, o un atajo: "degradacion" busca mision_degradacion.md
        nombre = argumentos[0]
        if nombre.lower().endswith(".md"):
            return leer_mision_md(Path(nombre))
        atajo = CARPETA_PROYECTO / f"mision_{nombre}.md"
        if atajo.is_file():
            return leer_mision_md(atajo)
    objetivo_libre = " ".join(argumentos)
    return (
        "Misión libre",
        f"{objetivo_libre}\n\nUbica la sesión con buscar_sesiones, analiza los datos de OpenF1 y "
        "entrega un informe en salidas/ con los datos de soporte en CSV.",
    )


def hay_credenciales() -> bool:
    """Una API key en el entorno, o la sesión local de Claude Code ya autenticada."""
    proveedores = (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    )
    if any(os.environ.get(v) for v in proveedores):
        return True
    # Sin API key el SDK hereda la sesión del CLI 'claude' (credenciales en el llavero).
    return shutil.which("claude") is not None


async def main() -> None:
    try:
        await _correr()
    finally:
        await CACHE.cerrar()  # la caché queda en Redis; la conexión de este proceso, no


async def _correr() -> None:
    argumentos = [a for a in sys.argv[1:] if not a.startswith("--")]
    sin_chat = "--sin-chat" in sys.argv
    titulo, objetivo = elegir_mision(argumentos)

    if not hay_credenciales():
        print(
            "No encuentro credenciales. Dos opciones:\n"
            "  1. Inicia sesión con el CLI: claude  (y luego /login)\n"
            "  2. Crea una API key en https://platform.claude.com y ponla en .env como ANTHROPIC_API_KEY"
        )
        sys.exit(1)

    CARPETA_SALIDAS.mkdir(exist_ok=True)

    opciones = ClaudeAgentOptions(
        system_prompt=SYSTEM_PROMPT.format(hoy=date.today().isoformat()),
        # Nuestras herramientas de datos, corriendo dentro de este mismo proceso
        mcp_servers={"f1": crear_servidor_f1()},
        # Usar SOLO nuestro servidor MCP, aunque el computador tenga otros configurados
        strict_mcp_config=True,
        # Herramientas integradas disponibles: solo leer, escribir y editar archivos (sin Bash).
        # Consecuencia de diseño: todo cálculo pesado vive dentro de las herramientas MCP.
        tools=["Read", "Write", "Edit"],
        # Herramientas que corren sin pedir permiso
        allowed_tools=["mcp__f1__*", "Read", "Write", "Edit"],
        # Si tienes Claude in Chrome activo en Claude Code, se lo ocultamos al agente
        disallowed_tools=["mcp__claude-in-chrome"],
        permission_mode="acceptEdits",
        cwd=str(CARPETA_PROYECTO),
        # No cargar configuraciones personales de ~/.claude: el agente se comporta igual
        # en el computador de todos
        setting_sources=[],
        # Con pocas herramientas es más rápido cargarlas todas desde el inicio
        env={"ENABLE_TOOL_SEARCH": "false"},
        # Límites de seguridad para que un error no se convierta en una factura
        max_turns=int(os.environ.get("MAX_TURNOS", "40")),
        max_budget_usd=float(os.environ.get("PRESUPUESTO_USD", "2")),
        model=os.environ.get("MODELO_CLAUDE") or None,
    )

    print(f"\n=== {titulo} ===")
    print("El agente va a trabajar solo. Verás cada herramienta que usa.\n")
    inicio = time.time()

    async with ClaudeSDKClient(options=opciones) as cliente:
        await cliente.query(objetivo)
        async for mensaje in cliente.receive_response():
            mostrar(mensaje)
        listar_archivos_nuevos(inicio)

        # Seguimiento: el mismo cliente conserva el contexto de la sesión
        if sin_chat or not sys.stdin.isatty():
            return
        while True:
            pregunta = await asyncio.to_thread(input, "\nPídele algo más al agente (Enter para salir): ")
            if not pregunta.strip():
                break
            inicio = time.time()
            await cliente.query(pregunta)
            async for mensaje in cliente.receive_response():
                mostrar(mensaje)
            listar_archivos_nuevos(inicio)


if __name__ == "__main__":
    # Consolas de Windows: asegurar que tildes y eñes se impriman bien
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nInterrumpido.")
