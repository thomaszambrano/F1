# Muro de boxes — Imola 2024 (GP Emilia-Romagna)
## Auditoría de vueltas limpias y línea base de degradación

**Sesión:** Race · Imola, Italia · 2024-05-19 · `session_key = 9515` · 63 vueltas de carrera
**Fuente:** OpenF1 (plan gratuito) · **Fecha de consulta:** 2026-11-25

---

## 1. Resumen ejecutivo

De las **1.239 vueltas** que corrieron los 20 pilotos, **1.142 (92,2 %) sirven para medir degradación**. Es una cobertura alta: carrera seca (pista entre 38,6 °C y 46,0 °C), sin lluvia y con neutralización solo en las vueltas 1 y 2. Lo que más vueltas quita no es el ruido de pista sino las paradas: entradas y salidas de boxes se llevan 53 vueltas entre las dos.

La pérdida de ritmo por envejecimiento del neumático, **una vez descontado que el carro se aligera**, es de **0,057 s por vuelta en el medio** y **0,078 s por vuelta en el duro**. El blando queda **no concluyente** (11 vueltas, 2 pilotos). Son cifras bajas: en Imola, con esa degradación, a un neumático le tomaría **entre 28 y 33 vueltas de uso** acumular los 30,1 s que cuesta pasar por el pit lane. Traducción para el estratega: en esta carrera **parar no se pagó con el desgaste**, se paró porque el reglamento obliga a usar dos compuestos.

Advertencia que no se puede suavizar: **esto no es desgaste físico del caucho**. El desgaste real (goma perdida, temperatura interna, presión) no es público. Lo que medimos es **pérdida de ritmo asociada a la edad del neumático**, que es lo único estimable con datos abiertos.

---

## 2. Cifras clave

| Indicador | Valor |
|---|---|
| Vueltas totales (piloto × vuelta) | 1.239 |
| Vueltas limpias (umbral 1,07) | 1.142 — **92,2 %** |
| Vueltas limpias (umbral 1,10) | 1.144 — 92,3 % |
| Pilotos con al menos una vuelta limpia | 20 de 20 |
| Paradas en boxes registradas | 27 |
| Mediana de tiempo en pit lane (`lane_duration`) | 30,1 s (mín. 29,5 · máx. 38,4) |
| Lluvia | No |
| Temperatura de pista | 38,6 °C – 46,0 °C |
| Vueltas neutralizadas (SC / banderas) | 1 y 2 |

---

## 3. Cobertura: qué entra y qué se cae

| Motivo de exclusión | Vueltas | % del total |
|---|---|---|
| Salida de pits (`salida_de_pits`) | 27 | 2,2 % |
| Entrada a pits (`entrada_a_pits`) | 26 | 2,1 % |
| Neutralizada por SC o bandera | 20 | 1,6 % |
| Vuelta 1 (arrancada parada) | 19 | 1,5 % |
| Ritmo atípico (> 107 % del mejor propio) | 3 | 0,2 % |
| Sin tiempo registrado (`lap_duration` vacío) | 2 | 0,2 % |
| **Total excluidas** | **97** | **7,8 %** |
| **Limpias** | **1.142** | **92,2 %** |

**Vueltas limpias por compuesto**

| Compuesto | Vueltas limpias | Pilotos | Edad mín–máx | ¿Concluyente? |
|---|---|---|---|---|
| HARD | 680 | 19 | 1 – 53 | Sí |
| MEDIUM | 451 | 20 | 1 – 36 | Sí |
| SOFT | 11 | 2 | 1 – 6 | **No concluyente** (< 20 vueltas y < 3 pilotos) |

Ningún piloto quedó sin vueltas útiles. El reparto confirma la estrategia de la carrera: una sola parada, medio al arranque y duro hasta el final; el blando fue anecdótico.

---

## 4. Lo que hay que saber de la forma de los datos

Dos cosas verificadas con el piloto 1 (Verstappen) antes de construir nada, y que el pipeline de fase 1 debe replicar:

1. **`laps` NO trae el compuesto.** La vuelta 1 del piloto 1 devuelve `lap_duration`, sectores, velocidades y `is_pit_out_lap`, pero ningún campo de neumático. El compuesto sale de cruzar con **`stints`**, que da `compound`, `lap_start`, `lap_end` y `tyre_age_at_start`. Para el piloto 1: stint 1 MEDIUM vueltas 1–24, stint 2 HARD vueltas 25–63, ambos con `tyre_age_at_start = 0` (neumático nuevo). La edad de cada vuelta se calcula: `tyre_age_at_start + (lap_number − lap_start)`, sin sumar 1, para que la cifra coincida exactamente con el campo de la API: `tyre_age_at_start` ya cuenta las vueltas rodadas por ese juego (0 = juego nuevo).
2. **`lap_duration` puede venir vacío.** En esta sesión pasó en 2 vueltas, que quedaron excluidas con el motivo `sin_tiempo`. Si el pipeline no lo controla, esas filas entran como nulos o como ceros y envenenan la pendiente.

