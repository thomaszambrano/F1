# Muro de boxes — Hungaroring 2024: vueltas limpias y línea base de degradación

**Carrera:** GP de Hungría 2024, Hungaroring (Budapest) · 21 de julio de 2024 · 70 vueltas
**Sesión:** Race · `session_key = 9566` · `meeting_key = 1241`
**Fecha de consulta:** 25 de noviembre de 2026
**Para:** estratega de carrera y ingeniero de ML (fase 2)

---

## 1. Resumen ejecutivo

De las 1.356 vueltas registradas en la carrera, **1.204 (88,8 %) quedan utilizables** para medir degradación con el filtro que recomiendo (umbral de ritmo 107 %). Los 20 pilotos aportan al menos una vuelta limpia, no llovió y solo hubo dos vueltas neutralizadas (63 y 64).

La cifra que el modelo de la fase 2 tiene que superar es **0,078 s por vuelta de envejecimiento en el HARD y 0,076 s en el MEDIUM**, una vez descontado el efecto del combustible. El **SOFT lo declaro no concluyente**: solo 3 pilotos y datos útiles hasta 5 vueltas de edad.

El hallazgo que más le sirve al estratega: en esta carrera la degradación fue **tan plana** que un neumático tendría que rodar **unas 24 vueltas de más** para que la pérdida acumulada iguale los 21,8 s que cuesta pasar por el pit lane. En Hungaroring 2024 parar no se pagó por desgaste, se pagó por la regla de los dos compuestos, por el tráfico y por el delta entre compuestos.

**Advertencia que no se negocia:** lo que medimos es **pérdida de ritmo asociada a la edad del neumático**, no desgaste físico. El desgaste real (espesor de goma, temperatura de carcasa) no es público. Nadie debe leer estas pendientes como milímetros de goma.

---

## 2. Cifras clave

| Indicador | Valor |
|---|---|
| Vueltas registradas en la sesión | 1.356 |
| Vueltas limpias (umbral 107 %) | 1.204 (88,8 %) |
| Vueltas limpias (umbral 110 %) | 1.219 (89,9 %) |
| Pilotos con datos | 20 |
| Pilotos sin ninguna vuelta limpia | 0 |
| Paradas en boxes registradas | 40 |
| Mediana de tiempo en pit lane (`lane_duration`) | 21,8 s (mín. 21,0 · máx. 23,4) |
| Lluvia | No |
| Temperatura de pista | 40,4 °C a 49,7 °C |
| Vueltas neutralizadas (SC / bandera) | 63 y 64 |

---

## 3. Cobertura: qué entra y qué sale

### 3.1 Vueltas excluidas por motivo (umbral 107 %)

| Motivo de exclusión | Vueltas | % del total |
|---|---|---|
| Entrada a pits | 40 | 2,9 % |
| Salida de pits | 40 | 2,9 % |
| Neutralizada por SC o bandera | 35 | 2,6 % |
| Vuelta 1 (arrancada parado) | 19 | 1,4 % |
| Ritmo atípico (> 107 % del mejor propio) | 16 | 1,2 % |
| Sin tiempo de vuelta | 2 | 0,1 % |
| **Total excluidas** | **152** | **11,2 %** |
| **Limpias** | **1.204** | **88,8 %** |

El motivo que más vueltas quita es **el par entrada + salida de boxes: 80 vueltas (5,9 %)**, y es inevitable: hubo 40 paradas y cada una contamina dos vueltas. Ninguno de los seis filtros, por sí solo, nos deja sin compuesto ni sin piloto.

### 3.2 Vueltas limpias por compuesto

| Compuesto | Vueltas limpias | Pilotos con vueltas | Pilotos con pendiente estimable (≥5 vueltas) | Rango de edad del neumático | ¿Concluyente? |
|---|---|---|---|---|---|
| HARD | 785 | 20 | 20 | 1 a 40 vueltas | **Sí** |
| MEDIUM | 385 | 17 | 14 | 1 a 30 vueltas | **Sí** |
| SOFT | 34 | 6 | 3 | 1 a 15 (útil solo hasta 5) | **No concluyente** |

