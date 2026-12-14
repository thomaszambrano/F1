#!/usr/bin/env python3
"""
Mide si un servidor de Ollama puede sostener a un agente, no solo responder un chat.

La pregunta no es "cuántos tokens por segundo genera", sino "cuánto tarda en LEER el
contexto acumulado de la conversación". En un agente de 10 turnos, cada turno vuelve a
pasar por todo lo anterior: los resultados de tabla_vueltas llegan a 40.000 caracteres
(unos 10.000 tokens) y se suman turno a turno. Procesar esa entrada (prefill) puede
costar mucho más que generar la respuesta.

Tres mediciones:
  1. Prompt corto          -> velocidad de generación, el número que todos miden.
  2. Prompt largo en frío  -> velocidad de prefill, el número que de verdad decide.
  3. El mismo prompt largo -> si la caché de prefijo sobrevive entre peticiones.

La tercera es la decisiva: si la caché funciona, cada turno solo paga los tokens nuevos;
si no, cada turno reprocesa la conversación entera y el costo crece al cuadrado.

Uso, desde el mismo servidor:
    python3 medir_ollama.py
    python3 medir_ollama.py ibm/granite4:micro-h
    python3 medir_ollama.py ibm/granite4:tiny-h http://127.0.0.1:11434
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

MODELO = sys.argv[1] if len(sys.argv) > 1 else "ibm/granite4:tiny-h"
BASE = (sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:11434").rstrip("/")

# Parámetros de la carrera simulada, tomados de las corridas reales de Imola y Hungaroring.
TURNOS = 10
TOKENS_POR_RESULTADO = 10_000   # un tabla_vueltas recortado a MAX_CARACTERES
TOKENS_GENERADOS = 300          # lo que el agente escribe por turno


def vueltas_falsas(caracteres: int) -> str:
    """
    Relleno con la forma de clean_laps.

    No se usa texto en prosa ni un token repetido: el CSV numérico se tokeniza distinto
    (más tokens por carácter), así que un relleno con la forma real da una medición
    representativa del trabajo que el agente de verdad le va a dar al modelo.
    """
    cabecera = (
        "session_key,driver_number,piloto,lap_number,lap_duration,compound,"
        "edad_neumatico,vueltas_restantes,track_temp_c,limpia,motivo_exclusion\n"
    )
    partes, total, n = [cabecera], len(cabecera), 0
    compuestos = ("SOFT", "MEDIUM", "HARD")
    pilotos = ("VER", "NOR", "LEC", "HAM", "RUS", "PIA", "SAI", "ALO", "HUL", "BOT")
    while total < caracteres:
        n += 1
        linea = (
            f"9566,{n % 20 + 1},{pilotos[n % 10]},{n % 70 + 1},"
            f"{80 + ((n * 7) % 900) / 100:.3f},{compuestos[n % 3]},"
            f"{n % 40 + 1},{70 - (n % 70)},{30 + n % 18}.5,true,\n"
        )
        partes.append(linea)
        total += len(linea)
    return "".join(partes)


def pedir(prompt: str, num_predict: int) -> dict:
    cuerpo = json.dumps(
        {
            "model": MODELO,
            "prompt": prompt,
            "stream": False,
            "keep_alive": "30m",  # mantener cargado: si se descarga, se pierde la caché
            "options": {"num_predict": num_predict, "temperature": 0},
        }
    ).encode()
    peticion = urllib.request.Request(
        f"{BASE}/api/generate", data=cuerpo, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(peticion, timeout=7200) as respuesta:
        return json.loads(respuesta.read())


def medir(etiqueta: str, prompt: str, num_predict: int = 48) -> tuple[int, float, float]:
    """Devuelve (tokens de entrada, segundos de prefill, tokens/s de generación)."""
    print(f"\n{'=' * 64}\n{etiqueta}\n{'=' * 64}")
    print(f"  caracteres enviados          : {len(prompt):>12,}")
    sys.stdout.flush()

    inicio = time.time()
    try:
        d = pedir(prompt, num_predict)
    except urllib.error.HTTPError as e:
        detalle = e.read().decode(errors="replace")[:400]
        print(f"  ERROR HTTP {e.code}: {detalle}")
        if "not found" in detalle.lower():
            print(f"\n  Falta descargar el modelo:  ollama pull {MODELO}")
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"  ERROR de conexión a {BASE}: {e.reason}")
        print("  ¿Está corriendo el contenedor?  docker ps")
        sys.exit(1)
    pared = time.time() - inicio

    entrada = d.get("prompt_eval_count", 0)
    prefill = (d.get("prompt_eval_duration") or 0) / 1e9
    salida = d.get("eval_count", 0)
    generacion = (d.get("eval_duration") or 0) / 1e9
    carga = (d.get("load_duration") or 0) / 1e9

    tasa_prefill = entrada / prefill if prefill > 0 else 0.0
    tasa_generacion = salida / generacion if generacion > 0 else 0.0

    print(f"  tokens de entrada            : {entrada:>12,}")
    if prefill > 0:
        print(f"  PREFILL (leer la entrada)    : {prefill:>9.1f} s   ({tasa_prefill:>7.1f} tok/s)")
    else:
        print("  PREFILL                      :         0.0 s   (caché de prefijo: acierto total)")
    print(f"  generación                   : {generacion:>9.1f} s   ({tasa_generacion:>7.1f} tok/s, {salida} tokens)")
    print(f"  carga del modelo             : {carga:>9.1f} s")
    print(f"  total de pared               : {pared:>9.1f} s")
    sys.stdout.flush()
    return entrada, prefill, tasa_generacion


def main() -> None:
    print(f"\nModelo : {MODELO}")
    print(f"Destino: {BASE}")

    # --- 1. Prompt corto: la velocidad de generación -------------------------------
    _, _, gen_corto = medir(
        "1. Prompt corto (velocidad de generación)",
        "Responde en una sola frase: ¿qué mide la edad del neumático?",
        num_predict=64,
    )

    # --- 2. Prompt largo en frío: la velocidad de prefill ---------------------------
    # ~40.000 caracteres es un resultado de tabla_vueltas recortado a MAX_CARACTERES.
    # Se piden ~80.000 para simular dos turnos ya acumulados.
    relleno = vueltas_falsas(80_000)
    pregunta_a = "\n\nCon estas vueltas: ¿qué compuesto aparece más veces? Responde solo el nombre."
    entrada_larga, prefill_largo, _ = medir(
        "2. Prompt largo en frío (velocidad de prefill)",
        relleno + pregunta_a,
        num_predict=16,
    )

    # --- 3. El mismo prefijo: ¿sobrevive la caché? ---------------------------------
    pregunta_b = "\n\nCon estas vueltas: ¿cuántas columnas tiene la tabla? Responde solo el número."
    _, prefill_cache, _ = medir(
        "3. Mismo prefijo, otra pregunta (¿sobrevive la caché?)",
        relleno + pregunta_b,
        num_predict=16,
    )

    # --- Veredicto -----------------------------------------------------------------
    tasa_prefill = entrada_larga / prefill_largo if prefill_largo > 0 else 0.0
    hay_cache = prefill_cache < prefill_largo * 0.5

    print(f"\n{'=' * 64}\nVEREDICTO\n{'=' * 64}")
    print(f"  prefill        : {tasa_prefill:,.0f} tok/s")
    print(f"  generación     : {gen_corto:,.1f} tok/s")
    print(f"  caché de prefijo: {'SÍ funciona' if hay_cache else 'NO funciona'}"
          f"  ({prefill_cache:.1f} s contra {prefill_largo:.1f} s en frío)")

    if tasa_prefill > 0:
        # Con caché: cada turno solo procesa lo nuevo -> TURNOS * TOKENS_POR_RESULTADO.
        # Sin caché: cada turno reprocesa todo lo anterior -> suma 1..N, crecimiento cuadrático.
        tokens_con_cache = TURNOS * TOKENS_POR_RESULTADO
        tokens_sin_cache = TOKENS_POR_RESULTADO * TURNOS * (TURNOS + 1) // 2
        seg_generacion = (TURNOS * TOKENS_GENERADOS / gen_corto) if gen_corto > 0 else 0

        print(f"\n  Misión estimada de {TURNOS} turnos, {TOKENS_POR_RESULTADO:,} tokens nuevos por turno:")
        for nombre, tokens in (("con caché", tokens_con_cache), ("sin caché", tokens_sin_cache)):
            minutos = (tokens / tasa_prefill + seg_generacion) / 60
            print(f"    {nombre:<10} : {tokens:>9,} tokens de prefill  ->  {minutos:>6.1f} min")

    print("\n  Umbral fijado antes de medir: prefill de 20k tokens en menos de 60 s")
    if tasa_prefill > 0:
        seg_20k = 20_000 / tasa_prefill
        print(f"  Medido: 20k tokens en {seg_20k:.0f} s  ->  "
              f"{'PASA' if seg_20k < 60 and gen_corto > 10 else 'NO PASA'}")
    print("\n  PASA     -> el nivel mecánico vive gratis en Oracle. Sigue la etapa 3.")
    print("  NO PASA  -> Oracle solo para tareas de un turno; la misión completa a Modal con GPU.")
    print("  Pega esta salida en la etapa 0 de docs/plan-de-ejecucion.md.\n")


if __name__ == "__main__":
    main()