Tercera, de paso: en `pit`, el piloto 1 tiene una sola parada (vuelta 24) con `lane_duration = 30,4 s` y `stop_duration = null`. **`stop_duration` no se puede usar** como campo obligatorio porque viene vacío; el campo confiable es `lane_duration`.

---

## 5. Decisión de umbral: 1,07 vs 1,10

El umbral de ritmo descarta las vueltas más lentas que X veces el mejor tiempo del propio piloto, para sacar las vueltas en que el carro iba en tráfico, levantando o con un problema.

| Umbral | Vueltas limpias | Vueltas por "ritmo atípico" |
|---|---|---|
| 1,07 (107 %) | 1.142 | 3 |
| 1,10 (110 %) | 1.144 | 1 |

**Aflojar el umbral gana 2 vueltas sobre 1.239: 0,16 % más de datos.** No vale la pena: a cambio de nada se dejan entrar vueltas que están hasta 8 segundos por encima del mejor ritmo del piloto, que en Imola —circuito estrecho y de adelantamiento difícil— casi con seguridad son vueltas en tráfico, no vueltas lentas por neumático viejo. Si el modelo las aprende, va a atribuir al desgaste un tiempo que en realidad era un carro adelante.

**Me quedo con `umbral_ritmo = 1,07`.** Las dos cifras quedan escritas y los dos CSV quedan en disco para que el ingeniero de ML pueda rehacer la comparación sin volver a llamar la API.

---

## 6. Línea base de degradación

Unidad: **segundos de tiempo de vuelta que se pierden por cada vuelta adicional de edad del neumático**.

| Compuesto | Vueltas limpias | Pilotos | Pendiente mediana por piloto | Pendiente agrupada ajustada por combustible | Rango entre pilotos | Veredicto |
|---|---|---|---|---|---|---|
| MEDIUM | 451 | 20 | **0,044 s/vuelta** | **0,057 s/vuelta** | −0,076 a +0,153 | Concluyente |
| HARD | 680 | 19 | **0,009 s/vuelta** | **0,078 s/vuelta** | −0,022 a +0,080 | Concluyente, pero ver la nota de abajo |
| SOFT | 11 | 2 | −0,050 s/vuelta | −0,255 s/vuelta | −0,093 a −0,007 | **No concluyente — sin recomendación** |

### Por qué hay dos pendientes y en qué se diferencian

- **Pendiente mediana por piloto:** se le calcula a cada piloto, por separado, cuánto se le alarga la vuelta a medida que envejece su neumático, y se toma el valor del medio entre los 19–20 pilotos. Se hace así para que un carro rápido o uno lento no arrastren el resultado: se compara a cada piloto consigo mismo. Lo que **no** corrige es el combustible.
- **Pendiente agrupada ajustada por combustible:** junta a todos los pilotos y separa dos cosas que ocurren al mismo tiempo. El neumático envejece y hace perder tiempo; pero el carro quema combustible, se aligera y hace ganar tiempo. Los dos efectos van en sentidos contrarios y **el aligeramiento disfraza el desgaste**.

Eso explica el caso del duro, que es el hallazgo más importante del informe: **medido en crudo, el duro de Imola parece no degradarse (0,009 s/vuelta, prácticamente plano).** No es que no se degrade: es que el efecto del combustible en esos stints vale **0,064 s por cada vuelta de combustible que el carro todavía lleva encima**, y casi cancela el desgaste. Al separar los dos, el costo real del neumático viejo aparece: **0,078 s/vuelta**. Si el estratega mira solo los tiempos en bruto va a creer que el duro aguanta eternamente.

**Nota de cautela sobre el duro.** En esta carrera casi todos montaron el duro en el segundo y último stint. Eso significa que "neumático más viejo" y "carro más liviano" caminaron siempre de la mano, y cuando dos cosas se mueven siempre juntas, ningún cálculo puede decir con seguridad cuánto aportó cada una. El 0,078 s/vuelta del duro es la mejor estimación disponible, pero su incertidumbre es alta y no se puede reducir con una sola carrera. En el medio el problema es menor (el efecto combustible ahí fue de solo 0,014 s/vuelta) y las dos pendientes se parecen más: la banda razonable del medio es **0,04 – 0,06 s/vuelta**.