**Por qué marco el SOFT como no concluyente,** aunque pase por un pelo el mínimo de 20 vueltas: solo 3 pilotos alcanzan las 5 vueltas necesarias para estimarle una pendiente (el mínimo exacto de la regla), la curva de tiempos por edad se queda sin datos después de la vuelta 5 de vida del neumático, y la pendiente sale **negativa** (−0,139 s/vuelta), o sea el neumático "mejoraría" al envejecer, lo cual no es físicamente creíble. Son stints de final de carrera con pista en mejores condiciones y pilotos atacando. **No le doy recomendación de estrategia al SOFT en este circuito.**

---

## 4. La decisión del umbral: 107 % vs 110 %

Corrí la tabla con los dos umbrales. El umbral de ritmo descarta la vuelta cuando es más lenta que X veces el mejor tiempo **del propio piloto** (así no castigamos al carro lento, solo la vuelta rara del carro).

| | Umbral 107 % | Umbral 110 % | Diferencia |
|---|---|---|---|
| Vueltas limpias | 1.204 (88,8 %) | 1.219 (89,9 %) | **+15 vueltas (+1,1 pp)** |
| Excluidas por ritmo atípico | 16 | 1 | −15 |
| HARD: vueltas / pendiente ajustada | 785 / 0,078 | 797 / 0,080 | +12 / +0,002 |
| MEDIUM: vueltas / pendiente ajustada | 385 / 0,076 | 388 / 0,075 | +3 / −0,001 |
| SOFT | 34 / no concluyente | 34 / no concluyente | igual |

**Me quedo con 107 %.** Razones, en orden:

1. **Lo que se gana es ruido, no señal.** Las 15 vueltas extra son, por definición, vueltas entre 7 % y 10 % más lentas que el mejor ritmo del propio piloto: en el Hungaroring, un circuito estrecho donde adelantar es casi imposible, eso es **tráfico y pelea rueda a rueda**, no neumático gastado. Son vueltas en las que el piloto perdió 6 segundos detrás de otro carro.
2. **No cambian la respuesta.** La pendiente del HARD se mueve 0,002 s/vuelta y la del MEDIUM 0,001 s/vuelta. Pagar con ruido un cambio de dos milésimas no tiene sentido.
3. **A 110 % el filtro deja de filtrar.** Pasa de descartar 16 vueltas a descartar 1: en la práctica se apaga, y perdemos la red de seguridad contra el error de dedo o la vuelta de cuidado del motor.

Para el pipeline: **`umbral_ritmo = 1.07`**. Las dos cifras quedan escritas arriba para que nadie tenga que volver a correrlo.

---

## 5. Línea base de degradación

Unidad: **segundos de tiempo de vuelta que se pierden por cada vuelta de vida del neumático.**

| Compuesto | Pendiente mediana por piloto (sin ajustar) | **Pendiente agrupada ajustada por combustible** | Efecto del combustible (s por vuelta restante) | Rango entre pilotos | Veredicto |
|---|---|---|---|---|---|
| HARD | 0,030 | **0,078** | 0,044 | −0,02 a +0,138 | Concluyente |
| MEDIUM | −0,002 | **0,076** | 0,055 | −0,25 a +0,049 | Concluyente |
| SOFT | −0,139 | −0,082 | 0,063 | −0,155 a +0,205 | **No concluyente** |

### 5.1 Las dos pendientes, y por qué son distintas

Hay dos maneras de medir lo mismo y dan números muy distintos. Vale la pena entender por qué, porque de ahí sale la cifra que el modelo debe batir.

**Pendiente mediana por piloto (0,030 s en HARD).** Le medimos a cada piloto, por separado, cuánto se le fue alargando la vuelta a medida que envejecía su neumático, y después tomamos el valor del medio entre los 20 pilotos. Tomamos el del medio —la mediana— en vez del promedio para que un piloto con un stint raro no arrastre el resultado. Está bien, pero tiene una trampa grande.

**La trampa es el combustible.** Dentro de un stint pasan dos cosas al mismo tiempo y en sentido contrario: el neumático se envejece (el carro se vuelve más lento) y el tanque se vacía (el carro se vuelve más rápido). En esta carrera medimos que **el carro gana entre 0,044 y 0,055 s por vuelta solo por quemar gasolina**. Es casi del mismo tamaño que la degradación. Los dos efectos se cancelan y el cronómetro muestra una vuelta casi constante: de ahí que el MEDIUM salga en **−0,002 s/vuelta**, como si el neumático no se gastara nunca. No es que no se gaste: es que el carro adelgazando le está tapando el desgaste.

