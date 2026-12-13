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
- `degradacion_por_compuesto` devuelve, por compuesto: la **degradación PURA con un intercepto
  por piloto** (efectos fijos por centrado, teorema de Frisch-Waugh-Lovell) con su **error
  estándar e intervalo del 95 %**, la **pendiente NETA** (neumático + aligeramiento, lo que se
  ve en pista), el **efecto del combustible**, la cifra del modelo viejo sin efectos fijos y el
  **sesgo de composición** entre las dos, la pendiente de cada piloto y su mediana, un control
  interno con efectos fijos por stint, la curva de tiempo por edad, el sesgo del filtro
  `ritmo_atipico`, y los campos `concluyente`, `combustible_identificado` y `advertencia`.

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
  stint, `edad_neumatico + vueltas_restantes` es **constante por construcción**
  (`tyre_age_at_start − lap_start + ultima_vuelta`). Consecuencias, las dos verificadas en
  datos: (a) **efectos fijos por stint y término de combustible juntos son un sistema singular**,
  siempre, así que ese modelo solo sirve como control sin el combustible; (b) el combustible se
  identifica **únicamente** con la variación ENTRE stints del mismo piloto, así que en un
  compuesto donde ningún piloto hizo dos stints —Imola HARD, Hungaroring SOFT— la degradación
  pura **no es estimable** y la herramienta devuelve `combustible_identificado: false`. Ahí solo
  se puede reportar la pendiente neta.
- **El efecto del combustible queda en 0,037-0,042 s por vuelta restante** en las dos carreras y
  en los compuestos donde se identifica. Es consistente y del orden físico correcto
  (≈1,7 kg/vuelta × ≈0,03 s/kg), y sirve de control de sanidad del modelo.
- **La edad 0 nunca se observa.** La primera vuelta de cada stint es salida de pits o la vuelta 1
  de la carrera, y las dos quedan excluidas: en las dos carreras eso es 60/60 y 47/47 stints. La
  edad mínima observable es 1 y el intercepto es extrapolación de una vuelta hacia atrás. Por eso
  `edad_neumatico` se deja igual al campo `tyre_age_at_start` de OpenF1, **sin sumarle 1**: la
  pendiente es idéntica en las dos convenciones y así la columna es trazable contra la API.
- **Validación (regla del proyecto):** predecir **carreras completas no vistas**. Nunca partir
  vueltas de la misma carrera entre entrenamiento y prueba: la vuelta 14 y la 15 del mismo
  stint caerían en ambos lados y la métrica sale bonita y falsa.

## Resultados verificados hasta hoy (2 carreras)

> Cifras **revisadas el 1 dic 2026** con el estimador de la etapa 1 (intercepto por piloto). Se
> dejan al lado las del modelo anterior, porque la diferencia entre las dos es el hallazgo.

| | Imola 2024 (`9515`) | Hungaroring 2024 (`9566`) |
|---|---|---|
| Vueltas limpias (umbral 1,07) | 1.142 / 1.239 — 92,2 % | 1.204 / 1.356 — 88,8 % |
| Paradas · mediana de pit lane | 26 · 30,1 s | 40 · 21,8 s |
| MEDIUM — degradación pura | **0,070** ± 0,005 s/vuelta | **0,061** ± 0,006 s/vuelta |
| MEDIUM — modelo viejo (sin efectos fijos) | 0,057 | 0,076 |
| HARD — degradación pura | **no estimable** (ningún piloto repitió el compuesto) | **0,074** ± 0,004 s/vuelta |
| HARD — modelo viejo (sin efectos fijos) | 0,078 | 0,078 |
| HARD — pendiente neta (único comparable) | **0,015** ± 0,002 | **0,028** ± 0,003 |
| Efecto del combustible | 0,037 s/vuelta restante | 0,042 s/vuelta restante |
| SOFT | no concluyente (11 vueltas, 2 pilotos) | 34 vueltas: pendiente negativa, no interpretable |
| Vueltas para que el desgaste pague la parada | ≈29 medio (antes ≈33) · duro no estimable | ≈24 duro (igual) · ≈27 medio (antes ≈24) |

