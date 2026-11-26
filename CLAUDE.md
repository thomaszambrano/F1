# Contexto del repo — agente de datos de F1

Este archivo lo lee Claude Code automáticamente al abrir la carpeta. Es el traspaso de una
sesión anterior (25 y 26 de noviembre de 2026): aquí está qué hay, qué está verificado, qué
decisiones ya se tomaron y qué sigue. **Leer esto completo antes de tocar código evita
rehacer trabajo ya hecho.**

## Qué es esto

Un agente autónomo, construido con el **Claude Agent SDK para Python**, que convierte la API
pública de **OpenF1** en dos entregables: una **tabla de vueltas limpias** (aptas para medir
degradación) y una **línea base de degradación por compuesto**. Es la pieza de datos del
proyecto grande de pit wall de F1, cuya especificación completa está en
[`docs/proyecto-pitwall-f1.md`](docs/proyecto-pitwall-f1.md).

Cubre la **fase 1** (data engineering) y le entrega la vara de medir a la **fase 2** (ML).
Las fases 3 (simulador Monte Carlo + API), 4 (dashboard React) y 5 (extras) todavía no
tienen nada escrito.

## Arquitectura: tres capas, cada cosa en su lugar

| Archivo | Responsabilidad | Regla |
|---|---|---|
| `datos_f1.py` | **CÓMO** se consulta y se calcula. Servidor MCP en proceso con 5 herramientas. | Las descripciones de las herramientas **son prompt**: el agente decide con lo que diga ahí. Si una regla es sobre los datos, va acá. |
| `agente.py` | **CÓMO** trabaja un analista: system prompt, método, límites, formato de entregables. | Nada específico de una carrera. |
| `mision_*.md` | **QUÉ** se investiga: pregunta, carrera, pasos, entregables del caso. | Para analizar otra carrera **solo se cambia la línea `CARRERA:`**. |
| `comun.py` | Utilidades: respuesta MCP (`ok`/`error`), `ErrorDatos`, nombres de archivo, modo prueba. | |

### El límite de diseño más importante

El agente corre con `tools=["Read", "Write", "Edit"]`: **no tiene Bash y no ejecuta código**.
Consecuencia: **todo cálculo pesado vive dentro de las herramientas MCP** (la unión de
endpoints, la cascada de exclusiones, las regresiones por mínimos cuadrados —resueltas a mano
con eliminación gaussiana, porque no hay numpy ni pandas). Al agente le vuelve un resumen
compacto, advertencias y la ruta de un CSV.

Esto es deliberado, no una limitación pendiente de arreglar: el agente no puede inventarse un
número ni un método, y cada cifra del informe es trazable a una llamada de herramienta. Si en
el futuro se le da Bash para explorar modelos de ML, se gana flexibilidad y se pierde eso.

## Las 5 herramientas

```
buscar_sesiones(year?, pais?, circuito?, tipo?)        → session_key (SIEMPRE primero)
consultar_openf1(endpoint, filtros, limit?)            → filas crudas, máx. 200
exportar_openf1_csv(endpoint, filtros, nombre_archivo) → CSV sin pasar por el contexto
tabla_vueltas(session_key, nombre_archivo?, umbral_ritmo?)
degradacion_por_compuesto(session_key, umbral_ritmo?, min_vueltas?, nombre_archivo?)
```

- `tabla_vueltas` hace 5 peticiones (sessions, laps, stints, pit, race_control, drivers), une
  todo, deriva `edad_neumatico` y `vueltas_restantes`, aplica 7 reglas de exclusión y escribe
  un CSV de 18 columnas donde **las vueltas excluidas también van, con su `motivo_exclusion`**.
- `degradacion_por_compuesto` devuelve, por compuesto: pendiente por piloto + mediana entre
  pilotos (robusta a que un piloto sea más rápido), **pendiente agrupada con
  `vueltas_restantes` como proxy del combustible**, curva de tiempo por edad, y un campo
  `concluyente`.

Para probar cualquiera sin gastar tokens de modelo:

```bash
uv run datos_f1.py                                      # lista las herramientas
uv run datos_f1.py ver tabla_vueltas                    # esquema completo
uv run datos_f1.py buscar_sesiones year=2024 circuito=Monza tipo=Race
```

## Hechos verificados de OpenF1 (comprobados con curl, no supuestos)