**Pendiente agrupada ajustada por combustible (0,078 s en HARD).** Aquí juntamos las vueltas de todos los pilotos y le pedimos al cálculo que separe las dos cosas: cuánto del cambio de tiempo se explica por la edad del neumático y cuánto por las vueltas que faltan por correr, que es nuestra manera de medir cuánta gasolina queda. Esta es **la cifra buena** y la que el modelo de la fase 2 tiene que superar: el neumático sí se degrada, a unos **0,078 s por vuelta en HARD y 0,076 en MEDIUM**, pero el carro aligerándose se come casi todo en el cronómetro.

**Lo que esto significa para el estratega:** HARD y MEDIUM se degradaron **prácticamente igual** en Hungaroring 2024 (0,078 vs 0,076 s/vuelta, una diferencia de 2 milésimas que no es distinguible con los datos de una sola carrera). La decisión entre uno y otro en este circuito no se gana por degradación; se gana por el ritmo base de cada compuesto, por la obligación de usar dos compuestos y por la posición en pista.

**Dato suelto que el ML debe mirar con lupa:** en MEDIUM, las pendientes individuales van de −0,25 a +0,049 s/vuelta. Ese −0,25 es un piloto que con el neumático viejo giraba *mucho* más rápido, señal casi segura de que empezó el stint atrapado en tráfico y después salió a pista libre. Queda **a revisar** en el CSV por piloto; no es un dato de degradación.

### 5.2 Cómo se ve el envejecimiento del HARD (tiempos medianos)

| Edad del neumático | Mediana del tiempo de vuelta | Vueltas en la muestra |
|---|---|---|
| 1 vuelta | 83,97 s | 24 |
| 5 vueltas | 84,08 s | 29 |
| 10 vueltas | 84,72 s | 29 |
| 15 vueltas | 84,53 s | 30 |
| 20 vueltas | 84,26 s | 27 |
| 25 vueltas | 84,77 s | 21 |
| 30 vueltas | 84,64 s | 9 |
| 39 vueltas | 85,08 s | 4 |

La subida de punta a punta es de poco más de un segundo en 39 vueltas, y **no es una línea limpia**: sube y baja. Eso es, de nuevo, el combustible empujando para abajo y el tráfico metiendo ruido. Y ojo con el final de la tabla: a 30 vueltas de edad quedan 9 casos y a 39 quedan 4. Las últimas filas son de muy pocos carros —los que podían estirar el stint— así que no hay que leerlas como el comportamiento típico del compuesto.

---

## 6. ¿A cuántas vueltas de degradación equivale una parada en boxes?

Esta es la cuenta que va a hacer el simulador. La mediana de tiempo en el pit lane fue **21,8 s** (40 paradas, entre 21,0 y 23,4 s).

**La cuenta correcta es acumulada, no instantánea.** Si uno estira el stint, no pierde 0,078 s una sola vez: pierde 0,078 s en la primera vuelta extra, 0,156 en la segunda, 0,234 en la tercera, y así. Lo que hay que comparar contra los 21,8 s de la parada es **la suma de todo lo que se va perdiendo**. Haciendo esa suma:

| Compuesto | Pendiente usada | **Vueltas extra hasta que la pérdida acumulada iguala los 21,8 s de la parada** |
|---|---|---|
| HARD | 0,078 s/vuelta | **≈ 24 vueltas** |
| MEDIUM | 0,076 s/vuelta | **≈ 24 vueltas** |
| HARD (usando la pendiente sin ajustar, 0,030) | 0,030 s/vuelta | ≈ 38 vueltas |
| SOFT | — | No se calcula (no concluyente) |

**Traducción para el muro:** en Hungaroring 2024, para que el desgaste del neumático justifique por sí solo entrar a boxes, habría que haber rodado **unas 24 vueltas de más** con la goma vieja. En una carrera de 70 vueltas con dos paradas, los stints duraron entre 20 y 28 vueltas, es decir: **la degradación casi nunca alcanzó a pagar la parada.** Las paradas de esta carrera se explican por la obligación de usar dos compuestos, por el tráfico y por buscar pista libre — no por neumáticos acabados. Un simulador que decida solo mirando degradación va a recomendar no parar nunca, y va a estar equivocado por razones que no están en estos datos.