**El "0,078 s/vuelta replicado en dos circuitos" no existe: eran dos cosas distintas con el
mismo número.** En Hungaroring la cifra sobrevive (0,074 pura, sesgo de composición de solo
0,005): ahí 16 de 43 pares piloto-compuesto hicieron dos stints, y esa variación entre stints es
la que permite separar neumático de combustible. En Imola los 19 stints de duro son 19 pilotos
con un stint cada uno, así que el intercepto por piloto equivale al intercepto por stint y la
separación es **matemáticamente imposible**. El modelo viejo la "resolvió" apoyándose en las
diferencias de velocidad entre pilotos: le cargó 0,078 al neumático y 0,064 al combustible
—casi el doble del efecto físico— cuando lo único medible ahí es una **pendiente neta de
0,015 s/vuelta**. La neta es lo que no se movió: 0,014 en el modelo viejo, 0,015 en el nuevo.

Comparando lo comparable (netas, lo único que existe en ambas), **el duro pierde 0,015 s/vuelta
en Imola y 0,028 en Hungaroring: un factor de casi 2 entre circuitos.** Eso sí es un hallazgo, y
es el contrario del que decía la réplica falsa.

La línea base a superar en la fase 2 es `ritmo_base_del_piloto + pendiente × edad_neumatico` con
estas cifras. Pero son **dos carreras**: falta el SOFT con stints de verdad, carreras de lluvia
(de INTERMEDIATE y WET no hay nada) y circuitos de degradación alta.

**Lo que el filtro `ritmo_atipico` NO estaba haciendo.** Se temía que botar vueltas por lentas
sesgara la degradación hacia abajo (selección sobre la variable dependiente). Medido: bota 3
vueltas en Imola (0,3 %) y 16 en Hungaroring (1,3 %), y en Hungaroring las botadas tienen edad
mediana 4,5 contra 12 de las limpias, o sea **son más jóvenes**, no neumáticos acabados. El filtro
se queda como está; la preocupación queda cerrada con datos y documentada en el campo
`sesgo_ritmo_atipico` de cada corrida.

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

## Dónde corre el modelo: medido, no supuesto (12 dic 2026, etapa 0)

**Un servidor de CPU en Oracle no sostiene al agente. La misión completa va a Modal con GPU.**

Medido sobre la instancia real —`VM.Standard.E5.Flex` de 1 OCPU y 12 GB, Ubuntu 20.04,
Ollama 0.40.22, `ibm/granite4:tiny-h`— con `scripts/medir_ollama.py`:

| | Medido | Umbral |
|---|---|---|
| Generación | 21,0 tok/s | > 10 tok/s ✅ |
| Prefill | 33,5 tok/s (16.386 tokens en 489 s) | 20k tokens en < 60 s → **dio 597 s** ❌ |
| Caché de prefijo | **No sobrevive**: 480,6 s contra 489,0 s en frío | — |

Tres lecciones que se aplican a cualquier decisión futura de dónde correr un modelo:

1. **Medir el prefill, no la generación.** El agente lee mucho más de lo que escribe: un
   `tabla_vueltas` recortado son ~10.000 tokens de entrada contra ~300 de salida. Los tok/s de
   generación que publica todo el mundo habrían dado un «sí» falso aquí.
2. **La caché de prefijo pesa más que la velocidad bruta.** Sin ella el costo de una
   conversación crece al cuadrado: la misión simulada de 10 turnos pasa de 52 a 276 minutos.
3. **`granite4:tiny-h` es híbrido Mamba-2**, y la hipótesis —no verificada— de por qué no hubo
   caché es que el estado recurrente no se rebobina a un prefijo como sí se rebobina una caché
   de KV. Si alguna vez importa elegir modelo local, hay que verificarlo contra uno denso.

El margen (un factor de 10) es lo que permite extender la conclusión: la ARM Always Free tiene
el doble de núcleos físicos pero no tiene AVX-512, y los 2 OCPU que se habían pedido darían
~300 s. Ninguno se acerca a 60. **No hay que perseguir capacidad de A1 ni re-medir.** Lo medido
no descarta a Oracle para tareas de **un solo turno** con un modelo más chico (`micro-h`).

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
- **12 dic 2026** — Etapa 0 cerrada con una medición, no con una suposición: Granite sobre la
  instancia de Oracle hace el prefill 10 veces más lento que el umbral, y la caché de prefijo
  no sobrevive entre peticiones. La misión completa se va a Modal. De paso se destapó que la
  instancia creada (1 OCPU, 12 GB, Ubuntu 20.04) no era la pedida (2 OCPU, 16 GB, 24.04): la
  consola de Oracle muestra lo que pides, no lo que tienes.