- **`laps` NO trae el compuesto.** Sale de cruzar con `stints` por rango de vueltas
  (`lap_start <= n <= lap_end`), que además da `tyre_age_at_start`.
- **`pit.stop_duration` viene nulo** en las carreras probadas; el campo usable es
  `lane_duration` (tiempo en el pit lane). **No es el tiempo neto perdido** frente a quien no
  paró, y ese dato no está en la API.
- **`lap_duration` puede venir vacío** (2 casos por carrera en las dos probadas).
- Las columnas `segments_sector_*` son arrays de códigos de color; se descartan.
- Filtros: query string con operadores, ej. `session_key=9515&lap_number>=10&lap_number<=23`.
- Plan gratuito: **histórico desde 2023, 3 peticiones/segundo y 30/minuto**. Hay caché en
  memoria por URL (`_CACHE`), pero **muere con el proceso**: cada corrida vuelve a pedir todo.
- Una carrera completa son ~1.250-1.350 filas de `laps` (~115-122 KB de CSV).

## Metodología y reglas de no-conclusión

- Lo que se mide es **pérdida de ritmo por edad del neumático**, NO desgaste físico (ese no
  es público). No confundirlos en ningún informe.
- `umbral_ritmo` (por defecto **1,07**) excluye vueltas más lentas que ese múltiplo del mejor
  ritmo del propio piloto. Es un **parámetro, no una constante**: la decisión queda en la
  traza y se puede auditar.
- Orden de prioridad de las 7 exclusiones: `sin_tiempo` → `vuelta_1_arrancada_parada` →
  `salida_de_pits` → `entrada_a_pits` → `neutralizada_sc_o_bandera` →
  `sin_compuesto_en_stints` → `ritmo_atipico`.
- **Puerta de conclusión:** `concluyente: false` con menos de 20 vueltas limpias o menos de 3
  pilotos con pendiente estimable (mínimo 5 vueltas cada uno). El agente la respeta: no da
  recomendación de estrategia sobre un compuesto no concluyente.
- **La colinealidad es el problema central y no se resuelve con una carrera.** Dentro de un
  stint, la edad del neumático y las vueltas restantes avanzan juntas: el combustible vale
  0,044-0,064 s por vuelta y la degradación 0,057-0,078, del mismo tamaño y en sentido
  contrario. Una regresión de una sola variable reporta casi cero. **Hay que meter la carga de
  combustible como variable propia, y aun así con una sola carrera es frágil.**
- **Validación (regla del proyecto):** predecir **carreras completas no vistas**. Nunca partir
  vueltas de la misma carrera entre entrenamiento y prueba: la vuelta 14 y la 15 del mismo
  stint caerían en ambos lados y la métrica sale bonita y falsa.

## Resultados verificados hasta hoy (2 carreras)

| | Imola 2024 (`9515`) | Hungaroring 2024 (`9566`) |
|---|---|---|
| Vueltas limpias (umbral 1,07) | 1.142 / 1.239 — 92,2 % | 1.204 / 1.356 — 88,8 % |
| Paradas · mediana de pit lane | 26 · 30,1 s | 40 · 21,8 s |
| MEDIUM ajustada | 0,057 s/vuelta | 0,076 s/vuelta |
| **HARD ajustada** | **0,078 s/vuelta** | **0,078 s/vuelta** |
| Pendiente cruda engañosa | HARD 0,009 (parecía plano) | MEDIUM −0,002 (parecía plano) |
| SOFT | no concluyente (11 vueltas, 2 pilotos) | no concluyente (34 vueltas, 3 pilotos, −0,139) |
| Vueltas para que el desgaste pague la parada | ≈33 medio / ≈28 duro | ≈24 |

**El duro dio 0,078 s/vuelta en dos circuitos y temperaturas distintas: es la línea base a
superar en la fase 2.** Un modelo que no le gane a `ritmo_base_del_piloto + pendiente ×
edad_neumatico` no está aportando. Pero son **dos carreras**: falta el SOFT con stints de
verdad, carreras de lluvia (de INTERMEDIATE y WET no hay nada) y circuitos de degradación
alta.

Entregables en `salidas/` (informes de 19-22 KB con 11 secciones cada uno) y las trazas
completas de las dos corridas en `docs/corridas/`. El grafo del razonamiento del agente
—qué decidió y en qué orden— está en `docs/razonamiento-del-agente.html`.

## Cómo correr

