# Agente de datos de F1 — muro de boxes

Agente autónomo construido con el **Claude Agent SDK para Python** que usa la API pública de
[OpenF1](https://openf1.org) para producir dos cosas que un modelo de estrategia necesita
antes de existir:

1. Una **tabla de vueltas limpias**, con el compuesto y la edad del neumático de cada vuelta y
   el motivo por el que una vuelta queda excluida.
2. Una **línea base de degradación por compuesto**, en segundos perdidos por vuelta de
   envejecimiento, **descontado el efecto del combustible**.

Es la pieza de datos de un proyecto más grande de pit wall (simulador de estrategia +
dashboard); la especificación completa está en
[`docs/proyecto-pitwall-f1.md`](docs/proyecto-pitwall-f1.md).

## Resultado medido (2 carreras de 2024)

| | Imola (`9515`) | Hungaroring (`9566`) |
|---|---|---|
| Vueltas limpias | 1.142 / 1.239 (92,2 %) | 1.204 / 1.356 (88,8 %) |
| **HARD** | **0,078 s/vuelta** | **0,078 s/vuelta** |
| MEDIUM | 0,057 s/vuelta | 0,076 s/vuelta |
| SOFT | no concluyente | no concluyente |
| Pendiente cruda engañosa | HARD 0,009 | MEDIUM −0,002 |

El hallazgo que justifica el trabajo: **sin separar el combustible, los tiempos en bruto dicen
que el neumático duro no se degrada.** El carro se aligera 0,044-0,064 s por vuelta y eso
cancela casi exactamente el desgaste. La cifra válida sale de una regresión con la carga de
combustible como variable propia.

Informes completos en [`salidas/`](salidas/), trazas de las dos corridas en
[`docs/corridas/`](docs/corridas/) y el grafo del razonamiento del agente en
`docs/razonamiento-del-agente.html`.

## Arranque rápido

```bash
uv sync
uv run agente.py mision_degradacion.md      # corrida completa del agente
```

No hace falta API key si ya iniciaste sesión con el CLI `claude`: el SDK hereda esa sesión.
Para facturar contra una API key, copia `.env.example` a `.env` y pon `ANTHROPIC_API_KEY`.

Para probar las herramientas sin gastar tokens de modelo:

```bash
uv run datos_f1.py                                        # lista las 5 herramientas
uv run datos_f1.py ver tabla_vueltas                      # esquema de una herramienta
uv run datos_f1.py buscar_sesiones year=2024 circuito=Monza tipo=Race
uv run datos_f1.py tabla_vueltas session_key=9515
```

Para analizar otra carrera **solo se cambia la línea `CARRERA:`** de `mision_degradacion.md`.

## Cómo está armado

| Archivo | Qué contiene |
|---|---|
| `datos_f1.py` | Servidor MCP en proceso: 5 herramientas. **Cómo** se consultan los datos y se calcula. |
| `agente.py` | System prompt y bucle del agente. **Cómo** trabaja un analista. |
| `mision_degradacion.md` | **Qué** se investiga en este caso. |
| `comun.py` | Utilidades: respuesta MCP, errores, nombres de archivo, modo prueba. |

Las 5 herramientas: `buscar_sesiones`, `consultar_openf1`, `exportar_openf1_csv`,
`tabla_vueltas`, `degradacion_por_compuesto`.

El agente corre **sin Bash y sin ejecutar código**: solo `Read`, `Write`, `Edit` y las
herramientas MCP. Por eso todo el cálculo (unir 5 endpoints, 7 reglas de exclusión, mínimos
cuadrados resueltos a mano sin numpy) vive dentro de las herramientas, y cada número del
informe es trazable a una llamada concreta.

El contexto completo —decisiones, trampas verificadas de la API, metodología y hoja de ruta—
está en [`CLAUDE.md`](CLAUDE.md), que Claude Code lee automáticamente al abrir la carpeta.

## Qué falta

Por orden: temporada completa con caché en disco, degradación multicarrera con efectos fijos
(lo único que rompe de verdad la colinealidad combustible/neumático), costo neto de parada,
contexto de tráfico y validación dejando carreras afuera. Detalle en `CLAUDE.md`.

## Licencia y datos

Datos de [OpenF1](https://openf1.org) (plan gratuito: 2023+, 30 peticiones/minuto). Proyecto
personal sin relación con la Fórmula 1 ni con la FIA.