**Dos salvedades sobre los 21,8 s:**

1. `lane_duration` es el tiempo dentro del pit lane, **no el tiempo total perdido** frente a quien no paró. El número bueno para el simulador es el segundo, y hay que construirlo comparando las vueltas de entrada y de salida contra el ritmo propio del piloto. Queda como tarea de la fase 1.
2. Revisé un caso para ver si están cerca: Verstappen (#1), parada de la vuelta 21. Su vuelta de entrada costó +2,5 s sobre su ritmo y su vuelta de salida +19,0 s, o sea **≈ 21,5 s de exceso observado**, contra un `lane_duration` de 22,1 s. En este circuito las dos cifras se parecen. Pero **es un solo piloto de 40 paradas**, no una mediana: no lo tomen como validado.

---

## 7. Reglas de limpieza aplicadas

Para que la fase 1 lo codifique idéntico. Cada filtro, con su razón en una línea.

| # | Regla | Por qué |
|---|---|---|
| 1 | Descartar vueltas sin `lap_duration` | Sin tiempo de vuelta no hay nada que medir (2 casos en esta carrera). |
| 2 | Descartar la vuelta 1 de cada piloto | Arranca parado e incluye la largada: no es representativa del ritmo (19 casos). |
| 3 | Descartar la vuelta de **salida** de boxes (`is_pit_out_lap = true`) | Incluye la travesía del pit lane y el neumático frío: Verstappen perdió 19 s en la suya (40 casos). |
| 4 | Descartar la vuelta de **entrada** a boxes (vuelta con registro en `pit`) | Incluye la frenada y la entrada al pit lane, no el ritmo en pista (40 casos). |
| 5 | Descartar vueltas bajo safety car o bandera, según `race_control` | El ritmo lo fija la neutralización, no el neumático (35 casos; vueltas 63 y 64). |
| 6 | Descartar vueltas sin compuesto asignado al cruzar con `stints` | Sin saber qué goma era, la vuelta no sirve para una línea base por compuesto (0 casos aquí). |
| 7 | Descartar vueltas más lentas que **107 %** del mejor tiempo del propio piloto | Saca tráfico, errores y vueltas de cuidado; se compara contra el propio piloto para no castigar al carro lento (16 casos). |
| 8 | Asignar compuesto y edad del neumático cruzando `laps` con `stints` por `lap_start`/`lap_end` + `tyre_age_at_start` | **`laps` no trae el compuesto**: hay que cruzarlo o no hay análisis por goma. |
| 9 | Exigir ≥5 vueltas limpias por piloto y compuesto para estimarle pendiente | Con menos vueltas la pendiente de un piloto es puro ruido. |
| 10 | Declarar **no concluyente** todo compuesto con <20 vueltas limpias o <3 pilotos | Evita publicar una línea base que en realidad es el stint de un solo carro (aplicado al SOFT). |

### Dos cosas confirmadas sobre la forma de los datos

- **`laps` NO trae el compuesto del neumático.** Las columnas de `laps` son `date_start`, `driver_number`, `duration_sector_1/2/3`, `i1_speed`, `i2_speed`, `is_pit_out_lap`, `lap_duration`, `lap_number`, `st_speed`, `meeting_key`, `session_key`. El compuesto sale de `stints`, que entrega `compound`, `lap_start`, `lap_end` y `tyre_age_at_start` (ejemplo verificado: Verstappen hizo MEDIUM vueltas 1-21, HARD 22-49, MEDIUM 50-70).
- **`lap_duration` puede venir vacío**, y pasó: 2 vueltas de esta carrera quedaron sin tiempo y están excluidas con el motivo `sin_tiempo`. No es un cero, es un dato que no existe: si el pipeline lo trata como 0 segundos, rompe todo el análisis. Lo mismo aplica a `i1_speed`/`st_speed`, que vienen nulos en varias vueltas, y a **`stop_duration` en `pit`, que viene vacío en esta carrera**: hay que usar `pit_duration` / `lane_duration`.

---

## 8. Tres riesgos para el modelo de la fase 2

**Riesgo 1 — El modelo va a aprender el combustible y creer que aprendió el neumático.**
Dentro de un stint, la edad del neumático y las vueltas que faltan por correr avanzan juntas, vuelta a vuelta, casi en paralelo. Medimos que el combustible vale 0,044-0,055 s por vuelta y la degradación 0,076-0,078: son del mismo tamaño y van en sentido contrario. Un modelo que reciba solo "edad del neumático" va a aprender la mezcla de los dos y va a reportar una degradación de casi cero (como el −0,002 del MEDIUM crudo). **Hay que meterle la carga de combustible como variable propia**, y aun así, con una sola carrera, separar los dos efectos es frágil.

**Riesgo 2 — Desbalance brutal entre compuestos y entre edades.**
HARD tiene 785 vueltas limpias y 20 pilotos; MEDIUM 385 y 14; SOFT 34 y 3. Y dentro del HARD, la muestra se adelgaza al final: 29 vueltas a edad 10, pero 9 a edad 30 y 4 a edad 39. Peor: los stints largos los hicieron solo los carros que podían estirarlos, en aire limpio. El modelo va a predecir decentemente el HARD joven y va a **inventar** el SOFT y las edades extremas, con la misma cara de confianza. Si sale al muro así, va a recomendar estrategias sobre goma que nunca vio.

**Riesgo 3 — Fuga de datos: partir las vueltas al azar da una métrica mentirosa.**
**La validación va por carreras completas, no mezclando vueltas de la misma carrera entre entrenamiento y prueba.** Si se parten las 1.204 vueltas al azar, la vuelta 14 de un stint queda en entrenamiento y la 15 del mismo stint en prueba: son casi la misma vuelta, mismo carro, mismo combustible, misma pista, mismo tráfico. El modelo las "acierta" y el error de prueba sale precioso y falso. **La partición debe ser: carreras enteras para entrenar, carreras enteras nunca vistas para probar.** Y si se puede, también por circuito, porque el Hungaroring no se parece a Spa.

*Riesgo extra que vale anotar:* la temperatura de pista se movió entre 40,4 °C y 49,7 °C **dentro de esta misma carrera**. La degradación no es la misma a 40 que a 50 grados, así que la temperatura por vuelta debería entrar al modelo; si no entra, parte del "ruido" que el modelo no explique es en realidad la pista calentándose y enfriándose.

---

## 9. Lo que falta para que esta línea base sirva de verdad

**Una carrera no es evidencia.** Esto es el Hungaroring 2024: un circuito lento, estrecho, donde adelantar es casi imposible, en seco y con pista entre 40 y 50 °C. Lo que aquí llamamos "línea base" es el punto de partida de un solo fin de semana. Para cerrar la línea base hace falta:

- **Compuestos:** el **SOFT**, con sentido. Aquí hay 34 vueltas de 3 pilotos y una pendiente negativa imposible. Se necesitan carreras donde el SOFT haga stints de verdad (Mónaco, Las Vegas, Qatar) y, de paso, las carreras de **lluvia** con INTERMEDIATE y WET, de las que no tenemos absolutamente nada.
- **Circuitos de otro tipo:** uno de alta abrasión y curva rápida y larga (**Silverstone, Barcelona, Suzuka**), uno de baja degradación y mucha recta (**Monza, Spa**) y uno de calle con pista sucia (**Mónaco, Bakú, Singapur**). La degradación de Hungaroring no se puede extrapolar a ninguno de ellos.
- **Rango térmico:** carreras frías (Silverstone, Spa en octubre) y carreras muy calientes (Bahréin, Qatar) para que el modelo vea la temperatura moverse entre carreras y no solo dentro de una.
- **Volumen:** como regla práctica, **una temporada completa (20-24 carreras)** antes de confiar en una pendiente por compuesto, y al menos 3 carreras por circuito antes de confiar en una pendiente por circuito.
- **Y el dato que nunca vamos a tener:** el desgaste físico del neumático. No es público. Todo lo que este informe puede entregar es **pérdida de ritmo asociada a la edad de la goma**. Cualquier conclusión sobre vida útil real del neumático está fuera del alcance de estos datos.

---

## 10. Fuente y metodología

**Fuente:** OpenF1 — https://openf1.org/docs/ (plan gratuito, histórico desde 2023).

**Endpoints y filtros usados:**

| Endpoint | Filtro | Para qué |
|---|---|---|
| `sessions` | `year=2024`, `country_name=Hungary`, `session_name=Race` | Ubicar la sesión y confirmar `session_key=9566`, circuito y fecha |
| `laps` | `session_key=9566` (exploración: `&driver_number=1&lap_number<=3` y `&lap_number>=20&lap_number<=23`) | Tiempos de vuelta, sectores, marca de salida de boxes |
| `stints` | `session_key=9566` (exploración: `&driver_number=1`) | Compuesto, `lap_start`, `lap_end`, `tyre_age_at_start` |
| `pit` | `session_key=9566` (exploración: `&driver_number=1`) | Vueltas de parada y `lane_duration` |
| `race_control` | `session_key=9566` | Safety car y banderas, para marcar vueltas neutralizadas |
| `weather` | `session_key=9566` | Lluvia y temperatura de pista |
| `drivers` | `session_key=9566` | Nombres y equipos de los 20 pilotos |

**Procesamiento:** la tabla de vueltas limpias se construyó cruzando `laps` con `stints`, `pit`, `race_control` y `drivers`, aplicando las 10 reglas de la sección 7. Las pendientes se estimaron de dos formas: (a) una recta por cada piloto y compuesto sobre sus vueltas limpias, reportando el valor del medio entre pilotos; (b) una sola recta sobre todas las vueltas del compuesto que incluye además las vueltas restantes de carrera como medida indirecta del combustible a bordo. La comparación entre umbrales se hizo corriendo el proceso completo dos veces, con 107 % y con 110 %.

**Fecha de consulta:** 25 de noviembre de 2026.

### CSV de soporte (en `salidas/`)

| Archivo | Contenido |
|---|---|
| `f1_hungaroring_2024_vueltas_107.csv` | **Tabla principal.** Las 1.356 vueltas, limpias y excluidas, cada una con compuesto, edad de neumático, piloto y el motivo de exclusión cuando aplica. Umbral 107 %. |
| `f1_hungaroring_2024_vueltas_110.csv` | La misma tabla con umbral 110 %, para auditar la comparación de la sección 4. |
| `f1_hungaroring_2024_degradacion_107.csv` | **Pendientes por piloto y compuesto**, umbral 107 %. Es el archivo para revisar los casos raros (el piloto con −0,25 en MEDIUM). |
| `f1_hungaroring_2024_degradacion_110.csv` | Pendientes por piloto y compuesto con umbral 110 %. |

### Limitaciones

1. **No es desgaste físico.** Es pérdida de ritmo asociada a la edad del neumático. El desgaste real no es público.
2. **Una sola carrera y un solo circuito.** No generaliza (ver sección 9).
3. **El SOFT no tiene línea base.** 34 vueltas, 3 pilotos, pendiente negativa implausible: no concluyente, sin recomendación de estrategia.
4. **No hay dato de tráfico.** OpenF1 no entrega "aire limpio o sucio" por vuelta. El filtro de 107 % saca lo más grueso, pero parte del ruido que queda es tráfico disfrazado de degradación. En un circuito donde no se adelanta, esto pesa más que en otros.
5. **`lane_duration` no es el tiempo total perdido** en una parada; es el tiempo en el pit lane. El contraste con el caso de Verstappen sugiere que en este circuito se parecen, pero está verificado en 1 de 40 paradas.
6. **La corrección por combustible es indirecta.** Usamos las vueltas que faltan como medida de la gasolina a bordo; no tenemos la masa real de combustible ni los modos de motor, y ambos afectan el tiempo de vuelta.
7. **Las edades extremas de neumático tienen muy pocos casos** (4 vueltas a edad 39 en HARD) y vienen de los carros que podían estirar el stint: están sesgadas hacia los rápidos en pista libre.
8. **Las vueltas totales (1.356) no son 70 × 20 = 1.400** por abandonos y vueltas no registradas; el porcentaje de limpias se calcula sobre lo efectivamente registrado, no sobre un ideal.