```bash
uv sync                                          # instalar dependencias
uv run agente.py mision_degradacion.md           # corrida completa (con chat de seguimiento)
uv run agente.py mision_degradacion.md --sin-chat
uv run agente.py degradacion                     # atajo
```

**Autenticación:** no hace falta API key si ya iniciaste sesión con el CLI `claude` — el SDK
hereda esa sesión del llavero del sistema, y el gasto va contra la suscripción (se ve en
`/usage` dentro de Claude Code, **no** en el Console de la API). Para que facture contra una
API key y aparezca en console.anthropic.com → Usage, poner `ANTHROPIC_API_KEY` en `.env`
(ver `.env.example`).

**Costos de referencia:** Imola 9 turnos / 192 s / US$0,674 · Hungaroring 11 turnos / 241 s /
US$0,793. Topes de seguridad: `MAX_TURNOS=40`, `PRESUPUESTO_USD=2`.

## Qué sigue, en orden de prioridad

1. **Temporada en vez de carrera + caché en disco.** `construir_temporada(year, tipo="Race")`
   y un caché persistente en SQLite (viene en la stdlib). Una temporada son ~145 peticiones y
   el límite es 30/minuto: hoy cada corrida vuelve a pagar ese peaje. **Es el entregable
   literal de la fase 1**, que pide una temporada completa, no una carrera.
2. **`degradacion_multicarrera(session_keys[], covariables=[...])`** con efecto fijo por
   carrera y por piloto. Es lo único que rompe la colinealidad combustible/desgaste, y
   convierte la cifra de la fase 2 en una estimación con banda de error honesta. Comparte
   plomería con el punto 1: **hacerlos juntos**.
3. **`costo_neto_de_parada(session_key)`.** Generalizar a las 40 paradas lo que el agente hizo
   a mano con un piloto en Hungría (comparar vuelta de entrada y de salida contra el ritmo
   propio: 21,5 s observados contra 22,1 s de `lane_duration`). El simulador de la fase 3
   necesita el tiempo neto perdido, no `lane_duration`.
4. **Contexto de tráfico** con los endpoints `intervals` y `position`: marcar cada vuelta con
   "¿tenía un carro a menos de 1,5 s adelante?". Convierte en filtro lo que hoy el agente
   deja anotado como "a revisar", y permite reemplazar el tosco `ritmo_atipico` (107 % del
   mejor propio) por mediana del stint + bandera de tráfico.
5. **`validar_por_carreras(session_keys[], modelo)`**: validación dejando una carrera afuera,
   con MAE por carrera contra la línea base. Mientras no exista, "mi modelo es mejor" no es
   verificable.

Otras mejoras de capacidad (no de datos): subagente verificador que relea el informe contra
los CSV; bitácora acumulativa que el agente lea al arrancar y a la que anexe hallazgos (hoy
cada corrida empieza amnésica); hooks `PostToolUse` para registrar costo y latencia; y un set
de 3 misiones con respuesta conocida para evaluar cada cambio de prompt o de herramienta.

## Reglas para trabajar en este repo

- **Todo en español de Colombia**, código, comentarios e informes. En la corrida de
  Hungaroring el agente abrió una línea en inglés; el system prompt ya se reforzó, pero vale
  revisarlo si vuelve a pasar.
- Cálculo pesado **dentro de las herramientas MCP**, no en el prompt ni esperando que el
  agente lo haga a mano.
- Las descripciones de las herramientas son prompt: cambiarlas cambia el comportamiento del
  agente. Verificar nombres de columnas con una consulta real antes de escribirlos ahí.
- No volver a pedir a la API lo que ya se pidió (límite de 30/minuto).
- Cuando cambien los números o las decisiones, **actualizar este archivo**: es el contexto de
  la próxima sesión.

## Historial

- **25 nov 2026** — Se construyó `datos_f1.py` (5 herramientas), se adaptó el agente del
  taller al dominio de F1 y se escribió `mision_degradacion.md`. Primera corrida completa:
  Imola 2024.
- **26 nov 2026** — Segunda corrida: Hungaroring 2024 (réplica de la línea base del duro y
  refutación de la hipótesis de que dos paradas romperían la colinealidad). Se relajó el
  chequeo de credenciales para aceptar la sesión local de Claude Code. Se separó el código de
  F1 del taller original (`comun.py`) y se trajo todo a este repo.
