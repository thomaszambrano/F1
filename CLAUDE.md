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
| `cache.py` | **DÓNDE** se guarda lo que ya se le pidió a OpenF1: Redis en RAM, con respaldo en memoria del proceso. | Si Redis no está, avisa una vez y sigue. Una herramienta no falla por falta de caché. |

### El límite de diseño más importante

El agente corre con `tools=["Read", "Write", "Edit"]`: **no tiene Bash y no ejecuta código**.
Consecuencia: **todo cálculo pesado vive dentro de las herramientas MCP** (la unión de
endpoints, la cascada de exclusiones, las regresiones por mínimos cuadrados —resueltas a mano
con eliminación gaussiana, porque no hay numpy ni pandas). Al agente le vuelve un resumen
compacto, advertencias y la ruta de un CSV.

Esto es deliberado, no una limitación pendiente de arreglar: el agente no puede inventarse un
número ni un método, y cada cifra del informe es trazable a una llamada de herramienta. Si en
el futuro se le da Bash para explorar modelos de ML, se gana flexibilidad y se pierde eso.

## Las 9 herramientas

```
buscar_sesiones(year?, pais?, circuito?, tipo?)        → session_key (SIEMPRE primero)
consultar_openf1(endpoint, filtros, limit?)            → filas crudas, máx. 200
exportar_openf1_csv(endpoint, filtros, nombre_archivo) → CSV sin pasar por el contexto
tabla_vueltas(session_key, nombre_archivo?, exceso_de_ritmo?)
construir_temporada(year, tipo?, exceso_de_ritmo?, max_carreras?, desde?, csv_por_carrera?)
degradacion_por_compuesto(session_key, exceso_de_ritmo?, min_vueltas?, nombre_archivo?)
degradacion_multicarrera(session_keys?, year?, tipo?, exceso_de_ritmo?, min_vueltas_carrera?, ...)
costo_neto_de_parada(session_key, exceso_de_ritmo?, umbral_neutralizacion?, marcar_trafico?, ...)
validar_por_carreras(years?, archivos?, compuestos?, min_vueltas_carrera?, nombre_archivo?)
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
  `lenta_para_su_stint`, y los campos `concluyente`, `combustible_identificado` y `advertencia`.

- `construir_temporada` le aplica `tabla_vueltas` a todas las carreras del año y escribe **un
  CSV con la temporada entera** (con `year`, `circuito` y `fecha` en cada fila: eso es lo que
  habilita el efecto fijo por carrera) más un CSV índice con una fila por carrera. Además
  reporta, por compuesto, **en cuántas carreras el combustible es identificable** —o sea dónde
  algún piloto hizo dos o más stints del mismo compuesto—, que es la condición que decide si la
  degradación pura es estimable. Es resumible: `desde=N` y, si se corta, lo ya bajado sale de
  la caché.

- `degradacion_multicarrera` es la única que puede dar una cifra pura en carreras donde una sola
  carrera no alcanza. Pone un **intercepto por cada (carrera, piloto)**, **agrupa los errores por
  stint**, estima el coeficiente por vuelta restante una sola vez con todo el calendario y se lo
  **impone** a cada carrera con una identidad exacta de MCO (error por método delta). Encima trae
  dos bloques que son el punto de la herramienta: `validacion_del_metodo`, que compara la cifra
  impuesta contra la local donde las dos existen y **emite un veredicto** (`DEFENDIBLE`,
  `NO VALIDADA`, `SIN EVIDENCIA`), y `heterogeneidad_entre_circuitos`, con Q de Cochran, I² y
  tau. Devuelve `por_carrera` resumido a propósito: las 16 columnas van al CSV.

- `costo_neto_de_parada` mide lo que cuesta una parada **frente a quien no paró**, que es lo que
  `lane_duration` no dice. Compara la vuelta de entrada y la de salida contra las 5 vueltas
  utilizables del piloto en el mismo stint, deja la de calentamiento aparte, y separa las paradas
  bajo neutralización —medidas contra el ritmo del CAMPO, no contra el propio— de las de carrera
  normal. Con `marcar_trafico` cruza `intervals` y marca si el piloto salió a menos de 1,5 s del
  carro de adelante. No pide nada nuevo a la red salvo el tráfico: se apoya en lo que ya bajó
  `tabla_vueltas`.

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
- Plan gratuito: **histórico desde 2023, 3 peticiones/segundo y 30/minuto**. Los dos límites
  los respeta solo `Limitador` (3/s y 30/min, contando únicamente lo que sale a la red), y la
  caché vive en **Redis, solo en RAM** (`cache.py`): sobrevive entre corridas, así que una
  temporada se baja una vez. Levantarlo:
  `docker compose -f scripts/docker-compose.redis.yml up -d`; revisarlo: `uv run cache.py estado`.
- Una carrera completa son ~1.250-1.350 filas de `laps` (~115-122 KB de CSV).
- **El tope de 30 peticiones/minuto se activa ANTES de los 30.** Medido el 10 dic 2026: con el
  limitador puesto en exactamente 30/minuto, una temporada completa perdió 8 carreras seguidas
  por 429 (de Miami a Hungaroring) después de unos cinco minutos pegado al techo. El limitador
  quedó en **24/minuto y 2/segundo**, y además `_pedir` reintenta dos veces ante un 429 con
  espera de 25 y 50 segundos. Una temporada tarda ~7 minutos la primera vez; después, segundos.

## Metodología y reglas de no-conclusión

- Lo que se mide es **pérdida de ritmo por edad del neumático**, NO desgaste físico (ese no
  es público). No confundirlos en ningún informe.
- `exceso_de_ritmo` (por defecto **0,01**) descarta la vuelta que pasa de la **mediana de su
  propio stint** por más de ese tanto, y solo en stints de 5 vueltas o más. Es un **parámetro, no
  una constante**: la decisión queda en la traza y se puede auditar. Hasta el 14 dic 2026 la regla
  era el 107 % del mejor tiempo del propio piloto en toda la carrera; la etapa 8b la cambió **con
  evidencia medida, no por gusto**, y cambió conclusiones ya publicadas.
- Orden de prioridad de las 7 exclusiones: `sin_tiempo` → `vuelta_1_arrancada_parada` →
  `salida_de_pits` → `entrada_a_pits` → `neutralizada_sc_o_bandera` →
  `sin_compuesto_en_stints` → `lenta_para_su_stint`.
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

**El sesgo del filtro de vueltas lentas.** Se temía que botar vueltas por lentas sesgara la
degradación hacia abajo (selección sobre la variable dependiente). Con la regla del 107 % la
preocupación se cerró por lo chiquito: botaba 3 vueltas en Imola (0,3 %) y 16 en Hungaroring
(1,3 %). La regla de la etapa 8b bota mucho más —114 en Imola (9,2 %) y 146 en Hungaroring
(10,8 %)—, así que **la pregunta se volvió a abrir** y se volvió a medir sobre las tres
temporadas: de los 6.121 cortes, el **34,8 % cae en el tercio final de su stint contra el 33,4 %
de las 59.723 vueltas evaluables**, y la posición mediana de un corte es 0,44 del stint contra
0,50 de todas. No le corta la cola al stint. El campo `sesgo_lentas_para_su_stint` de cada corrida
compara **edades crudas** y hay que leerlo con cuidado: las cortadas salen más viejas (edad mediana
23 contra 15 en Imola) porque los stints largos aportan casi todos los cortes y casi todas las
vueltas viejas. La comparación que vale es la posición dentro del propio stint, y esa está plana.

## La temporada 2024 completa (10 dic 2026, etapa 6)

`construir_temporada year=2024` dejó en `salidas/` las **24 carreras**: 26.629 vueltas, **18.293
limpias (68,7 %)**, 3,1 MB de CSV más un índice de una fila por carrera. Cuando se bajó, Imola y
Hungaroring salieron con las mismas cifras auditadas a mano en noviembre (1.239/1.142 y
1.356/1.204), así que la herramienta de temporada no cambió la de carrera. Las limpias de hoy son
otras —1.031 y 1.074— porque la etapa 8b cambió el filtro de ritmo; las vueltas totales son las
mismas, que es lo que prueba que no se perdió ningún dato.

Tres cosas que esto cambia respecto a lo escrito más arriba:

| Compuesto | Vueltas limpias | Carreras | Carreras con combustible identificable |
|---|---|---|---|
| HARD | 10.816 | 21 | 11 |
| MEDIUM | 6.576 | 20 | 12 |
| SOFT | 1.331 | 19 | 8 |
| INTERMEDIATE | 715 | 2 | 2 |

1. **Ya hay datos de lluvia.** Las 715 vueltas de INTERMEDIATE (Interlagos y otra carrera, las
   dos con combustible identificable) contradicen el "de INTERMEDIATE y WET no hay nada" de más
   arriba. Interlagos es además el caso extremo de cobertura: 59,9 % de limpias, 27 vueltas
   neutralizadas y el INTERMEDIATE como único compuesto que sobrevive al filtro.
2. **El SOFT deja de ser el agujero.** 1.331 vueltas limpias en 19 carreras, contra las 11 de
   Imola que no daban para concluir nada.
3. **La mitad del calendario no separa combustible de desgaste por sí sola**, pero 11-12 carreras
   sí. Eso es justo el material de `degradacion_multicarrera`: imponer un coeficiente de
   combustible identificado FUERA de la carrera que se mide es lo que permitiría recuperar la
   cifra pura de Imola, hoy no estimable.

Entregables en `salidas/` (informes de 19-22 KB con 11 secciones cada uno) y las trazas
completas de las dos corridas en `docs/corridas/`. El grafo del razonamiento del agente
—qué decidió y en qué orden— está en `docs/razonamiento-del-agente.html`.

## Varias carreras a la vez (12 dic 2026, etapa 6b)

`degradacion_multicarrera year=2024` sobre las 22 carreras utilizables, **0 peticiones a la red**
(todo de Redis):

| Compuesto | Vueltas | Stints | Promedio s/vuelta | Agrupado por stint | Ingenuo | I² entre circuitos | tau | Imposición |
|---|---|---|---|---|---|---|---|---|
| HARD | 10.816 | 454 | 0,047 | ±0,003 | ±0,001 | 97,7 % | 0,038 | **NO VALIDADA** (4/11) |
| MEDIUM | 6.576 | 417 | 0,046 | ±0,004 | ±0,002 | 98,0 % | 0,059 | **NO VALIDADA** (6/12) |
| SOFT | 1.331 | 118 | 0,097 | ±0,010 | ±0,004 | 91,8 % | 0,050 | DEFENDIBLE (5/6) |
| INTERMEDIATE | 715 | 36 | −0,048 | ±0,009 | ±0,005 | — | — | SIN EVIDENCIA |

Cuatro cosas de aquí hay que repetirlas en cualquier informe que use estas cifras:

1. **El error ingenuo mentía por 2 a 3 veces.** Agrupar por stint triplica el error del HARD. La
   cifra no cambia; la banda sí.
2. **Sin efectos fijos el HARD da −0,189 s/vuelta**, o sea mejora con la edad. Un sesgo de
   composición de −0,236, cinco veces el efecto medido: los carros rápidos hacen stints largos de
   duro y los lentos stints cortos.
3. **No existe "la degradación del duro".** tau 0,038 contra un promedio de 0,047, y un rango de
   −0,104 (Montreal) a 0,107 (Silverstone). Citar el promedio sin tau es engañoso.
4. **`efecto_combustible_seg_por_vuelta_restante` no es solo combustible:** las vueltas restantes
   bajan mientras la pista se engoma, así que mezcla aligeramiento con evolución de pista. El
   aligeramiento es parejo entre circuitos, la evolución no, y por eso la imposición no se valida
   en HARD ni MEDIUM. **Imola HARD se recupera en 0,069 [0,056, 0,081], pero va reportada como
   aproximada, no como pura.**

## Tres temporadas al día (13 dic 2026, etapa 6c)

El repo medía 2024 con la temporada 2026 ya terminada. Ahora están las tres:

| Temporada | Carreras | Vueltas | Limpias | Peticiones |
|---|---|---|---|---|
| 2024 | 24 de 24 | 26.629 | 18.293 (68,7 %) | 0 (caché) |
| 2025 | 24 de 24 | 26.265 | 18.520 (70,5 %) | 170 |
| 2026 | 23 de 25 | 26.907 | 17.309 (64,3 %) | 161 |

Las limpias son las que deja el filtro de la etapa 8b, no las del 107 % con el que se bajaron: los
CSV se volvieron a filtrar sin pedirle nada a OpenF1 (`scripts/refiltrar_temporadas.py`).

De 2026 faltan dos porque Sakhir y Yeda vienen con `is_cancelled: true` y pedirles vueltas
devuelve 404. Las dos herramientas de temporada ya las filtraban.

**Degradación pura por compuesto** (s/vuelta, error agrupado por stint, veredicto de la
imposición entre paréntesis):

| Compuesto | 2024 | 2025 | 2026 |
|---|---|---|---|
| HARD | 0,047 ±0,003 (NO VALIDADA) | 0,030 ±0,004 (NO VALIDADA) | 0,040 ±0,005 (NO VALIDADA) |
| MEDIUM | 0,046 ±0,004 (NO VALIDADA) | 0,038 ±0,003 (NO VALIDADA) | 0,047 ±0,005 (DEFENDIBLE) |
| SOFT | 0,097 ±0,010 (DEFENDIBLE) | 0,072 ±0,005 (DEFENDIBLE) | 0,027 ±0,006 (DEFENDIBLE) |
| I² entre circuitos, HARD | 97,7 % | 95,7 % | 94,4 % |

Dos cosas para repetir en cualquier informe:

1. **En 2026 el SOFT degrada menos que el HARD** (0,027 contra 0,040), con veredicto favorable en
   los dos. Es la única vez que se invierte el orden esperado. **No digas que el blando de 2026
   aguanta más**: también cabe que la asignación de compuestos del reglamento 2026 haya corrido
   la escala y que ese SOFT no sea el SOFT de 2024. Separarlo pide el compuesto base (C1-C5) por
   carrera, que OpenF1 no publica.
2. **I² no baja de 94 % en ninguna temporada.** La heterogeneidad entre circuitos de la etapa 6b
   no era de 2024: es estructural. El promedio de temporada va siempre con su tau.

**La caché se gana el puesto.** Dos carreras de 2025 fallaron con 502 de OpenF1; el reintento con
los mismos argumentos costó **13 peticiones en vez de 170**. Y `cache.ttl_de` ahora mira el
`date_end` de la sesión: menos de 48 h vence en 1 hora, porque OpenF1 todavía está completando
una carrera recién corrida.

## Lo que cuesta parar en boxes (13 dic 2026, etapa 7)

`costo_neto_de_parada` es la octava herramienta. Mide los segundos que pierde quien para
**contra su propio ritmo en el mismo stint**: compara la vuelta de entrada y la de salida contra
las 5 vueltas utilizables más cercanas del mismo piloto en el mismo stint, y suma las dos
pérdidas. No es `lane_duration` —el tiempo en el carril de boxes— y la diferencia importa.

Sobre las tres temporadas: **2.586 paradas, 1.828 medibles (70,7 %), 1.497 en carrera normal.**

| Cifra | Valor |
|---|---|
| Costo neto mediano, carrera normal | **22,85 s** |
| Rango por circuito (≥15 paradas) | 19,1 s (Spa) a 28,2 s (Imola) |
| Vuelta de entrada | +3,98 s (p25 2,72 · p75 5,29) |
| Vuelta de salida | +19,14 s (p25 16,97 · p75 21,21) |
| Vuelta de calentamiento | **−0,11 s** (p25 −0,50 · p75 +0,33) |
| Amortización mediana | 16,0 vueltas (15,6 a pista libre · 17,4 en tráfico) |
| Paradas bajo neutralización | 331, mediana 21,96 s |

Cuatro cosas para repetir en cualquier informe:

1. **La vuelta de calentamiento no cuesta nada medible.** −0,11 s sobre 1.497 paradas. El costo
   entero está en la vuelta de salida, que es carril de boxes, no goma fría. Si alguien pide
   "cuánto cuesta calentar el neumático", la respuesta medida es: nada que se vea en el reloj.
2. **`lane_duration` acierta en promedio y falla por circuito.** Mediana de la diferencia parada
   a parada: solo −0,13 s. Pero por circuito va de **−8,21 s en Silverstone** a **+3,22 s en
   Melbourne**. Para decidir un undercut de 2 s, usar `lane_duration` no sirve.
3. **Parar bajo safety car no es gratis: 21,96 s contra 22,85 s.** Menos de 1 s. Y ojo con el
   salto de interpretación: esto está medido en **segundos perdidos contra quien no paró**, no en
   posiciones. La ventaja real de la neutralización es que se pierden menos *posiciones* por el
   mismo tiempo, y eso esta herramienta no lo mide.
4. **El tráfico no mostró el efecto que dice el folclore, y el propio test lo desmiente.** De
   1.493 paradas con gap medido, 285 salieron a menos de 1,5 s del carro de adelante. La ganancia
   por vuelta baja de 1,29 a 1,20 s — en la dirección esperada pero chica. **Al apretar el umbral
   a 0,5 s el efecto desaparece** (1,27 contra 1,27): si fuera pérdida aerodinámica, a 0,5 s
   tendría que ser peor. Parece composición —quién para cerca de quién—, no aerodinámica.
   **No uses `salio_en_trafico` como filtro causal.**

**`race_control` no sirve para detectar neutralizaciones.** En las 71 carreras marcó 873 vueltas;
el campo se frenó de verdad en 254. Son 3,4 veces más banderas que neutralizaciones, porque marca
amarillas locales igual que safety cars. La herramienta decide por el **reloj del campo** (15 %
más lento que lo típico) y deja la bandera solo como dato.

**Cuándo se niega a medir.** Si en la vuelta de la parada hay menos de 5 carros con tiempo fuera
de boxes, no existe el contrafáctico y la parada se descarta con motivo `sin_ritmo_de_campo`. Eso
pasa en banderas rojas y paradas en masa: en Silverstone 2024 descarta 31 de 45. Es pérdida de
cobertura a propósito; antes de ese chequeo Interlagos 2024 reportaba 1.539,91 s con toda
seriedad.

Salida: `salidas/f1_paradas_2024_2026.csv`, 2.586 filas, una por parada.

## Qué tan bien predice el modelo (14 dic 2026, etapa 8)

`validar_por_carreras` deja cada carrera afuera, estima con las otras y mide el error contra lo
que esa carrera hizo. **68 carreras, 26 circuitos, 53.473 vueltas**
limpias, sin pedirle nada a OpenF1: lee los CSV de temporada que ya están en `salidas/`.

Las cifras de abajo son las de **después de la etapa 8b**. La etapa 8 se publicó el mismo día con
el filtro del 107 %, y cambiar el filtro le cambió el resultado: lo que decía antes está en el
historial, no borrado. Medir mejor las vueltas tumbó su único hallazgo significativo.

**Primero, lo que no se puede validar.** Dentro de un stint `edad_neumatico` y
`vueltas_restantes` son colineales **exactas** —su suma es constante, verificado a cero de
máquina sobre 3.187 stints—, así que fuera de muestra solo se identifica la pendiente **neta**.
La degradación pura de la etapa 6b no es validable dejando carreras afuera: su identificación
sale de comparar stints dentro de la misma carrera, y esa carrera es la que está afuera.

Error mediano de la pendiente predicha, en segundos por vuelta:

| Compuesto | Carreras | Sin degradación | Calendario | Circuito | Encogido | Piso de ruido |
|---|---|---|---|---|---|---|
| SOFT | 37 | 0,0186 | 0,0173 | **0,0124** | 0,0128 | 0,0059 |
| MEDIUM | 64 | **0,0180** | 0,0194 | 0,0193 | 0,0193 | 0,0032 |
| HARD | 58 | 0,0183 | 0,0186 | 0,0191 | **0,0171** | 0,0022 |
| INTERMEDIATE | 6 | 0,1096 | **0,0859** | 0,0894 | 0,0859 | 0,0107 |

1. **El promedio del calendario no le gana a suponer que el neumático no se degrada**: 30 de 64
   carreras en MEDIUM, 31 de 58 en HARD y 14 de 37 en SOFT, ninguna diferencia significativa. De
   las 165 filas carrera-compuesto, `sin_degradacion` gana 44, `calendario` 45, `circuito` 52 y
   el encogido 24: un reparto casi parejo entre cuatro modelos es el retrato de cuatro modelos
   que no se distinguen. **No publiques una pendiente de calendario como si predijera una
   carrera.**
2. **El circuito ya no le gana al calendario.** Con el filtro del 107 % ganaba 36 de 55 en HARD
   (p = 0,030) y era el único hallazgo significativo de la etapa 8. Con las vueltas mejor medidas
   quedó en **32 de 55 (p = 0,281)**, 34 de 60 en MEDIUM y 16 de 30 en SOFT. Y no es que el filtro
   nuevo tape la señal: **el piso de ruido bajó de 0,0033 a 0,0022 s/vuelta en HARD**, o sea que
   cada carrera quedó mejor medida y la ventaja no apareció. El error de los cuatro modelos se
   aprieta en 0,017-0,019 s/vuelta, apenas por encima de ese piso.
3. **Encoger hacia el calendario casi no mueve nada, y eso ya se sabía.** τ entre circuitos es
   0,0215 a 0,0318 s/vuelta contra pendientes de calendario de −0,0099 a −0,0011: al circuito
   propio le toca un peso de **0,90 a 0,99**. Es el I² por encima de 94 % de la etapa 6c medido
   otra vez, por fuera de muestra.
4. **INTERMEDIATE aparece por primera vez** (6 carreras, 135 stints con pendiente): el filtro del
   107 % aniquilaba las carreras de lluvia porque comparaba vueltas mojadas contra el mejor
   tiempo en seco. Ahí el error es un orden de magnitud más grande (0,086 a 0,110 s/vuelta) y es
   el único compuesto donde modelar la degradación le gana a no modelarla. **Con 6 carreras eso
   no es un hallazgo, es una pista.**

El MAE por vuelta (0,285 a 0,323 s fuera de la lluvia) y el de la pendiente de un stint suelto
(0,028 a 0,059 s/vuelta, del tamaño de la señal) se reportan pero no discriminan. **El nivel que
decide es el de carrera.**

## El filtro de vueltas: cómo se eligió (14 dic 2026, etapa 8b)

La regla vieja descartaba la vuelta más lenta que el **107 % del mejor tiempo del propio piloto en
toda la carrera**. Comparar contra el mejor de la carrera es comparar contra otra carrera: si la
pista estaba mojada al principio y seca después, o si hubo un safety car temprano, el mejor propio
se fija en condiciones que no son las de la vuelta que se está juzgando. La regla nueva compara
contra la **mediana del propio stint**, que es la referencia local.

**Cómo se juzga un filtro sin hacer trampa.** No se puede con el residuo de la regresión: botar las
vueltas que peor ajustan siempre baja el residuo, cualquier filtro «gana». Tampoco con el error
fuera de muestra de la etapa 8: ahí manda la variación real entre carreras (~0,02 s/vuelta) y el
filtro toca el ruido (~0,003). El juez que no es circular es la **concordancia entre mitades**: se
parten los pilotos de cada carrera en dos mitades al azar, se estima la pendiente del mismo
compuesto en cada mitad y se mide |b_A − b_B|. Recortar vueltas stint por stint **no puede fabricar
acuerdo entre carros distintos**; si las dos mitades concuerdan más, es porque se está midiendo
mejor.

**Cómo se eligió el umbral, y por qué así.** Se probaron diez variantes por tres compuestos. Con
treinta comparaciones, el mejor p-valor no sobrevive una corrección por comparaciones múltiples,
así que el 1 % se eligió mirando **solo 2024 y 2025** y se confirmó **una sola vez** contra 2026.

| | 107 % | mediana + 1 % | gana | p |
|---|---|---|---|---|
| Elección (2024-2025) MEDIUM | 0,0136 | 0,0112 | 34 de 42 | 0,0001 |
| Elección (2024-2025) HARD | 0,0099 | 0,0077 | 31 de 37 | 0,0000 |
| **Confirmación (2026) HARD** | 0,0131 | 0,0085 | **15 de 16** | **0,0005** |
| Tres temporadas MEDIUM | 0,0143 | 0,0119 | **49 de 64** | 0,0000 |
| Tres temporadas HARD | 0,0107 | 0,0078 | **44 de 53** | 0,0000 |
| Tres temporadas SOFT | 0,0390 | 0,0303 | 26 de 38 | 0,0336 |

En 2026 SOFT y MEDIUM mejoraron la mediana pero sin significancia (11 de 17 y 14 de 22); el que
confirma de verdad es HARD. Quitar el filtro de ritmo **del todo** es peor que cualquiera de los
dos, en los dos conjuntos.

Reproducir toda esta evidencia: `uv run python scripts/comparar_filtros.py` (1,3 s, sin red).
Recalcula las dos reglas desde las columnas crudas del CSV, así que no depende de cuál esté
aplicada hoy.

**Lo que costó.** Las limpias de las tres temporadas bajan de 57.894 (72,5 %) a **54.122
(67,8 %)**: el filtro nuevo es **más estricto en neto**, no más generoso. Rescata vueltas que el
107 % botaba injustamente —en Silverstone 2024 las limpias suben de 611 a 666— y bota otras que el
107 % dejaba pasar. Decir solo la mitad buena sería vender el cambio.

**Una sola implementación.** `_marcar_lentas_para_su_stint` es una función pura, sin red, y la usan
tanto `_construir_vueltas` (sobre datos de OpenF1) como `scripts/refiltrar_temporadas.py` (sobre
los CSV ya versionados). No hay dos reglas que se puedan desalinear, y volver a correr el
refiltrado sobre un CSV ya filtrado no cambia nada: es idempotente, y hay prueba de eso.

## La CI: qué filtra y qué no (14 dic 2026)

`.github/workflows/ci.yml`, tres trabajos, y **176 pruebas que corren en 2 s sin tocar la red**.

| Trabajo | Qué revisa |
|---|---|
| `calidad` | `ruff` con reglas de error (F, E4/E7/E9, B, SIM, UP, I, C4) y que todo compile |
| `pruebas` | La suite entera en Python 3.11 y 3.13, y que ninguna prueba haya escrito en `salidas/` |
| `secretos` | Que no entre `.env`, ni una llave de API, ni un archivo de más de 10 MB, ni un puerto de Redis u Ollama publicado en `0.0.0.0` |

Las pruebas están divididas por lo que protegen, no por archivo:

- **`test_econometria.py`** — la aritmética de la que cuelgan todas las cifras. Datos sintéticos
  con respuesta conocida: Gauss contra un sistema resuelto a mano, recuperación exacta de
  coeficientes sin ruido, y la equivalencia del centrado por grupo con meter variables dummy
  (Frisch-Waugh-Lovell), que es la promesa entera de `_efectos_fijos`. La más importante:
  **con 20 grupos de ruido idéntico adentro, el error agrupado tiene que salir más ancho que el
  clásico**. Si el sandwich se rompe, esa prueba se cae y ninguna otra lo notaría.
- **`test_reglas_de_datos.py`** — qué vuelta cuenta como neutralizada, cómo se leen las fechas
  raras de OpenF1, que `nombre_archivo_seguro` no deje escribir fuera de `salidas/`, y el TTL
  por edad de sesión de la etapa 6c.
- **`test_contrato_csv.py`** — los CSV versionados contra las listas `COLUMNAS_*` del código, y
  las identidades de cada fila: que `costo_neto` sea de verdad la suma de las dos pérdidas, que
  toda parada sin cifra traiga motivo y ninguna con cifra lo traiga, y que `salio_en_trafico` sea
  exactamente `gap_en_la_salida < 1,5` y no una heurística aparte.
- **`test_cifras_documentadas.py`** — **el filtro que más falta hacía.** Recalcula desde los CSV
  cada número que afirman `CLAUDE.md`, el `README` y este plan, y además exige que el texto
  exacto aparezca en el documento. Se cae de los dos lados: si cambian los datos sin actualizar
  el texto, y si alguien edita el texto sin mirar los datos.
- **`test_herramientas.py`** — la descripción de una herramienta **es prompt**: si cita una
  columna que no existe, el agente la va a buscar y va a improvisar. La prueba extrae cada
  nombre entre comillas invertidas de cada descripción y exige que exista en alguna lista de
  columnas, en el esquema de la herramienta o en un vocabulario declarado a mano. Desde la
  etapa 8 la lista de herramientas se saca del módulo y no a mano: antes la prueba de registro
  comparaba una lista escrita a mano consigo misma, así que una herramienta sin registrar pasaba.
- **`test_tablero.py`** — que lo publicado en el sitio sea lo que sale de los CSV. Reexporta
  los seis JSON y exige que no cambie ni un byte, y además fija a mano las cifras que el tablero
  afirma: la cobertura, el costo de parada, el resultado incómodo de la validación, la
  confirmación del filtro contra 2026 y que la degradación neta del tablero sea **exactamente**
  la pendiente de calendario de la etapa 8. Una de ellas no mira números sino honestidad: que la
  página no venda el contraste de tráfico como efecto causal, porque al apretar el umbral a 0,5 s
  las dos ganancias se igualan.
- **`test_validacion.py`** — que dejar una carrera afuera la deje afuera de verdad. Lo que más
  importa ahí es que restar los estadísticos suficientes de una carrera dé **exactamente** lo
  mismo que reajustar el modelo entero sin ella: se comprueba contra `_efectos_fijos` con
  tolerancia de 1e-10, porque de esa identidad depende que la validación sea barata y honesta
  al mismo tiempo.

**Ninguna prueba toca OpenF1.** El arreglo `sin_red` de `tests/conftest.py` cambia el cliente de
httpx por uno que revienta: una prueba que intente salir falla en vez de pedir. No es purismo
—es que el tope real son 24 peticiones por minuto y una suite que consulte en cada corrida le
gasta la cuota a quien esté bajando una temporada.

**Lo que la CI NO revisa, y hay que decirlo:** que las cifras sean *correctas*. Comprueba que los
documentos digan lo que dicen los CSV y que los CSV cuadren consigo mismos, no que la
metodología detrás sea la adecuada. Eso sigue siendo trabajo de leer el resultado y dudar de él.

**E501 queda fuera a propósito.** Las líneas largas de este repo son descripciones de
herramientas, y una descripción es prompt: partirla en tres no la mejora y sí estorba al leerla
como la lee el modelo.

## El tablero público (15 dic 2026, etapa 9)

**En vivo: <https://f1-pit-wall-six.vercel.app>** (Vercel, proyecto `f1-pit-wall`, desplegado
desde `web/` con `vercel deploy --prod`).

**El sitio es estático de verdad: una visita no le cuesta un request a OpenF1 ni necesita una
llave.** `scripts/exportar_tablero.py` lee los CSV versionados y escribe seis JSON en
`web/public/data/`; `web/` es un Next.js 16.5 con `output: "export"` que los importa en tiempo de
compilación. Sin backend, sin Redis, sin API: lo que se despliega son archivos.

| JSON | Qué lleva |
|---|---|
| `temporadas.json` | Las 71 carreras con vueltas, usables, paradas, lluvia y vueltas neutralizadas, más los motivos de exclusión |
| `degradacion.json` | La curva de delta contra edad por compuesto, la pendiente neta por año y la recta ajustada |
| `validacion.json` | Las 165 filas de la validación dejando una carrera afuera, los cuatro modelos y el reparto de ganadores |
| `paradas.json` | Costo neto por circuito, perfil de la parada, el contraste de tráfico y su falsación |
| `filtro.json` | Los tres conjuntos de la etapa 8b: elección, confirmación y las tres temporadas |
| `stint.json` | Un stint real (Zandvoort 2024, auto 27, 52 vueltas) para el explorador del sitio |

**El exportador no es una segunda implementación: usa las mismas funciones de `datos_f1.py`.** La
primera versión sí fue una segunda implementación y por eso se cayó. Calculaba la pendiente con un
**intercepto por piloto** en vez de **por stint** y daba HARD −0,0094, MEDIUM −0,0032, SOFT
−0,0076: cifras parecidas a las publicadas, de otro estimador. Con intercepto por piloto, vueltas
de stints distintos del mismo piloto entran en la misma comparación, y entre stints el tanque más
liviano y la pista engomada empujan los tiempos hacia abajo mientras la edad del neumático vuelve
a arrancar de cero. Reescrito sobre `_suficientes` y `_pendiente_de` reproduce exacto **HARD
−0,0099, MEDIUM −0,0011, SOFT −0,0041 s/vuelta**, que es la prueba de que es la misma cuenta y no
una parecida.

Tres errores más que encontró la revisión, y que valen por lo que enseñan:

- **El contraste de tráfico publicado no era el documentado.** La primera versión usaba
  `gap_antes_de_entrar` con umbral de 2,0 s sobre el costo neto. El contraste real usa
  `gap_en_la_salida` —que es lo que define `salio_en_trafico`, < 1,5 s— sobre
  `ganancia_por_vuelta_tras_parar`. El sitio publica el contraste **y su falsación**: a 1,5 s son
  1,20 contra 1,29 s/vuelta, a 0,5 s son 1,27 contra 1,27 y el efecto desaparece.
- **Dos cosas distintas con el mismo nombre.** En la validación, `circuito` es el nombre del
  circuito y `circuito` es también uno de los cuatro modelos. En el mismo diccionario, el error
  del modelo le pisó el nombre a la carrera y la tabla del sitio se quedó sin circuitos. Los
  errores de modelo van con prefijo `error_` para que no se vuelva a chocar.
- **La columna `nota` del CSV índice quedó vieja.** Dice «cobertura baja» para carreras que hoy
  pasan del 60 % de vueltas usables, porque se escribió al bajar los datos y el filtro de ritmo
  cambió después (etapa 8b). El tablero **no la publica**: recuenta las vueltas neutralizadas
  desde las vueltas, que es lo que ya promete. Así se puede decir por qué Suzuka 2024, Monte
  Carlo 2024 y Spa 2025 aparecen con 0 vueltas usables: casi toda la carrera corrió neutralizada.

`uv run python scripts/exportar_tablero.py --verificar` no escribe nada y falla si algún JSON
publicado dejó de coincidir con los CSV. Es lo que hace que el sitio no pueda ir por delante de
los datos.

**El sitio público va en inglés; el repo sigue en español.** Es una decisión, no un descuido: lo
va a abrir alguien que no habla español. Lo que esto obliga es que ningún texto del JSON se
imprima tal cual: los títulos de los tres conjuntos del filtro se traducen en el cliente por la
clave estable de cada conjunto (`nombre`), no por el texto.

Lo que el tablero **no** hace, y es a propósito: no corre el agente, no pide nada a OpenF1 y no
guarda nada de quien lo visita. Lo que muestra de una corrida real son los dos informes de
auditoría que ya están en `salidas/`.

## Cómo correr

```bash
uv sync                                                          # instalar dependencias
docker compose -f scripts/docker-compose.redis.yml up -d         # caché (opcional, muy recomendada)
uv run agente.py mision_degradacion.md           # corrida completa (con chat de seguimiento)
uv run agente.py mision_degradacion.md --sin-chat
uv run agente.py degradacion                     # atajo
```

**La caché es opcional pero cambia los tiempos.** Sin Redis, cada corrida vuelve a pedirle a
OpenF1 todo lo que ya pidió la anterior; con Redis, una carrera ya vista se arma en menos de un
segundo. Redis corre **solo en RAM** (`--save "" --appendonly no`, sin volumen): nada toca el
disco, y el costo aceptado es que al reiniciar el contenedor la caché arranca vacía. Si no está
levantado, el servidor MCP avisa una vez por stderr y sigue con la caché en memoria del proceso.
Estado: `uv run cache.py estado` · vaciarla: `uv run cache.py vaciar`.

**Autenticación:** no hace falta API key si ya iniciaste sesión con el CLI `claude` — el SDK
hereda esa sesión del llavero del sistema, y el gasto va contra la suscripción (se ve en
`/usage` dentro de Claude Code, **no** en el Console de la API). Para que facture contra una
API key y aparezca en console.anthropic.com → Usage, poner `ANTHROPIC_API_KEY` en `.env`
(ver `.env.example`).

**Costos de referencia:** Imola 9 turnos / 192 s / US$0,674 · Hungaroring 11 turnos / 241 s /
US$0,793. Topes de seguridad: `MAX_TURNOS=40`, `PRESUPUESTO_USD=2`.

## Qué sigue, en orden de prioridad

1. ~~**Temporada en vez de carrera + caché.**~~ **Hecho el 10 dic 2026** (etapa 6), con una
   decisión distinta a la que decía este plan: la caché quedó en **Redis en RAM**, no en SQLite
   en disco. `construir_temporada` existe y la temporada 2024 completa está en `salidas/`.
2. ~~**`degradacion_multicarrera`** con efecto fijo por carrera y por piloto.~~ **Hecha el 12
   dic 2026** (etapa 6b). Rompe la colinealidad a medias: da una cifra para los circuitos que
   solos no podían, pero su propia prueba de validación dice `NO VALIDADA` en HARD y MEDIUM,
   porque el coeficiente por vuelta restante mezcla combustible con evolución de pista. **Lo que
   falta para cerrarlo es una covariable de evolución de pista** —ritmo del líder vuelta a vuelta
   o temperatura— y con eso el coeficiente se separa en dos.
3. ~~**`costo_neto_de_parada(session_key)`**~~ y ~~**contexto de tráfico**~~. **Hechos el 13
   dic 2026** (etapa 7). 1.497 paradas medidas en las tres temporadas. Lo que queda abierto es
   que en 25 de 71 carreras más de la mitad de las paradas no se puede medir, porque cayeron en
   vueltas donde paró media parrilla y no queda nadie contra quien comparar. **Ese límite no se
   arregla con más datos de OpenF1: es la carrera, no la API.**
4. ~~**Reemplazar `ritmo_atipico` por mediana del stint.**~~ **Hecho el 14 dic 2026** (etapa 8b),
   y le cambió el resultado a la etapa 8. Lo que queda abierto es la **bandera de tráfico** dentro
   de `tabla_vueltas`: hoy el tráfico solo se mide en `costo_neto_de_parada`, así que una vuelta
   lenta por ir detrás de alguien se descarta como si fuera ruido en vez de marcarse como lo que
   es.
5. ~~**`validar_por_carreras`**: validación dejando una carrera afuera.~~ **Hecha el 14 dic
   2026** (etapa 8), y el resultado obliga a cambiar el discurso: el promedio del calendario no
   predice una carrera que el modelo no vio, la historia del circuito sí. Lo que queda abierto es
   medir cuánto se degrada esa transferencia al cruzar el cambio de reglamento de 2026, y que la
   degradación **pura** sigue sin validarse porque fuera de muestra no se identifica.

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

- **Los commits van a nombre del autor humano y de nadie más.** Nada de `Co-Authored-By`
  apuntando a un modelo, ni en el mensaje del commit ni en la descripción de la PR. El trabajo
  asistido sigue siendo trabajo del autor; la herramienta no firma.
- **Licencia MIT** (`LICENSE`), declarada también en `pyproject.toml`. Cubre el código, no los
  datos: esos son de OpenF1 y los CSV de `salidas/` son derivados suyos.
- **Antes de dar algo por terminado, `uv run pytest`.** Son 176 pruebas en 2 s y ninguna toca la red. Si cambias una cifra de un documento, la prueba que la recalcula desde el CSV te dice si el dato la respalda.

## Historial

- **17 dic 2026** — `mision_degradacion.md` le ordenaba al agente `tabla_vueltas` con
  `umbral_ritmo=1.10`, un parámetro que la etapa 8b había eliminado tres días antes al
  reemplazarlo por `exceso_de_ritmo`. No era una errata de documentación: el agente habría
  recibido un error al llegar al paso 4. Ahora pide `exceso_de_ritmo=0.04` —cuatro veces más
  permisivo que el 0,01 por defecto, que es la comparación que el paso quería— y le advierte que
  no lo llame «umbral del 107 %», porque los informes viejos de `salidas/` todavía usan esa
  redacción. **Lo que explica por qué sobrevivió:** `test_herramientas.py` ya revisaba que las
  descripciones de las herramientas no citaran nombres inexistentes, pero (a) no miraba las
  misiones, y (b) su patrón exigía que el nombre estuviera solo entre comillas invertidas, así que
  `umbral_ritmo=1.10` no coincidía con nada. Las dos cosas quedaron tapadas: patrón que admite el
  valor pegado y el mismo filtro aplicado a los `mision_*.md`. De paso salieron dos entradas
  muertas del vocabulario de esa prueba (`umbral_ritmo` y `ritmo_atipico`), que eran justo lo que
  habría dejado pasar la referencia vieja. La suite va de 173 a **176**.

- **17 dic 2026** — Licencia MIT, README con tablero en vivo y cifras de cabecera, y limpieza de
  las 10 ramas de etapa ya mergeadas (`origin` quedó con `main` sola). De paso salieron a la luz
  tres conteos viejos en el README, que decía 8 herramientas cuando son 9 y no listaba
  `validar_por_carreras`. Y se reescribieron los 31 commits de `main` con `git filter-branch`
  quitando el trailer `Co-Authored-By` que llevaban 23 de ellos, más las descripciones de las
  PR #1 a #6. La reescritura se verificó antes de empujarla: **el árbol final es el mismo objeto**
  (`ee7eea2`), 31 commits, autores y fechas de autor idénticas, cero archivos cambiados. El
  force-push fue con `--force-with-lease`. **Lo que esto no borra:** los commits viejos siguen
  accesibles en GitHub por SHA directo —y los enlaza la línea de tiempo de cada PR mergeada—,
  así que ahí el trailer todavía se ve; borrarlo de verdad hay que pedírselo al soporte de
  GitHub. El respaldo local quedó en la rama `respaldo-antes-de-limpiar-atribucion` y el tag
  `respaldo-atribucion-2026-12-17` (sin empujar), por si toca volver atrás.

- **25 nov 2026** — Se construyó `datos_f1.py` (5 herramientas), se adaptó el agente del
  taller al dominio de F1 y se escribió `mision_degradacion.md`. Primera corrida completa:
  Imola 2024.
- **10 dic 2026** — Etapa 6: caché en **Redis solo en RAM** (`cache.py`, sin tocar disco),
  `Limitador` de peticiones, `construir_temporada` y la temporada 2024 completa en `salidas/`.
  Se midió que el tope de OpenF1 muerde antes de 30/minuto y se bajó a 24 con reintento.
- **9 dic 2026** — Se documentó la etapa 0 (servidor ARM en Oracle + Granite) y la convención de
  una rama por etapa.
- **1 dic 2026** — Etapa 1: efectos fijos por piloto, error estándar, y la refutación de la
  réplica del 0,078.
- **26 nov 2026** — Segunda corrida: Hungaroring 2024 (réplica de la línea base del duro y
  refutación de la hipótesis de que dos paradas romperían la colinealidad). Se relajó el
  chequeo de credenciales para aceptar la sesión local de Claude Code. Se separó el código de
  F1 del taller original (`comun.py`) y se trajo todo a este repo.
- **12 dic 2026** — Etapa 6b: `degradacion_multicarrera`, séptima herramienta. Errores agrupados
  por stint, efecto fijo por (carrera, piloto), imposición del coeficiente por vuelta restante con
  método delta, y dos bloques que la herramienta usa para falsearse sola: validación de la
  imposición con veredicto, y meta-análisis entre circuitos. Resultado honesto: la imposición
  **no se valida** en HARD ni MEDIUM porque ese coeficiente mezcla combustible con evolución de
  pista.
- **12 dic 2026** — Etapa 0 cerrada con una medición, no con una suposición: Granite sobre la
  instancia de Oracle hace el prefill 10 veces más lento que el umbral, y la caché de prefijo
  no sobrevive entre peticiones. La misión completa se va a Modal. De paso se destapó que la
  instancia creada (1 OCPU, 12 GB, Ubuntu 20.04) no era la pedida (2 OCPU, 16 GB, 24.04): la
  consola de Oracle muestra lo que pides, no lo que tienes.
- **13 dic 2026** — Etapa 6c: temporadas 2025 y 2026 bajadas y medidas; `cache.ttl_de` ahora
  vence en 1 hora lo de las últimas 48 h. I² por encima de 94 % en las tres temporadas: la
  heterogeneidad entre circuitos es estructural, no un accidente de 2024.
- **13 dic 2026** — Etapa 7: `costo_neto_de_parada`, octava herramienta, con perfil de vueltas y
  contexto de tráfico. 22,85 s de costo neto mediano. Tres cifras absurdas la corrigieron antes
  de que sirviera (Yeda 119 s, Hungría con banderas que no eran neutralizaciones, Interlagos
  1.539 s), y el resultado del tráfico salió **negativo**: el efecto no crece al apretar el
  umbral, así que no es aerodinámica.
- **14 dic 2026** — Etapa 8: `validar_por_carreras`, novena herramienta. 66 carreras dejadas
  afuera una por una. El promedio del calendario **no le gana a suponer que el neumático no se
  degrada** (8 de 64 carreras en MEDIUM); la pendiente del propio circuito sí le ganaba, 36 de 55
  en HARD con p = 0,030 —**y ese hallazgo se cayó el mismo día con la etapa 8b**, ver abajo—. Lo
  que sí quedó demostrado es que dentro de un stint la edad y las vueltas restantes son
  colineales exactas, así que la degradación *pura* no se puede validar fuera de muestra.
- **14 dic 2026** — CI en GitHub Actions: 114 pruebas (econometría con datos sintéticos,
  contrato de los CSV, cifras de los documentos recalculadas desde los datos, y las descripciones
  de las herramientas contra las columnas que existen), `ruff` con reglas de error y un trabajo
  que vigila secretos y puertos publicados. Montándola aparecieron dos defectos reales: una
  amortización de **−67,1 vueltas** (costo neto negativo dividido por ganancia positiva, ahora 0)
  y un cierre que no ataba la variable del bucle en `costo_neto_de_parada`.
- **15 dic 2026** — Etapa 9: el tablero público. `scripts/exportar_tablero.py` y
  `tests/test_tablero.py` (11 pruebas, la suite pasa de 162 a 173), y `web/`, un Next.js con
  export estático que no le cuesta un request a OpenF1. Lo que más enseñó fue un error que no se
  veía: el exportador calculaba la pendiente con intercepto por piloto en vez de por stint y daba
  cifras **parecidas** a las publicadas. Parecidas es peor que distintas, porque no se nota.
- **14 dic 2026** — Etapa 8b: sale el filtro del 107 % del mejor propio y entra la **mediana del
  propio stint + 1 %**. El umbral se eligió midiendo **solo 2024-2025** con concordancia entre dos
  mitades al azar de la parrilla, y se confirmó **una sola vez** contra 2026 (HARD, 15 de 16,
  p = 0,0005): con diez variantes por tres compuestos, el mejor p-valor no sobrevive una corrección
  por comparaciones múltiples. Deja **menos** vueltas limpias, no más (67,8 % contra 72,5 %), y le
  **tumbó a la etapa 8 su único hallazgo significativo**: el circuito pasó de ganarle al calendario
  36 de 55 a 32 de 55 (p = 0,281) mientras el piso de ruido bajaba de 0,0033 a 0,0022 s/vuelta.
  Apareció INTERMEDIATE, que el filtro viejo aniquilaba comparando vueltas mojadas contra el mejor
  tiempo en seco. Antes de que uno sirviera, **cuatro prototipos salieron negativos**, y el primero
  además empeoró MEDIUM y HARD por querer reemplazar también la neutralización de `race_control`.