**Sobre el blando:** 11 vueltas, 2 pilotos, edades de 1 a 6. La pendiente sale negativa (el neumático "mejoraría" con el uso), lo cual es físicamente absurdo y solo refleja que son poquísimas vueltas, probablemente de empuje al final de la carrera y con el carro vacío. Queda marcado **no concluyente** y no se le emite recomendación de estrategia.

### Curva observada (mediana de tiempo por edad del neumático)

Es lo que vio el muro en vivo, sin ningún ajuste. Sirve como control de que las pendientes no son un artefacto:

- **MEDIUM:** 81,4 s con neumático nuevo → ~81,6 s a las 10 vueltas → ~82,2 s a las 20 → ~83,1 s a las 28. El quiebre se nota pasada la vuelta 24 de uso, pero ahí ya quedan 6–9 pilotos en la muestra.
- **HARD:** ~81,4 s nuevo → ~82,1 s a las 10 → ~81,9 s a las 20 → ~82,3 s a las 40. La curva es casi plana justamente por el efecto del combustible descrito arriba. Más allá de 40 vueltas de edad quedan 4–6 pilotos y los saltos (83,9 s en edad 43) son de muestra chica, no señal.

---

## 7. La cuenta del simulador: ¿a cuántas vueltas de degradación equivale una parada?

Una parada en boxes cuesta, en esta carrera, una **mediana de 30,1 s de tiempo en el pit lane** (`lane_duration`; mín. 29,5 · máx. 38,4). La pregunta del estratega es cuántas vueltas de neumático viejo hay que aguantar antes de que ese neumático le haya costado los mismos 30,1 s.

Como la pérdida se acumula vuelta a vuelta (la vuelta 1 del stint no pierde nada, la 2 pierde una pendiente, la 3 dos pendientes…), la cuenta no es dividir 30,1 por la pendiente sino sumar la pérdida de todo el stint:

| Compuesto | Pendiente usada | Vueltas de uso para acumular 30,1 s |
|---|---|---|
| MEDIUM | 0,057 (ajustada) | **≈ 33 vueltas** |
| MEDIUM | 0,044 (mediana por piloto) | ≈ 37 vueltas |
| HARD | 0,078 (ajustada) | **≈ 28 vueltas** |
| HARD | 0,009 (mediana en crudo) | ≈ 82 vueltas — más que la carrera entera |

**Lectura para el muro:** con 63 vueltas de carrera y un stint típico de 25 a 39 vueltas, el desgaste acumulado de un stint completo en Imola 2024 ronda los **17 s en el medio y los 25–30 s en el duro**, es decir, está **por debajo o apenas al nivel** de lo que cuesta una sola pasada por el pit lane. Por ritmo puro, parar no se paga. La parada de esta carrera fue del reglamento (dos compuestos obligatorios), no de la goma. En un circuito de degradación alta esta misma cuenta daría 12–15 vueltas y la decisión sería la contraria.

**Una salvedad que el simulador tiene que codificar bien:** los 30,1 s de `lane_duration` son el tiempo dentro del pit lane, **no** el tiempo que se pierde frente a un rival que no paró —porque parte de ese tramo igual había que recorrerlo en pista. El tiempo perdido neto es menor, pero **con los datos de OpenF1 no se puede aislar** sin meter un supuesto sobre cuánto tardaría ese tramo a velocidad de carrera. Por eso 30,1 s es un **techo**, y las "vueltas equivalentes" de la tabla son un **límite superior**: el número real de vueltas que paga una parada es menor.

---

## 8. Reglas de limpieza aplicadas

Una línea por filtro, para que la fase 1 lo codifique idéntico:

| Regla | Qué excluye | Por qué |
|---|---|---|
| `sin_tiempo` | Vueltas con `lap_duration` vacío | Sin tiempo de vuelta no hay nada que medir; si entran como nulo o cero, deforman la pendiente. |
| `vuelta_1_arrancada_parada` | La vuelta 1 de cada piloto | Se corre desde parado y con la parrilla apelotonada: su tiempo no dice nada del neumático. |
| `salida_de_pits` | Vuelta de salida de boxes | Arranca desde el pit lane y con neumático frío: es artificialmente lenta y no refleja la edad del caucho. |
| `entrada_a_pits` | Vuelta de entrada a boxes | Incluye el frenado y el tránsito por el pit lane: suma segundos que no son del neumático. |
| `neutralizada_sc_o_bandera` | Vueltas bajo safety car o bandera (aquí, 1 y 2) | A ritmo controlado el tiempo lo fija el coche de seguridad, no el desgaste. |
| `sin_compuesto_en_stints` | Vueltas que no caen dentro de ningún stint conocido | Sin compuesto la vuelta no se puede asignar a ninguna curva de degradación. |
| `ritmo_atipico` | Vueltas > 107 % del mejor tiempo del propio piloto | Saca vueltas en tráfico, levantando o con problema; el 107 % se compara contra el propio piloto para no castigar a los carros lentos. |
| Edad del neumático | `tyre_age_at_start + (lap_number − lap_start)` | Coincide con el campo de OpenF1, que ya viene en vueltas rodadas (0 = nuevo). Respeta los neumáticos usados (`tyre_age_at_start > 0`), que no arrancan en cero. La edad 0 nunca aparece en el análisis: la primera vuelta de cada stint sale de pits o es la vuelta 1 de la carrera, y las dos quedan excluidas, así que la edad mínima observada es 1 y el intercepto del modelo es extrapolación de una vuelta hacia atrás. |

---

## 9. Tres riesgos para el modelo de la fase 2

1. **Combustible y edad del neumático están pegados.** En una carrera de una sola parada, el neumático envejece exactamente mientras el carro se aligera. Si el modelo no recibe las vueltas restantes (o el combustible estimado) como variable propia, va a aprender la suma de los dos efectos y va a subestimar el desgaste —justo lo que pasó con el duro: 0,009 en crudo contra 0,078 real. Y aun recibiéndola, con una sola carrera no puede separarlas con confianza.
2. **El blando no existe en estos datos.** 11 vueltas y 2 pilotos. Si el modelo se entrena así, va a inventar un comportamiento del blando a partir de ruido (le sale pendiente negativa, o sea un neumático que mejora con el uso). O se excluye el blando del modelo, o se traen más carreras antes de modelarlo.
3. **Las edades altas tienen muy pocos carros.** En el duro, más allá de 40 vueltas de uso quedan 4 a 6 pilotos, y a 49 vueltas quedan 3. Son precisamente las edades donde el estratega más necesita una predicción —el final de un stint largo— y donde el modelo va a estar más ciego. Si se le pide extrapolar ahí, hay que mostrar la incertidumbre o negarse a responder.

**Bonus de riesgo operativo:** la mediana del pit lane es 30,1 s pero el máximo es 38,4 s. Esos 8 segundos de diferencia son paradas con problema. Si el simulador usa la mediana como valor fijo, está asumiendo que nunca se pega un neumático.

---

## 10. Cómo validar (para el ingeniero de ML)

**La validación va por carreras completas, nunca mezclando vueltas de la misma carrera entre entrenamiento y prueba.** Si se parten las 1.142 vueltas al azar, el modelo va a ver en entrenamiento la vuelta 20 de Verstappen y en prueba su vuelta 21 —prácticamente el mismo dato, mismo carro, misma pista, misma temperatura— y el resultado va a verse excelente sin que el modelo haya aprendido nada transferible. La prueba honesta es: entrenar con un conjunto de carreras y predecir una carrera que no vio nunca. Con una sola carrera disponible, hoy no hay validación posible: lo que hay es una **línea base descriptiva**, y es la cifra que el modelo tiene que superar.

**Línea base a superar:** predecir el tiempo de vuelta como *(ritmo base del piloto) + pendiente × edad del neumático*, con pendiente 0,057 en medio y 0,078 en duro. Un modelo que no le gane a eso no está aportando.

---

## 11. Una carrera no es evidencia: qué falta

Imola 2024 es un caso favorable (seco, una parada, casi sin safety car) y por eso mismo poco informativo. Para que esta línea base sirva de verdad faltan:

- **El compuesto blando, completo.** Aquí no existe. Se necesitan carreras donde el blando haya hecho stints largos (Mónaco, Singapur, Las Vegas) o, en su defecto, clasificaciones y prácticas largas, aceptando que no son condiciones de carrera.
- **Circuitos de degradación alta.** Imola dio 0,057–0,078 s/vuelta, que es muy poco. Hacen falta Barcelona, Silverstone, Suzuka, Zandvoort y sobre todo las carreras calientes (Bahréin, Qatar, Hungría) para cubrir el rango real de desgaste. Un modelo entrenado solo con Imola va a decirle al estratega que nunca hay que parar.
- **Carreras de dos y tres paradas.** Son las que rompen la coincidencia entre neumático viejo y carro liviano, porque el mismo compuesto aparece con mucho y con poco combustible. Sin ellas el problema del punto 1 no se resuelve con ningún truco de modelado.
- **Variación de temperatura de pista.** Aquí todo pasó entre 38,6 °C y 46,0 °C. La temperatura manda en el desgaste y con un rango de 7 grados no se puede aprender su efecto.
- **Al menos una carrera con lluvia o pista mixta**, para saber cómo se comporta el pipeline cuando los compuestos de lluvia entran en juego (y para decidir si simplemente se excluyen).

Regla práctica: no entregar recomendaciones de estrategia por compuesto hasta tener **mínimo 5 a 8 carreras secas de circuitos distintos** y, por compuesto, **20+ vueltas limpias y 3+ pilotos en cada carrera**.

---

## Fuente y metodología

**Fuente:** API pública **OpenF1** — https://openf1.org/docs/ (plan gratuito: histórico desde 2023, 3 peticiones/segundo y 30/minuto).

**Sesión analizada:** `session_key = 9515` — Race, Imola, Italia, 2024-05-19, 63 vueltas.

**Endpoints y filtros usados:**

| Endpoint | Filtros | Para qué |
|---|---|---|
| `sessions` | `year=2024`, `circuit_short_name=Imola`, `session_name=Race` | Confirmar `session_key`, circuito y fecha |
| `laps` | `session_key=9515&driver_number=1&lap_number<=3` | Inspección de forma: comprobar que no trae compuesto y que `lap_duration` existe/puede faltar |
| `stints` | `session_key=9515&driver_number=1` | Inspección de forma: `compound`, `lap_start`, `lap_end`, `tyre_age_at_start` |
| `pit` | `session_key=9515&driver_number=1` | Inspección de forma: `lane_duration`, `stop_duration` (vacío) |
| `laps` + `stints` + `pit` + `race_control` + `weather` + `drivers` | `session_key=9515` (sesión completa) | Tabla de vueltas limpias y auditoría |

**Procedimiento:** se cruzaron `laps` con `stints` (compuesto y edad del neumático), con `pit` (entradas y salidas de boxes), con `race_control` (safety car y banderas) y con `drivers`; se marcó cada vuelta como limpia o excluida con su motivo según las reglas de la sección 8; se corrió la misma construcción con `umbral_ritmo` 1,07 y 1,10 para comparar; y sobre las vueltas limpias a 1,07 se estimó, por compuesto, la pendiente de cada piloto (mediana entre pilotos) y una pendiente agrupada que incluye las vueltas restantes como aproximación al combustible a bordo. Mínimo 5 vueltas por piloto y compuesto para estimarle pendiente.

**Fecha de consulta:** 2026-11-25.

**Limitaciones:**
- **No se mide desgaste físico.** Se mide pérdida de ritmo asociada a la edad del neumático. El desgaste real (goma remanente, temperatura y presión internas) no es público.
- Una sola carrera y un solo circuito. **No generaliza** a otros trazados ni a otras condiciones de temperatura.
- El compuesto blando (11 vueltas, 2 pilotos) queda **no concluyente** y sin recomendación, por regla.
- En el duro, edad del neumático y combustible a bordo van casi siempre juntos, así que sus efectos **no se pueden separar con confianza** en esta sesión.
- `lane_duration` es tiempo en pit lane, **no** tiempo neto perdido frente a quien no paró; es un techo, y el dato para calcular el neto no está en la API.
- `stop_duration` viene vacío en esta sesión; no se usó.
- Las medianas por edad de neumático más allá de ~40 vueltas se apoyan en 3 a 6 pilotos: son indicativas, no firmes.
- El umbral de ritmo (107 % del mejor tiempo propio) es una decisión de criterio, no un valor medido: saca tráfico, pero también puede sacar alguna vuelta legítimamente lenta por neumático muy gastado.

**Archivos de soporte:**
- `salidas/f1_imola_2024_vueltas_107.csv` — todas las 1.239 vueltas con compuesto, edad del neumático, marca de limpia/excluida y motivo de exclusión (umbral 1,07, **el dataset elegido**).
- `salidas/f1_imola_2024_vueltas_110.csv` — la misma construcción con umbral 1,10, para reproducir la comparación de la sección 5.
- `salidas/f1_imola_2024_degradacion.csv` — pendiente de degradación de cada piloto con cada compuesto (insumo de la tabla de la sección 6).
