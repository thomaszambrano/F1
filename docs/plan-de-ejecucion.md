# Plan de ejecución — Pit Wall de estrategia de F1

> Escrito el 26 de noviembre de 2026. Reemplaza la sección "Qué sigue" de `CLAUDE.md`,
> que queda como contexto histórico. Cuando una etapa termine, actualizar **los dos**
> archivos.

## Por qué este plan y no el anterior

El plan original (`docs/proyecto-pitwall-f1.md`) tiene 5 fases por disciplina: datos, ML,
simulador, dashboard, extras. Sigue siendo válido como mapa del producto. Lo que cambió es
que aparecieron dos cosas que no estaban:

1. **Un hallazgo de revisión del código**: la cifra de titular (0,078 s/vuelta en el duro)
   sale de una regresión sin efecto por piloto y que mezcla stints. Puede estar inflada por
   composición de pilotos, no por degradación. Todo lo que viene después se apoya en ese
   número.
2. **Una decisión de infraestructura**: usar el ecosistema de IBM (BeeAI, Granite, Code
   Engine, y vLLM vía Red Hat) con un modelo abierto en un servidor remoto, en vez de
   depender solo de la sesión del CLI de Claude.

Este plan ordena las dos cosas en un solo camino y dice qué bloquea a qué.

## Estado real al 1 de diciembre de 2026

| Pieza | Estado |
|---|---|
| Servidor MCP `datos_f1.py`, 8 herramientas | Funciona |
| Agente con Claude Agent SDK | Funciona, 2 corridas completas |
| Imola 2024 y Hungaroring 2024 | Auditadas; informes en `salidas/` con las cifras viejas, a regenerar |
| Tabla de vueltas limpias | **Tres temporadas (etapa 6c): 2024, 2025 y 2026 completas en `salidas/`** |
| Filtro de vueltas lentas | **Cambiado con evidencia (etapa 8b): mediana del propio stint + 1 %, en vez del 107 % del mejor propio** |
| Caché | **Redis en RAM (etapa 6): sobrevive entre corridas, no toca disco** |
| Estimador de degradación | **Arreglado (etapa 1): efectos fijos por piloto, error estándar, control por stint** |
| Degradación con varias carreras | **Existe (etapa 6b): efecto fijo por carrera y piloto, error agrupado por stint, veredicto de validación propio** |
| Costo neto de parada | **Existe (etapa 7): 1.497 paradas medidas en 71 carreras; 22,85 s de mediana, por circuito de 19,1 a 28,2 s** |
| Contexto de tráfico | **Existe (etapa 7): gap al carro de adelante en la vuelta previa, la de salida y la de calentamiento, opcional porque cuesta 25.000 filas por carrera** |
| Validación entre carreras | **Existe (14 dic 2026): 68 carreras dejadas afuera una por una en `validar_por_carreras`** |
| Tablero público | **Existe (etapa 9): `web/`, Next.js con export estático; los JSON salen de los CSV y una visita no le cuesta un request a OpenF1** |
| Set de evaluación del agente | No existe |
| Integración continua | **Existe (14 dic 2026): 176 pruebas, `ruff` y vigilancia de secretos en `.github/workflows/ci.yml`** |
| Servidor propio para el agente (etapa 0) | **Medido el 12 dic 2026: no alcanza.** Prefill a 34 tok/s en `E5.Flex` de 1 OCPU; el umbral pedía 20k tokens en 60 s y dio 597 s. La misión completa se va a Modal |
| Fases 2 a 5 | Nada escrito |

## Cómo se versiona esto: una rama por etapa

Desde el 9 de diciembre de 2026, **cada etapa vive en su propia rama** y `main` queda como
estaba. La idea es que el historial se lea por etapas del plan, no por días de trabajo, y que
el diff de una etapa se pueda revisar sin el ruido de las otras.

| Rama | Etapa | Qué trae |
|---|---|---|
| `main` | — | El commit inicial. Sin tocar. |
| `etapa-1-estimador-efectos-fijos` | 1 (Pista A) | El estimador con efectos fijos por piloto, error estándar, el control por stint, y las cifras revisadas en `CLAUDE.md` y `README.md`. |
| `etapa-0-granite-oracle` | 0 (Pista B) | `scripts/` (compose de Ollama y `medir_ollama.py`) y el paso a paso de Oracle. Apilada sobre la de etapa 1. |
| `etapa-6-temporada-y-cache` | 6 (Pista A) | `cache.py` (Redis en RAM), el limitador de 3/s y 30/min, `construir_temporada` y la temporada 2024. Apilada sobre la de etapa 0. |

**Por qué la de etapa 6 también está apilada, aunque el plan la declaraba independiente:** la
etapa 0 está en curso y sus archivos (`scripts/docker-compose.granite.yml` y el paso a paso de
Oracle) tienen que seguir en la carpeta de trabajo mientras se monta la instancia. Sacar la
etapa 6 de `main` los habría hecho desaparecer del checkout a mitad de ese trabajo. El código
de la etapa 6 no depende de la 0 ni de la 1: si alguna vez hay que aislarla, su diff contra
`etapa-0-granite-oracle` es exactamente la etapa 6.

**Por qué la de etapa 0 está apilada y no sale de `main`:** este archivo lo tocan las dos
etapas. Sacarlas las dos de `main` obligaría a duplicarlo o a perder las ediciones de una.
Apilando, la versión del 26 de noviembre queda en la rama de etapa 1 y los enlaces y límites
verificados el 9 de diciembre en la de etapa 0, cada cosa en la etapa que la produjo. El costo
es que el diff de `etapa-0-granite-oracle` contra `main` incluye la etapa 1; si solo interesa
lo de etapa 0, comparar contra `etapa-1-estimador-efectos-fijos`.

**Regla de aquí en adelante:** rama nueva por etapa, nombrada `etapa-N-<tema>`, y si depende de
otra etapa, se apila sobre ella en vez de salir de `main`. Las etapas independientes —la 6 y la
7 lo son— sí salen de `main`.

## Las dos pistas y la única dependencia entre ellas

**Pista A — datos y modelos.** Es la sustancia del proyecto: qué tan buenas son las cifras.

**Pista B — agentes e IBM.** Es la infraestructura: quién produce esas cifras y a qué costo.

Se pueden trabajar en paralelo, con **una sola dependencia dura**:

> El set de evaluación del agente (etapa 2) compara runtimes contra respuestas conocidas.
> Si se construye antes de arreglar el estimador (etapa 1), las "respuestas conocidas"
> quedan congeladas sobre números que van a cambiar, y hay que rehacerlo.
> **La etapa 1 va antes de la 2. No negociable.**
>
> **Dependencia liberada el 1 dic 2026:** la etapa 1 quedó terminada y las cifras nuevas están verificadas. La etapa 2 ya puede congelar respuestas conocidas, con una salvedad: en Imola el duro **no tiene** degradación pura estimable, así que una pregunta de evaluación sobre esa cifra tiene como respuesta correcta *"no es estimable con esta carrera"*, no un número. Es justo el tipo de caso que distingue un runtime que respeta los límites de los datos de uno que inventa.

---

## Etapa 0 — Medir el servidor de Oracle

**Cuándo:** hoy. **Dura:** una hora, casi toda de registro. **Bloquea:** la etapa 5.

Es independiente de todo lo demás y arranca primero porque el registro en Oracle tiene
fricción (región base sin capacidad ARM, retención de un dólar en la tarjeta) y porque su
resultado decide la arquitectura.

> **Paso a paso detallado:** [`etapa-0-oracle-paso-a-paso.md`](etapa-0-oracle-paso-a-paso.md)
> (9 dic 2026). Incluye los dos tropiezos previsibles —«Out of host capacity» y el rechazo de
> registro— y por qué el puerto 11434 no se abre nunca en el firewall.

- [x] Cuenta en Oracle Cloud, región base con soporte de Ampere A1, capacidad on-demand.
- [x] **Instancia creada el 12 dic 2026, AMD y no ARM, y más chica de lo pedido:** se pidió
      `VM.Standard.E5.Flex` con 2 OCPU, 16 GB y Ubuntu 24.04; la metadata de la instancia
      (`169.254.169.254/opc/v2/instance/`) reporta **1 OCPU, 12 GB y Ubuntu 20.04.6**, CPU
      `AMD EPYC 9J14` = 1 núcleo Zen 4 con SMT, AVX-512 completo, sin swap, en `us-ashburn-1`
      AD-1. **No es Always Free** —la única x86 que lo es son los `E2.1.Micro` de 1 GB— así que
      la paga el crédito de prueba y se acaba con los 30 días (≈US$0,071/hora ≈ US$51/mes con
      esta configuración, si se pasa a Pay As You Go). Con 1 OCPU se cae el argumento de
      falsación que tenía escrito el plan: la AMD ya no es la máquina rápida de las dos. Lo
      salva el margen del resultado, no el razonamiento. Ver la guía paso a paso.
- [ ] VM `VM.Standard.A1.Flex` dentro del límite Always Free vigente: **2 OCPU y 12 GB**
      (el 4/24 que repiten las guías se redujo en 2026). **Confirmado el 9 dic 2026** contra
      varias fuentes: el tope son 1.500 OCPU-hora y 9.000 GB-hora al mes. La página oficial de
      Oracle todavía mostraba la cifra vieja, así que **manda lo que diga la consola**.
- [x] Ollama con la configuración de `scripts/docker-compose.granite.yml` (ojo:
      `KEEP_ALIVE` alto, **no** `0`). Levantado el 12 dic 2026 sobre Docker CE 28.1.1 +
      compose v2.35.1 del repo oficial, porque `docker-compose-v2` no existe en focal.
      Ollama 0.40.22, puerto solo en `127.0.0.1`.
- [x] `ibm/granite4:tiny-h` descargado (7B totales, 1B activos, híbrido Mamba-2).
      **Confirmado el 9 dic 2026:** el tag existe, 4,2 GB de descarga y 6,94 B de parámetros,
      así que cabe en 12 GB con margen para el contexto de 32k. Si el `pull` falla, el
      respaldo es `ibm/granite4:micro-h` (3,19 B, 1,9 GB).
- [x] `scripts/medir_ollama.py` ejecutado y su salida pegada aquí abajo.

**Resultado de la medición (12 dic 2026, `E5.Flex` 1 OCPU / 12 GB, `ibm/granite4:tiny-h`):**

| Medición | Valor |
|---|---|
| Generación (prompt corto) | **21,0 tok/s** — pasa el umbral de 10 |
| Prefill en frío, 16.386 tokens | **489,0 s** → **33,5 tok/s** |
| Prefill con el mismo prefijo, otra pregunta | **480,6 s** → 34,1 tok/s |
| Caché de prefijo | **NO funciona**: 480,6 s contra 489,0 s en frío, 1,7 % de ahorro |
| Carga del modelo en RAM | 19,9 s (una sola vez, con `KEEP_ALIVE=30m`) |
| Extrapolación al umbral | 20k tokens de prefill en **597 s** |

```
  Umbral fijado antes de medir: prefill de 20k tokens en menos de 60 s
  Medido: 20k tokens en 597 s  ->  NO PASA
```

**Veredicto: NO PASA, por un factor de ~10.** No es un resultado de frontera, y por eso la
conclusión sí se extiende más allá de esta máquina concreta: la ARM Always Free tiene el doble
de núcleos físicos pero no tiene AVX-512, así que en el mejor de los casos optimista duplicaría
el prefill y seguiría a 5× del umbral. Subir esta misma instancia a los 2 OCPU que se habían
pedido tampoco alcanza: ~300 s contra los 60 s de la regla. **Se cierra la etapa con la rama
«Oracle queda solo para tareas de un turno; la misión completa se va a Modal (etapa 5)».** No
hace falta perseguir capacidad de A1 ni re-medir con 2 OCPU.

Tres cosas que la medición enseñó y que no estaban en la hipótesis:

1. **El cuello de botella es el prefill, no la generación.** Generar va a 21 tok/s, que es
   usable. Leer la entrada va a 34 tok/s, y el agente lee mucho más de lo que escribe. Confirma
   la premisa con la que se diseñó `medir_ollama.py`: medir tok/s de generación —el número que
   publica todo el mundo— habría dado un «sí» falso.
2. **La caché de prefijo no sobrevivió entre peticiones**, que era la variable señalada como la
   más pesada. Con el mismo prefijo de 16.386 tokens y solo la pregunta final distinta, el
   segundo prefill costó lo mismo que el primero. La causa más probable es que `tiny-h` es
   **híbrido Mamba-2**: el estado recurrente no se puede rebobinar a un prefijo como sí se
   rebobina una caché de KV, así que cambiar el final obliga a reconstruirlo entero. **Es una
   hipótesis, no está verificada**: faltaría repetir con un modelo denso del mismo tamaño para
   separar «es el modelo» de «es el servidor». Importa para la etapa 5, al elegir modelo para
   la GPU, no para cerrar esta.
3. **Sin caché, el costo crece al cuadrado.** La misión de 10 turnos del script pasa de 52 min
   (con caché) a 276 min (sin caché). Aun si Oracle fuera 10 veces más rápida, un agente que
   reprocesa toda la conversación en cada turno es inviable: el problema no sería la máquina.

Lo medido vale para `granite4:tiny-h` en esta instancia. No dice nada sobre modelos más chicos
(`micro-h`, 1,9 GB) para tareas de un turno, que siguen siendo una opción razonable en Oracle.

**Regla de decisión, fijada antes de medir:**

| Si | Entonces |
|---|---|
| Prefill de 20k tokens < 60 s **y** generación > 10 tok/s | El nivel mecánico vive gratis en Oracle. Sigue la etapa 3 contra Oracle. |
| Prefill de varios minutos | Oracle queda solo para tareas de un turno. La misión completa se va a Modal (etapa 5). |

La caché de prefijo es la variable que más pesa: si sobrevive entre turnos, cada llamada
solo paga los tokens nuevos; si no, cada turno reprocesa la conversación entera. El script
mide las dos cosas por separado.

---

## Etapa 1 — Arreglar el estimador de degradación ✅ TERMINADA (1 dic 2026)

**Pista A. Desbloquea:** la etapa 2 y todo lo que use la cifra de degradación.

Los tres defectos de `degradacion_por_compuesto`, y en qué quedó cada uno:

- [x] **1.1 Efecto por piloto.** Resuelto con **efectos fijos por piloto resueltos por centrado
      dentro del piloto** (teorema de Frisch-Waugh-Lovell): restarle a cada vuelta la media de su
      propio piloto da exactamente la misma pendiente que 20 variables dummy, sin construir las
      20 columnas, sin trampa de la dummy y mejor condicionado. Los interceptos se recuperan
      después con `α_p = ȳ_p − b1·x̄₁_p − b2·x̄₂_p`, y son el `ritmo_base_neumatico_nuevo` que
      necesita la fase 2.
- [x] **1.2 Agrupar por stint.** El arreglo que decía este plan —"ajustar por stint y después
      combinar"— es **imposible junto con el término de combustible**, y la demostración es de
      una línea: dentro de un stint, `edad_neumatico + vueltas_restantes` es constante
      (`tyre_age_at_start − lap_start + ultima_vuelta`), así que efectos fijos por stint más
      combustible es un sistema singular **siempre**. Los efectos fijos por piloto resuelven el
      diente de sierra igual, porque preservan la variación entre stints, que es justamente la
      que identifica el combustible. El ajuste por stint se quedó como **control interno**
      (`diagnostico_por_stint`, sin el término de combustible): si su pendiente cuadra con
      `pura − combustible`, la estructura del modelo oficial es consistente. Cuadró en los cuatro
      compuestos identificados (0,034 vs 0,033 · 0,033 vs 0,032 · 0,019 vs 0,019 · −0,270 vs
      −0,270).
      *Dato que este plan subestimaba:* el defecto pesaba 7 % de las vueltas limpias en Imola
      pero **63 % en Hungaroring** (16 de 43 pares piloto-compuesto con 2+ stints), concentrado
      en el duro, que es el compuesto de la cifra titular.
- [x] **1.3 Sesgo del filtro de vueltas lentas.** Medido, y la sospecha **queda refutada** en
      estas dos carreras: el filtro bota 3 vueltas en Imola (0,3 %) y 16 en Hungaroring (1,3 %), y
      en Hungaroring las botadas tienen edad mediana 4,5 contra 12 de las limpias, o sea son **más
      jóvenes** que las limpias, no neumáticos acabados. El filtro se queda igual. Cada corrida
      pasó a reportar `sesgo_ritmo_atipico` de modo que la preocupación se vuelva a chequear sola
      en cada circuito nuevo.
      *Esto se volvió a abrir en la etapa 8b*, porque el filtro nuevo bota diez veces más vueltas
      (114 en Imola, 146 en Hungaroring) y la cifra de arriba ya no aplica. La nueva medición está
      en la etapa 8b: lo que importa no es la edad cruda de las botadas sino dónde caen dentro de
      su propio stint, y caen parejo. El campo pasó a llamarse `sesgo_lentas_para_su_stint`.
- [x] **Extra: error estándar y R².** `SE(b1) = √(σ²·(X'X)⁻¹₁₁)` con `σ² = SSR/(n−k−efectos
      fijos)`, aritmética pura, sin dependencias nuevas. Cada cifra sale con su intervalo del
      95 %, y `concluyente` ahora exige que la cifra se distinga del cero. **Limitación
      declarada en la herramienta:** las vueltas de un mismo stint están correlacionadas, así que
      el error real es mayor que el reportado; el error agrupado por stint llega con la etapa 2.
- [x] **Extra: `edad_neumatico` se queda sin `+1`.** Verificado contra la API: `tyre_age_at_start`
      es 0-indexado (48/60 stints en 0 en Hungaroring, 38/47 en Imola; valores de 1, 2, 3, 8 y 14
      en juegos usados, incluido un 14 seguido de un 8 que prueba que cuenta vueltas reales y no
      un índice). Como **toda** primera vuelta de stint queda excluida (60/60 y 47/47 son salida
      de pits o vuelta 1), la edad 0 nunca sobrevive al filtrado: la elección del `+1` **no mueve
      ninguna pendiente ni cambia ninguna fila**. Se deja igual al campo de OpenF1 por
      trazabilidad. El informe de Imola, que documentaba un `+1` que el código no aplicaba, quedó
      corregido.

### Resultado: la réplica del 0,078 era falsa

| | Imola (`9515`) | Hungaroring (`9566`) |
|---|---|---|
| HARD, modelo viejo | 0,078 | 0,078 |
| HARD, degradación pura | **no estimable** | **0,074** ± 0,004 |
| HARD, pendiente neta | **0,015** ± 0,002 | **0,028** ± 0,003 |
| MEDIUM, pura (viejo) | 0,070 ± 0,005 (0,057) | 0,061 ± 0,006 (0,076) |
| Combustible | 0,037 s/vuelta restante | 0,042 |
| Vueltas que paga una parada | ≈29 medio (antes ≈33) | ≈24 duro · ≈27 medio (antes ≈24) |

En Hungaroring la cifra sobrevive: 0,074 pura, con un sesgo de composición de apenas 0,005.
En Imola **no es estimable**, porque los 19 stints de duro son 19 pilotos con un stint cada uno:
el intercepto por piloto equivale al intercepto por stint y separar neumático de combustible es
matemáticamente imposible. El modelo viejo la "resolvió" apoyándose en las diferencias de
velocidad entre pilotos —le cargó 0,078 al neumático y 0,064 al combustible, casi el doble del
efecto físico— cuando lo único medible es una neta de 0,015. **La neta es lo que no se movió:
0,014 con el modelo viejo, 0,015 con el nuevo.**

Comparando netas, que es lo único que existe en ambas carreras: el duro pierde **0,015 s/vuelta
en Imola y 0,028 en Hungaroring**, factor de casi 2. La sospecha que anotaba este plan era
correcta en la dirección (el Hungaroring degrada más que Imola) y el "artefacto del ajuste" era
peor de lo previsto: no es que la cifra estuviera sesgada, es que en Imola **nunca fue
estimable**.

**Pendiente de esta etapa:** volver a correr el agente completo en las dos carreras (≈US$1,5)
de modo que se regeneren informes consistentes con las cifras nuevas. Las cifras ya están
verificadas en modo prueba, gratis; la corrida del agente es solo por los entregables de
`salidas/`.

**Hereda la etapa 2:** error estándar agrupado por stint, y el efecto del combustible estimado
con todas las carreras juntas, que es lo que permitiría recuperar la degradación pura de Imola
imponiendo un coeficiente identificado fuera de esa carrera.

---

## Etapa 2 — Set de evaluación del agente

**Pista B. Depende de:** la etapa 1. **Bloquea:** cualquier afirmación de "este runtime es
mejor".

- [ ] 3 misiones con respuesta conocida, derivadas de las corridas ya auditadas.
- [ ] Métricas por corrida: turnos, tokens, costo, duración, y **fidelidad**: ¿cada número
      del informe aparece en el CSV de soporte?
- [ ] Un script que corra las 3 misiones contra un runtime y escriba una tabla comparable.

**Para qué sirve de verdad:** no solo para evaluar cambios de prompt, como decía
`CLAUDE.md`. Es el instrumento que permite comparar **Claude contra Granite con las mismas
herramientas y el mismo criterio**. Sin esto, la comparación es anecdótica.

---

## Etapa 3 — Portar el agente a BeeAI

**Pista B. Depende de:** nada de infraestructura. Se puede hacer hoy.

El Claude Agent SDK no se puede apuntar a Granite: `hay_credenciales()` acepta Anthropic,
Bedrock, Vertex y Foundry, y no hay `base_url`. Usar un modelo abierto significa un segundo
runtime, no un ajuste de configuración.

La buena noticia: **`datos_f1.py` es MCP, y MCP es estándar.** BeeAI es nativo de MCP, así
que las 5 herramientas se montan sin tocar una línea. Lo único que se reescribe es el bucle
del agente, unas 100 líneas.

- [ ] `agente_beeai.py` al lado de `agente.py`, sin borrar nada.
- [ ] Montar `datos_f1.py` por MCP. Verificar que las 5 herramientas aparezcan.
- [ ] Primer backend: **GitHub Models**, que es gratis, compatible con OpenAI y no necesita
      servidor. Sirve para validar el port antes de que exista infraestructura.
- [ ] El system prompt de `agente.py` se reusa tal cual. Si hay que cambiarlo mucho para que
      un modelo abierto lo siga, eso es un hallazgo y va al informe.

**Riesgo conocido:** los límites de tokens por petición de GitHub Models son restrictivos, y
los resultados de tus herramientas llegan a 40.000 caracteres (unos 10.000 tokens). Si
choca, bajar `MAX_CARACTERES` para esta prueba o pasar directo a Oracle.

---

## Etapa 4 — BeeAI contra Granite en Oracle ❌ CANCELADA (12 dic 2026)

**Depende de:** etapas 0 (que haya pasado), 2 y 3.

> **La etapa 0 no pasó**, así que esta etapa se queda sin premisa: no tiene sentido medir a
> Granite tiny contra Claude en un servidor donde el prefill tarda 597 s por cada 20k tokens.
> La comparación que esta etapa quería hacer —qué puede y qué no puede un modelo abierto con
> estas herramientas— **no se cancela, se muda a la etapa 5**, sobre GPU. Lo que sigue abajo
> queda como registro de lo que se iba a hacer y por qué.

- [ ] Túnel SSH desde el Mac al puerto 11434 del servidor. **Nunca** exponer 11434 abierto:
      Ollama no tiene autenticación y una IP pública es alguien más usando tu servidor.
- [ ] Correr el set de evaluación contra Granite tiny.
- [ ] Tabla comparativa contra Claude: turnos, tokens, costo, fidelidad.

**Entregable:** la primera cifra honesta de qué puede y qué no puede un modelo de 7B con
estas herramientas.

**Expectativa, para no decepcionarse:** la misión tiene 6 pasos, 5 herramientas y decisiones
de juicio ("la decisión es tuya, pero quedan escritas las dos cifras"). Un 7B va a fallar
ahí. Eso no es un fracaso del plan, es el resultado que el experimento mide. Lo que sí debería
hacer bien: ubicar la sesión, inspeccionar un endpoint, correr la tabla con dos umbrales,
redactar la sección de reglas de limpieza, y el subagente verificador.

---

## Etapa 5 — Modal con vLLM y Granite small

**Condicional cumplido el 12 dic 2026: la etapa 0 dijo que no alcanza.** Esta etapa deja de
ser un plan de contingencia y pasa a ser **el único camino para correr un modelo abierto en
este proyecto**. Hereda de la etapa 4 cancelada la tabla comparativa contra Claude.

Dos cosas que la medición de la etapa 0 le deja de tarea:

- **Verificar la caché de prefijo antes de confiar en ningún costo.** En Oracle no sobrevivió
  entre peticiones, y la hipótesis es que la causa es el híbrido Mamba-2 y no el servidor.
  vLLM tiene *prefix caching* explícito (`--enable-prefix-caching`): hay que comprobar que
  funcione con el modelo elegido, porque sin ella el costo de una conversación crece al
  cuadrado y eso no lo arregla una GPU más grande.
- **Medir el prefill, no la generación.** Es la lección cara de la etapa 0: los tok/s de
  generación habrían dado un «sí» falso. `scripts/medir_ollama.py` se reusa casi entero: lo
  que hay que cambiarle es el endpoint, porque habla el API de Ollama (`/api/generate`) y vLLM
  expone el de OpenAI (`/v1/completions`), con los tiempos en otros campos de la respuesta.
  Son unas 20 líneas.

- [ ] Modal con `granite-4-h-small` (32B totales, 9B activos, Q4 ≈ 18 GB, contexto de
      131.072). Entra en una GPU de 24 GB con margen.
- [ ] Servir con **vLLM**, no con Ollama. Es el motor de producción y es el núcleo abierto
      del stack de inferencia de IBM vía Red Hat.
- [ ] Repetir el set de evaluación.

**Por qué Modal y no una GPU dedicada:** da unos 30 dólares de crédito gratis **al mes**,
cobra por segundo y escala a cero. El patrón de uso es por rachas: el agente corre una
carrera, gasta minutos de GPU y se apaga. Una GPU dedicada cobra el tiempo inactivo, que es
lo que mata el presupuesto.

**Alternativa para el bloque grande:** Lightning AI da a estudiantes verificados una
concesión única de hasta 80 horas de GPU. Al ser de una sola vez, úsala para las corridas
finales que van al artículo, no para desarrollar.

---

## Etapa 6 — Temporada completa y caché en RAM ✅ TERMINADA (10 dic 2026)

**Pista A. Era el entregable literal de la fase 1**, que pide una temporada, no una carrera.
**Habilita** la etapa 8 y la degradación multicarrera.

- [x] `construir_temporada(year, tipo?, exceso_de_ritmo?, max_carreras?, desde?, csv_por_carrera?)`.
      Le aplica a cada carrera el mismo cruce y las mismas 7 exclusiones de `tabla_vueltas`, y
      escribe **un CSV con la temporada entera** —con `year`, `circuito` y `fecha` en cada fila,
      que es lo que habilita el efecto fijo por carrera— más un CSV índice de una fila por
      carrera.
- [x] **Caché en Redis, solo en RAM**, no en SQLite en disco: decisión cambiada respecto a lo
      que decía este plan, a pedido explícito de no guardar nada en disco. `cache.py` +
      `scripts/docker-compose.redis.yml` (`--save "" --appendonly no`, sin volumen, puerto atado
      a `127.0.0.1`). JSON con gzip por encima de 8 KB: **la temporada 2024 completa ocupa
      2,64 MB de RAM** en 169 llaves. `uv run cache.py estado` reporta si Redis está escribiendo
      en disco, porque por defecto sí lo hace y conviene poder verificar que quedó apagado.
- [x] Carga incremental: la caché no vence para datos de carreras pasadas (una vuelta de 2024 no
      cambia nunca) y vence a las 24 h para `sessions`/`meetings`, que sí crecen en una temporada
      en curso.
- [x] Degradación elegante: si Redis no está levantado, el servidor MCP avisa una vez por stderr
      y sigue con la caché en memoria del proceso. Ninguna herramienta falla por falta de caché.
- [x] `Limitador` de peticiones, que no existía.

### Lo que la temporada 2024 enseñó

| | |
|---|---|
| Carreras | 24 de 24, ninguna saltada |
| Vueltas | 26.629 totales · **18.293 limpias (68,7 %)** tras el refiltrado de la etapa 8b (eran 19.438 con el 107 %) |
| CSV | 3,1 MB (`f1_temporada_2024_Race_vueltas.csv`) + índice de 3,2 KB |
| Primera corrida | ~7 min (169 peticiones) · **Segunda: 0,8 s y 0 peticiones** |

Imola da 1.239/1.142 (92,2 %) y Hungaroring 1.356/1.204 (88,8 %): **idéntico** a lo auditado a
mano en noviembre, así que la herramienta de temporada no cambió la de carrera.

**Hallazgo 1 — el tope de OpenF1 muerde antes de 30/minuto.** Con el limitador en exactamente
30/minuto, la primera corrida perdió **8 carreras seguidas** (Miami → Hungaroring) por 429 tras
unos cinco minutos pegado al techo. Quedó en **24/minuto y 2/segundo**, más reintento con espera
de 25 y 50 s. La segunda corrida completó las 24 carreras con **0 reintentos**, y las 16 ya
bajadas salieron de la caché: 55 peticiones nuevas en vez de 169. Ese es exactamente el valor de
la caché, medido.

**Hallazgo 2 — ya hay datos de lluvia, que este plan daba por inexistentes.** Interlagos y otra
carrera aportan **715 vueltas limpias de INTERMEDIATE**, en las dos con combustible
identificable. Interlagos además es el caso extremo de cobertura: 59,9 % de vueltas limpias, 27
neutralizadas, y **el único compuesto que sobrevive al filtro es el INTERMEDIATE**.

**Hallazgo 3 — cuántas carreras sirven de verdad para separar combustible de desgaste.** Es la
condición que hizo que Imola no fuera estimable, y ahora está contada para toda la temporada:

| Compuesto | Vueltas limpias | Carreras | Con combustible identificable |
|---|---|---|---|
| HARD | 10.816 | 21 | **11** |
| MEDIUM | 6.576 | 20 | **12** |
| SOFT | 1.331 | 19 | **8** |
| INTERMEDIATE | 715 | 2 | 2 |

O sea: la mitad del calendario no permite separar los dos efectos **por sí sola**, pero 11 y 12
carreras sí, y ese es el material que necesita la degradación multicarrera para imponer un
coeficiente de combustible identificado fuera de la carrera que se esté midiendo —lo que
permitiría recuperar la cifra pura de Imola. **El SOFT deja de ser el problema que era:** 1.331
vueltas limpias en 19 carreras, contra las 11 vueltas de Imola que no daban para concluir nada.

---

## Etapa 6b — Degradación multicarrera ✅ TERMINADA (12 dic 2026)

**Pista A. Rama `etapa-6b-degradacion-multicarrera`,** apilada sobre la etapa 6 porque depende
de verdad de `construir_temporada` y de la caché, no por conveniencia.
**Habilita** la etapa 8. **Costo de API: cero** —las 22 carreras salieron de Redis, 0 peticiones
a la red, 144 servidas por caché.

- [x] `degradacion_multicarrera(session_keys[] | year, tipo?, exceso_de_ritmo?, min_vueltas_carrera?,
      max_carreras?, detalle_por_carrera?, nombre_archivo?)`, séptima herramienta del servidor.
- [x] **Efecto fijo por (carrera, piloto) a la vez**: un intercepto para cada combinación, 352
      grupos en el HARD. Absorbe de un golpe el circuito, el carro y el clima del día.
- [x] **Errores estándar agrupados por stint** (sándwich de conglomerados, con la corrección de
      muestra chica de Stata). Esto no es un detalle: las vueltas de un stint comparten juego,
      carga y estado de pista, y tratarlas como independientes angosta el intervalo de mentira.
- [x] **Imposición del coeficiente por vuelta restante**, estimado una sola vez con todo el
      calendario y aplicado a cada carrera con la identidad exacta de MCO
      `pura(b) = pendiente(tiempo~edad | EF piloto) − b · pendiente(restantes~edad | EF piloto)`,
      con error por método delta. No es una aproximación: por eso se puede imponer `b` sin
      reajustar el modelo entero.
- [x] **La herramienta se falsea a sí misma.** `validacion_del_metodo` compara, solo en las
      carreras donde el combustible ya se identificaba solo, la pendiente local contra la
      impuesta, y **emite un veredicto** (`DEFENDIBLE` / `NO VALIDADA` / `SIN EVIDENCIA`) en vez
      de dejarle al agente la aritmética de decidir si 4 de 11 es suficiente.
- [x] **Meta-análisis de efectos aleatorios entre circuitos** (Q de Cochran, I², tau), con cola
      de chi-cuadrado por Wilson-Hilferty sobre `math.erfc`. Todo en stdlib puro, sin numpy.
- [x] CSV de 16 columnas con una fila por carrera y compuesto.

### Lo que la temporada 2024 contestó

| Compuesto | Vueltas | Stints | Promedio (s/vuelta) | Agrupado | Ingenuo | I² | tau | Veredicto de la imposición |
|---|---|---|---|---|---|---|---|---|
| HARD | 10.816 | 454 | **0,047** | ±0,003 | ±0,001 | 97,7 % | 0,038 | **NO VALIDADA** (4/11) |
| MEDIUM | 6.576 | 417 | **0,046** | ±0,004 | ±0,002 | 98,0 % | 0,059 | **NO VALIDADA** (6/12) |
| SOFT | 1.331 | 118 | **0,097** | ±0,010 | ±0,004 | 91,8 % | 0,050 | **DEFENDIBLE** (5/6) |
| INTERMEDIATE | 715 | 36 | **−0,048** | ±0,009 | ±0,005 | — | — | SIN EVIDENCIA (2 carreras) |

**Hallazgo 1 — el error ingenuo mentía por un factor de 2 a 3.** Agrupar por stint triplica el
error estándar del HARD (0,001 → 0,003) y lo duplica en los demás. La cifra no cambió; la banda
sí, y la banda es la mitad del resultado.

**Hallazgo 2 — sin efecto fijo, la degradación del HARD sale NEGATIVA.** La misma regresión sin
interceptos por carrera y piloto da −0,189 s/vuelta contra +0,047 con ellos: un sesgo de
composición de **−0,236 s/vuelta**, cinco veces el efecto que se quiere medir. Pasa porque los
carros rápidos usan el duro en stints largos y los lentos en stints cortos: sin controlar quién
maneja qué, la mezcla de pilotos se traga el desgaste. Es el argumento más fuerte que hay en el
repo a favor de los efectos fijos.

**Hallazgo 3 — la imposición no se valida en HARD ni en MEDIUM, y la herramienta lo dice.** Solo
4 de 11 carreras (HARD) y 6 de 12 (MEDIUM) reproducen su pendiente local dentro del intervalo del
95 %. El sesgo mediano es chico (−0,008 y −0,017 frente a pendientes de ~0,047), o sea que en
promedio la imposición no está torcida; lo que falla es carrera por carrera, con diferencias de
hasta 0,081 y 0,117. **Conclusión honesta: la cifra de Imola se recupera (HARD 0,069 s/vuelta,
IC [0,056, 0,081]) pero no se puede reportar como pura; va como aproximada, junto a la neta
medida.** Solo el SOFT pasa la prueba.

**Hallazgo 4 — por qué falla, y es un problema de identificación, no de código.** El coeficiente
de `vueltas_restantes` **no es solo combustible**: las vueltas restantes bajan mientras la pista
se engoma, así que ese número mezcla el carro que se aligera con la pista que mejora. El
aligeramiento sí es parecido en todos los circuitos; la evolución de pista no lo es. Por eso
Montreal da pendientes negativas (HARD −0,104, MEDIUM −0,142) y Jeddah y Lusail también: allí la
pista mejora más rápido de lo que se degrada el neumático. Separar los dos efectos necesita una
covariable que hoy no está en la tabla —ritmo del líder vuelta a vuelta, o temperatura de
pista—, y eso es trabajo de otra etapa.

**Hallazgo 5 — no existe "la degradación del duro".** I² de 97,7 % con tau de 0,038 s/vuelta
contra un promedio de 0,047: la dispersión real entre circuitos es casi tan grande como el
efecto. El rango va de −0,104 (Montreal) a 0,107 (Silverstone) en el mismo compuesto. **El
promedio del calendario es un número que no describe ninguna carrera**, y el informe tiene que
citar tau al lado del promedio o no citar el promedio. Para la etapa 8 esto fija la unidad de
análisis: se valida circuito por circuito, no compuesto por compuesto.

**Hallazgo 6 — el resultado completo no cabía en el contexto del agente.** 22 carreras × 3
compuestos × 16 columnas pasaban de `MAX_CARACTERES` y `comun.py` recortaba el JSON a la mitad,
justo en la parte de los veredictos. `por_carrera` ahora viene resumido (6 campos) y las 16
columnas quedan en el CSV; `detalle_por_carrera: true` trae todo, y el esquema dice que con más
de 8 carreras eso se recorta. **Una herramienta que calcula bien y devuelve 40 KB no sirve.**

---

## Etapa 6c — Datos al día ✅ TERMINADA (13 dic 2026)

El proyecto venía midiendo 2024 mientras la temporada 2026 ya había terminado. Dos temporadas
de atraso: cualquier estrategia que saliera de ahí describía un reglamento que ya no corre.

`construir_temporada` para 2025 y 2026, más `degradacion_multicarrera` sobre cada una:

| Temporada | Carreras en calendario | Procesadas | Vueltas | Limpias | Peticiones a la red |
|---|---|---|---|---|---|
| 2024 | 24 | 24 | 26.629 | 18.293 (68,7 %) | 0 (ya estaba en caché) |
| 2025 | 24 | 24 | 26.265 | 18.520 (70,5 %) | 170 |
| 2026 | 25 | 23 | 26.907 | 17.309 (64,3 %) | 161 |

Las limpias son las de hoy, después de que la etapa 8b cambiara el filtro de ritmo y volviera a
filtrar los CSV sin tocar la red. Cuando se bajaron eran 19.438 (73,0 %), 19.592 (74,6 %) y 18.864
(70,1 %): el filtro nuevo es **más estricto en neto**. Las vueltas totales no se movieron, que es
lo que prueba que el refiltrado no perdió ni inventó datos.

De 2026 quedan 23 y no 25 porque Sakhir y Yeda vienen con `is_cancelled: true` en OpenF1, y las
dos herramientas de temporada ya las filtraban. Pedirles vueltas devuelve 404.

**Degradación pura por compuesto, las tres temporadas juntas** (s/vuelta, con error agrupado por
stint; entre paréntesis el veredicto de la imposición):

| Compuesto | 2024 | 2025 | 2026 |
|---|---|---|---|
| HARD | 0,047 ±0,003 (NO VALIDADA) | 0,030 ±0,004 (NO VALIDADA) | 0,040 ±0,005 (NO VALIDADA) |
| MEDIUM | 0,046 ±0,004 (NO VALIDADA) | 0,038 ±0,003 (NO VALIDADA) | 0,047 ±0,005 (DEFENDIBLE) |
| SOFT | 0,097 ±0,010 (DEFENDIBLE) | 0,072 ±0,005 (DEFENDIBLE) | 0,027 ±0,006 (DEFENDIBLE) |
| I² entre circuitos (HARD) | 97,7 % | 95,7 % | 94,4 % |

Tres cosas que salen de aquí:

1. **El SOFT de 2026 degrada menos que el duro de 2026.** 0,027 contra 0,040, y las dos cifras
   con veredicto favorable. Es la única inversión del orden esperado en las tres temporadas. No
   se puede afirmar que sea física del compuesto: también cabe que la asignación de compuestos
   del reglamento 2026 haya corrido la escala, de modo que lo que se llama SOFT en 2026 no es lo
   que se llamaba SOFT en 2024. Para separarlo haría falta el dato de qué compuesto base
   (C1-C5) llevaba cada etiqueta en cada carrera, que OpenF1 no da.
2. **La heterogeneidad entre circuitos no baja de 94 % en ninguna temporada.** El hallazgo de la
   etapa 6b no era de 2024: es estructural. Cualquier cifra de temporada hay que reportarla con
   su tau.
3. **La caché pagó.** El reintento de 2025 —dos carreras habían fallado con 502 de OpenF1— costó
   13 peticiones en vez de 170: las 22 que ya estaban salieron de Redis. La regla de reintentar
   con los mismos argumentos funciona tal como está escrita en la herramienta.

**TTL por edad de sesión.** Hasta ahora la caché guardaba todo lo histórico sin vencimiento. Una
carrera de hace tres horas todavía la está completando OpenF1, así que `cache.ttl_de` ahora mira
el `date_end` de la sesión: menos de 48 h, vence en 1 hora; más de 48 h, no vence. Sin esto, la
primera consulta de un domingo de carrera se quedaba pegada para siempre con datos a medias.

---

## Etapa 7 — Costo neto de parada y contexto de tráfico ✅ TERMINADA (13 dic 2026)

**Pista A. Lo necesita el simulador de la fase 3.**

- [x] `costo_neto_de_parada(session_key)`. Octava herramienta. Compara la vuelta de entrada y la
      de salida contra las **5 vueltas utilizables del piloto en el mismo stint** y suma las dos
      pérdidas. No pide nada nuevo a la red: se apoya en lo que ya bajó `tabla_vueltas`.
- [x] Distribución **aparte** para paradas bajo safety car o VSC.
- [x] Marcar tráfico con `intervals`: gap al carro de adelante en la vuelta previa, la de salida
      y la de calentamiento, con `marcar_trafico=true`.
- [x] Modelar el ritmo de las vueltas de entrada, salida y calentamiento por separado
      (`perfil_de_vueltas`).

### Lo que midió: 2.586 paradas de 71 carreras, 1.497 medidas en carrera normal

| Cifra | Valor |
|---|---|
| Costo neto mediano, carrera normal | **22,85 s** |
| Rango por circuito (≥15 paradas) | de **19,1 s** (Spa) a **28,2 s** (Imola) |
| Pérdida en la vuelta de entrada | 3,98 s (p25 2,72 · p75 5,29) |
| Pérdida en la vuelta de salida | 19,14 s (p25 16,97 · p75 21,21) |
| Pérdida en la vuelta de calentamiento | **−0,11 s** (p25 −0,50 · p75 +0,33) |
| Amortización mediana | 16,0 vueltas (15,6 a pista libre · 17,4 en tráfico) |
| Paradas bajo neutralización | 331, mediana 21,96 s |

Y lo que esto cambia:

1. **La vuelta de calentamiento no cuesta nada medible.** −0,11 s de mediana sobre 1.497 paradas,
   con los cuartiles a −0,50 y +0,33. El "neumático frío de la primera vuelta" no aparece en el
   reloj: todo el costo está en la vuelta de salida, que es carril de boxes, no goma fría. La
   referencia de esa vuelta arranca en la vuelta +3 a propósito, así que la vuelta de
   calentamiento no entra en su propio patrón de comparación.
2. **`lane_duration` acierta en promedio y falla por circuito.** La diferencia mediana parada a
   parada es de solo **−0,13 s**, pero los cuartiles están en −1,74 y +1,19, y por circuito va de
   **−8,21 s en Silverstone** a **+3,22 s en Melbourne**. O sea: usar `lane_duration` como costo
   neto no produce un sesgo sistemático, produce un error de hasta 8 s en la carrera concreta que
   se esté analizando. Para un undercut de 2 s, eso lo decide todo.
3. **Parar bajo safety car no es gratis.** 21,96 s contra 22,85 s: menos de 1 s de diferencia, no
   la parada regalada del folclore. Ojo con la interpretación: esto está medido en **segundos
   perdidos contra los que no pararon en esa misma vuelta**, no en posiciones. La ventaja real de
   parar en neutralización es que el campo va lento y se pierden menos *posiciones* por el mismo
   tiempo; eso esta herramienta no lo mide.
4. **El tráfico, medido, no muestra lo que dice el folclore.** De 1.493 paradas con gap medido,
   285 salieron a menos de 1,5 s del carro de adelante. La ganancia por vuelta tras parar baja de
   1,29 a 1,20 s y la amortización sube de 15,6 a 17,4 vueltas (16,0 en el total) — en la dirección esperada, pero
   chico. **Y al apretar el umbral el efecto no crece, que es lo que lo desmiente:**

   | Umbral | Paradas en tráfico | Ganancia en tráfico | Ganancia a pista libre |
   |---|---|---|---|
   | 0,5 s | 61 | 1,27 | 1,27 |
   | 1,0 s | 174 | 1,27 | 1,27 |
   | 1,5 s | 285 | 1,20 | 1,29 |
   | 5,0 s | 737 | 1,14 | 1,36 |

   Si el mecanismo fuera aerodinámico, a 0,5 s tendría que ser **peor** que a 1,5 s. Es igual. Lo
   que el gradiente a 5 s sugiere es un efecto de composición —quién sale cerca de quién— y no
   una pérdida de carga. **No uses `salio_en_trafico` como filtro causal.** Para medirlo de
   verdad falta el gap en las vueltas *siguientes* a la de calentamiento, no en la de salida, y
   un efecto fijo por piloto.

### Lo que se rompió tres veces antes de funcionar

Las tres caídas fueron de método, no de código, y las tres se encontraron porque una cifra salió
absurda y no porque un test fallara:

1. **Yeda daba un costo neto de 119,96 s.** Se comparaba una vuelta tras el safety car contra el
   ritmo de carrera del piloto. Primer arreglo: usar el ritmo del campo en las vueltas marcadas
   por `race_control`. No alcanzó.
2. **`race_control` marca amarillas locales igual que safety cars.** En Hungría 2024 marcó las
   vueltas 63 y 64, donde el campo corrió 84,11 y 83,77 s: ritmo normal. En las 71 carreras
   `race_control` marcó **873 vueltas** y el campo se frenó de verdad en **254**: 3,4 veces más
   banderas que neutralizaciones reales. Arreglo: `campo_frenado()` decide por el **reloj del
   campo** (15 % más lento que lo típico), y la bandera queda solo como dato informativo.
3. **Interlagos daba 1.539,91 s.** Bandera roja: todos al pit lane, nadie con tiempo de vuelta
   normal, la vuelta de la suspensión en cientos de segundos. Arreglo: si en esa vuelta no hay al
   menos 5 carros con tiempo fuera de boxes, **no hay con qué comparar y la parada se descarta**
   con motivo `sin_ritmo_de_campo`. En Silverstone 2024 eso descarta 31 de 45 paradas, porque 31
   se hicieron en dos vueltas de parada en masa bajo lluvia. Es una pérdida de cobertura
   deliberada: la alternativa era inventarse una referencia.

Y una cuarta, de datos y no de método: **OpenF1 no es consistente con el stint de la vuelta de
entrada.** En Hungría la parada de la vuelta 5 queda en el stint viejo; en Melbourne la de la
vuelta 5 ya aparece con `stint_number=2` (`lap_start=5`). Leyendo el stint saliente de la vuelta
de entrada, Melbourne daba 33 de 36 paradas `sin_referencia_antes`. Se lee de la vuelta
**anterior**, y pasó a 36 de 36.

### Lo que sigue abierto

- **Cobertura.** 1.828 de 2.586 paradas se pueden medir (70,7 %). En 25 carreras se mide menos de
  la mitad. No se arregla con más datos de OpenF1: en una parada en masa no existe el contrafáctico.
- **Sesgo declarado.** La referencia de 5 vueltas se toma con el carro más pesado, así que el
  costo neto queda subestimado del orden de 0,1-0,2 s. No se corrige.
- **`ganancia_por_vuelta_tras_parar` mezcla** neumático nuevo, carro más liviano y pista más
  engomada. Sirve de cota superior del aporte del neumático, no como el aporte.

Salida: `salidas/f1_paradas_2024_2026.csv`, 2.586 filas y 33 columnas, una por parada.

---

## Integración continua ✅ MONTADA (14 dic 2026)

No era una etapa del plan y por eso vale anotar por qué se adelantó: al revisar la PR de las
etapas 0 a 7 aparecieron **tres cifras mal en los documentos** —la amortización mediana era la
del subgrupo que salió a pista libre y no la del total, la diferencia con `lane_duration` decía
−0,12 cuando es −0,13, y el CSV tenía 33 columnas y no 32—. Las tres habían pasado por una
lectura atenta sin que nada las atajara. Un repo que publica números necesita que algo los
recalcule solo.

Tres trabajos en `.github/workflows/ci.yml` y 176 pruebas que corren en 2 s (eran 114 al montarla,
la etapa 8 agregó 33 y la 9 otras 11):

| Trabajo | Qué revisa |
|---|---|
| `calidad` | `ruff` con reglas de error (F, E4/E7/E9, B, SIM, UP, I, C4) y que todo compile |
| `pruebas` | La suite en Python 3.11 y 3.13, y que ninguna prueba haya escrito en `salidas/` |
| `secretos` | `.env` versionado, llaves de API, archivos de más de 10 MB y puertos de Redis u Ollama publicados en `0.0.0.0` |

Lo que cubre cada suite está documentado en `CLAUDE.md`. Dos decisiones que conviene no revisar
dos veces:

1. **Ninguna prueba toca OpenF1.** El arreglo `sin_red` cambia el cliente de httpx por uno que
   revienta. El tope real son 24 peticiones por minuto: una suite que consulte en cada corrida
   le gasta la cuota a quien esté bajando una temporada.
2. **E501 (línea larga) queda fuera de `ruff`.** Las líneas largas son descripciones de
   herramientas, y una descripción es prompt.

### Dos defectos reales que aparecieron al montarla

- **Amortización de −67,1 vueltas.** `vueltas_para_amortizar` dividía el costo neto por la
  ganancia por vuelta sin mirar el signo. En 9 paradas el costo neto es negativo —parar salió
  gratis, 16 de las 19 negativas son bajo neutralización— y el resultado era un número negativo
  marcado además como `amortiza_antes_del_final: True`. Ahora un costo neto negativo se reporta
  como **0 vueltas**: se amortizó de entrada. Ninguna cifra publicada se movió, porque las 9
  filas estaban por debajo de la mediana en los dos casos.
- **Un cierre que no ataba la variable del bucle.** `referencia_de_vuelta`, dentro del bucle de
  paradas de `costo_neto_de_parada`, usaba `numero` del bucle por enlace tardío. Funcionaba
  porque se llamaba en la misma iteración, pero bastaba mover la llamada para romperlo en
  silencio: ahora la variable va atada como parámetro.

**Lo que la CI no revisa, y hay que decirlo:** que las cifras sean correctas. Comprueba que los
documentos digan lo que dicen los CSV y que los CSV cuadren consigo mismos, no que la
metodología detrás sea la adecuada.

---

## Etapa 8 — Validación dejando carreras afuera ✅ TERMINADA (14 dic 2026)

**Pista A. Dependía de:** las etapas 1, 6 y 6b.

`validar_por_carreras(years[])` deja cada carrera afuera, estima la pendiente con las **otras**
y mide el error contra lo que esa carrera hizo de verdad. Corre sobre los tres CSV de temporada
ya versionados y **no le pide nada a OpenF1**: **68 carreras, 26 circuitos, 53.473 vueltas**
limpias en **3.130 stints**, menos de un segundo.

> **Las cifras de esta etapa son las de después de la etapa 8b.** Se publicó primero con el filtro
> del 107 % y cambiar el filtro le cambió el resultado, incluido el único hallazgo significativo
> que tenía. Lo que decía con el filtro viejo está citado abajo, al lado de lo que dice hoy.

Las cuatro reglas del plan se cumplen y una se volvió imposible de romper: como la partición es
por `session_key`, ninguna vuelta de una carrera puede estar a la vez en el entrenamiento y en
la prueba. La regla del dashboard —al repetir la carrera X el modelo no puede haberse entrenado
con X— queda satisfecha por construcción.

### Lo que se puede validar, y lo que no

**Dentro de un stint, `edad_neumatico` y `vueltas_restantes` son colineales exactas.** No
aproximadamente: `edad + restantes` es constante dentro de un stint, así que centrando por
stint una variable es el negativo de la otra. Se verificó sobre los 3.187 stints del conjunto y
la desviación máxima es **cero de máquina**. Consecuencia dura: fuera de muestra solo se
identifica la pendiente **neta** (degradación menos aligeramiento). La degradación *pura* que
reporta la etapa 6b no es validable dejando carreras afuera, porque su identificación viene de
comparar stints distintos dentro de la misma carrera, y esa carrera es justamente la que está
afuera.

El intercepto de una carrera tampoco se estima sin esa carrera, así que la evaluación va sobre
desviaciones centradas dentro del stint y no sobre tiempos absolutos. Para el pit wall eso es
lo correcto de todos modos: el ritmo base del piloto hoy ya se conoce, lo que no se sabe es
cuánto se va a perder en las próximas vueltas.

### Los cuatro modelos

| Modelo | Qué usa para predecir una carrera |
|---|---|
| `sin_degradacion` | nada: el neumático no se degrada. La línea base honesta |
| `calendario` | una pendiente agrupada de **todas** las demás carreras |
| `circuito` | la pendiente de las **otras ediciones del mismo circuito** |
| `circuito_encogido` | el circuito encogido hacia el calendario según la dispersión real entre circuitos |

Los tres niveles de evaluación se reportan, pero el único que discrimina es el de carrera: el
error de la pendiente de la carrera dejada afuera, contra el error estándar de esa misma
pendiente observada como piso de ruido. El MAE por vuelta (0,37 a 0,44 s) y el MAE de la
pendiente de cada stint (0,033 a 0,082 s/vuelta) están dominados por ruido: la pendiente de un
solo stint tiene un error estándar mediano de 0,0125 a 0,0250 s/vuelta, del mismo tamaño que la
señal que se busca.

### El resultado: a nivel de carrera, ningún modelo le gana a no modelar

Error mediano de la pendiente predicha, en segundos por vuelta (menos es mejor):

| Compuesto | Carreras | `sin_degradacion` | `calendario` | `circuito` | `circuito_encogido` | Piso de ruido |
|---|---|---|---|---|---|---|
| SOFT | 37 | 0,0186 | 0,0173 | **0,0124** | 0,0128 | 0,0059 |
| MEDIUM | 64 | **0,0180** | 0,0194 | 0,0193 | 0,0193 | 0,0032 |
| HARD | 58 | 0,0183 | 0,0186 | 0,0191 | **0,0171** | 0,0022 |
| INTERMEDIATE | 6 | 0,1096 | **0,0859** | 0,0894 | 0,0859 | 0,0107 |

Cuatro lecturas, en orden de incomodidad:

1. **El promedio del calendario no le gana a suponer que el neumático no se degrada.** Prueba
   de signo pareada, carrera por carrera: gana **30 de 64** en MEDIUM (p = 0,708), **31 de 58**
   en HARD (p = 0,694) y **14 de 37** en SOFT (p = 0,188, o sea que pierde). De las **165 filas**
   carrera-compuesto, `sin_degradacion` gana 44, `calendario` 45, `circuito` 52 y
   `circuito_encogido` 24. Cuatro modelos repartiéndose casi por igual 165 carreras es el retrato
   de cuatro modelos que no se distinguen a este nivel.
2. **El circuito ya no le gana al calendario, y esto lo cambió la etapa 8b.** Con el filtro del
   107 % ganaba 36 de 55 en HARD con p = 0,030, y era el único hallazgo significativo de esta
   etapa. Con las vueltas mejor medidas quedó en **32 de 55 (p = 0,281)**, 34 de 60 en MEDIUM
   (p = 0,366) y 16 de 30 en SOFT (p = 0,856). **La explicación cómoda sería que el filtro nuevo
   tapa la señal, y no es.** El piso de ruido —el error estándar de la pendiente que la carrera
   realmente hizo— bajó de 0,0033 a 0,0022 s/vuelta en HARD y de 0,0044 a 0,0032 en MEDIUM: cada
   carrera quedó **mejor** medida. Con mejor medición, la ventaja no estaba. El error de los
   cuatro modelos se aprieta ahora en 0,017-0,019 s/vuelta, a ocho veces el piso de ruido.
3. **Encoger hacia el calendario casi no mueve nada.** La dispersión entre circuitos es
   τ = 0,0215 a 0,0318 s/vuelta (0,0841 en INTERMEDIATE) contra pendientes de calendario de
   −0,0099 a −0,0011: el peso que le toca al circuito propio es **0,90 a 0,99**, así que el
   encogido es casi el mismo modelo que `circuito`. En HARD resulta el mejor de los cuatro por
   un pelo (0,0171 contra 0,0183), diferencia que no sobrevive la prueba de signo (32 de 58,
   p = 0,512).
4. **INTERMEDIATE aparece por primera vez**, y existe gracias a la etapa 8b: el filtro del 107 %
   comparaba vueltas mojadas contra el mejor tiempo en seco de la misma carrera y aniquilaba las
   carreras de lluvia. Son 6 carreras y 135 stints con pendiente, con un error un orden de
   magnitud mayor (0,086 a 0,110 s/vuelta) y pendientes de calendario de −0,0814 s/vuelta. Es el
   único compuesto donde modelar la degradación le gana a no modelarla (4 de 6), y con 6 carreras
   **eso no es un hallazgo, es una pista de dónde buscar**.

Lo que sí **confirma la etapa 6c por otra vía** es la lectura 3: allá el I² por encima de 94 %
decía que casi toda la dispersión entre circuitos es real y no muestreo; acá, fuera de muestra, el
promedio del calendario resulta inútil para predecir una carrera. Lo que no se sostuvo es el otro
lado de esa moneda: que la historia del propio circuito sirviera para predecirla.

### Lo que queda abierto

- **El circuito se apoya en otra temporada y otro carro.** 2026 cambió el reglamento, y la
  referencia de una carrera de 2026 puede venir de 2024. La columna `years_de_referencia` deja
  ver de dónde salió cada predicción; medir cuánto se degrada la transferencia al cruzar el
  cambio de reglamento no se hizo.
- **16 de 165 filas no tienen otra edición del circuito** (Madring y Kuala Lumpur son nuevos, y
  algunos compuestos no se repiten). Ahí `circuito_encogido` cae al calendario, que es lo único
  que queda.
- **Nada de esto valida la degradación pura**, que es la cifra que la etapa 6b publica. Queda
  validada la neta, que es la que se observa en pista.

Salida: `salidas/f1_validacion_2024_2025_2026.csv`, **165 filas** y 27 columnas, una por carrera y
compuesto.

---

## Etapa 8b — El filtro de vueltas lentas ✅ TERMINADA (14 dic 2026)

**Pista A. Dependía de:** las etapas 1, 6c y 8. **Era el punto 4 de «qué sigue».**

### Por qué había que cambiarlo

La regla vieja descartaba toda vuelta más lenta que el **107 % del mejor tiempo del propio piloto
en toda la carrera**. El defecto no es el número, es la referencia: **comparar contra el mejor de
la carrera es comparar contra otra carrera**. Si la pista estaba mojada al principio y seca
después, o si hubo un safety car temprano, el mejor propio se fija en condiciones que no son las de
la vuelta que se está juzgando. En una carrera de lluvia el filtro no dejaba nada en pie.

La regla nueva descarta la vuelta que pasa de la **mediana de su propio stint** por más de
`exceso_de_ritmo` (1 % por defecto), solo en stints de 5 vueltas o más, y solo mirando vueltas que
ya pasaron los otros seis filtros —una vuelta de entrada a boxes no tiene por qué corromper la
mediana con la que se juzga a sus vecinas—.

### Cómo se juzga un filtro sin hacer trampa

Esta fue la parte difícil, y tres maneras obvias de medirlo están mal:

- **Con el residuo de la regresión: circular.** Botar las vueltas que peor ajustan siempre baja el
  residuo. Cualquier filtro «gana», incluso uno que bote vueltas al azar.
- **Con el error fuera de muestra de la etapa 8: ciego.** Ahí manda la variación real entre
  carreras (~0,02 s/vuelta) y el filtro toca el ruido (~0,003). El efecto se pierde en el piso.
- **Comparando medianas de error sin prueba pareada: engañoso.** En los prototipos 1 y 2 las
  medianas se movían ±40 % mientras las victorias pareadas eran la mitad de las carreras.

El juez que no es circular es la **concordancia entre mitades**: se parten los pilotos de cada
carrera en dos mitades al azar, se estima la pendiente del mismo compuesto en cada mitad y se mide
`|b_A − b_B|`. Recortar vueltas stint por stint **no puede fabricar acuerdo entre carros
distintos**: si las dos mitades concuerdan más, es porque la pendiente está mejor medida. Veinte
particiones al azar por carrera, y prueba de signo pareada sobre las medianas.

### Cómo se eligió el umbral, y por qué así

Se probaron **diez variantes por tres compuestos**. Con treinta comparaciones, el mejor p-valor no
sobrevive una corrección por comparaciones múltiples, así que el umbral se eligió mirando **solo
2024 y 2025** y se confirmó **una sola vez** contra 2026, que no se usó para elegir.

| Conjunto y compuesto | 107 % | mediana + 1 % | Gana | p |
|---|---|---|---|---|
| Elección (2024-2025) SOFT | 0,0458 | 0,0314 | 15 de 21 | 0,0784 |
| Elección (2024-2025) MEDIUM | 0,0136 | 0,0112 | 34 de 42 | 0,0001 |
| Elección (2024-2025) HARD | 0,0099 | 0,0077 | 31 de 37 | 0,0000 |
| Confirmación (2026) SOFT | 0,0200 | 0,0174 | 11 de 17 | 0,3323 |
| Confirmación (2026) MEDIUM | 0,0161 | 0,0130 | 14 de 22 | 0,2863 |
| **Confirmación (2026) HARD** | 0,0131 | 0,0085 | **15 de 16** | **0,0005** |
| Tres temporadas SOFT | 0,0390 | 0,0303 | 26 de 38 | 0,0336 |
| Tres temporadas MEDIUM | 0,0143 | 0,0119 | **49 de 64** | 0,0000 |
| Tres temporadas HARD | 0,0107 | 0,0078 | **44 de 53** | 0,0000 |

En 2026 las tres medianas mejoraron, pero el que confirma con significancia es HARD. Quitar el
filtro de ritmo **del todo** salió peor que las dos reglas, en los dos conjuntos: el filtro hace
falta, lo que estaba mal era la referencia.

Reproducir toda la evidencia de esta tabla: `uv run python scripts/comparar_filtros.py`, 1,3 s y
sin red. Recalcula **las dos reglas** desde las columnas crudas del CSV, así que el resultado no
depende de cuál esté aplicada hoy.

### Qué costó y qué rompió

- **Deja menos vueltas limpias, no más.** Las tres temporadas pasan de 57.894 (72,5 %) a
  **54.122 (67,8 %)**. Rescata 1.307 vueltas que el 107 % botaba injustamente y bota 5.079 que el
  107 % dejaba pasar. Contar solo lo rescatado sería vender el cambio.
- **Le tumbó a la etapa 8 su único hallazgo significativo.** El circuito pasó de ganarle al
  calendario 36 de 55 a 32 de 55 en HARD. Está documentado arriba, con el piso de ruido que
  demuestra que no es el filtro tapando la señal.
- **Hizo aparecer INTERMEDIATE.** 6 carreras de lluvia que antes no tenían vueltas limpias
  suficientes para estimar nada.
- **Reabrió el punto 1.3 de la etapa 1.** El filtro viejo botaba tan poco que el sesgo de
  selección era inofensivo por tamaño; el nuevo bota diez veces más y hubo que volver a medirlo.
  De los **6.121 cortes**, el 34,8 % cae en el tercio final de su stint contra el 33,4 % de las
  59.723 vueltas evaluables, y la posición mediana de un corte es 0,44 del stint contra 0,50 de
  todas: **no le corta la cola al stint**. Cuidado con el campo `sesgo_lentas_para_su_stint`, que
  compara edades crudas: las cortadas salen más viejas porque los stints largos aportan casi todos
  los cortes y casi todas las vueltas viejas.

### Los prototipos que salieron negativos

Cuatro, y vale la pena que queden escritos:

1. **Ritmo del campo medido + mediana local de ±2 vueltas.** Dejaba más vueltas (83,8 %) y
   **empeoró** el error fuera de muestra (HARD de 0,0255 a 0,0354). Dos defectos: la ventana de
   ±2 sesga los bordes del stint —la última vuelta solo tiene vecinas más rápidas— y la regla
   medida marcaba 4.031 vueltas donde `race_control` marcaba 12.989, o sea que admitía vueltas de
   safety car de verdad. **`race_control` se queda**; lo que se reemplazó es solo la regla de
   ritmo.
2. **Residuo contra una recta de Theil-Sen, en segundos.** Nueve pruebas pareadas, p = 1,000 en
   todas, a 1,0 / 1,5 / 2,0 / 3,0 s. Ningún umbral le gana al filtro de entonces fuera de muestra.
3. **Concordancia entre mitades con una sola partición par/impar.** Sirvió para descartar «sin
   filtro» pero una sola partición es ruidosa; de ahí salieron las 20 al azar.
4. **Diez variantes medidas de una.** El ganador fue «mediana + 1,5 %», y se descartó la cifra
   justamente por eso: elegir el mejor de treinta comparaciones es elegir ruido.

### Lo que queda abierto

- **La bandera de tráfico sigue sin existir en `tabla_vueltas`.** Era la otra mitad del punto 4
  del plan. Hoy el tráfico solo se mide en `costo_neto_de_parada`; en la tabla de vueltas, una
  vuelta lenta por ir detrás de otro carro se descarta como si fuera ruido en vez de marcarse como
  lo que es.
- **El 1 % no se volvió a tocar después de confirmarlo.** Si algún día se reajusta, hay que elegir
  con datos nuevos: 2026 ya se gastó como conjunto de confirmación.
- **Las salidas viejas de `salidas/` quedaron desactualizadas** y no se pueden regenerar sin red
  (ver abajo).

Código: `_marcar_lentas_para_su_stint` en `datos_f1.py` —función pura, usada tanto por
`_construir_vueltas` sobre datos de OpenF1 como por `scripts/refiltrar_temporadas.py` sobre los CSV
versionados, para que no haya dos reglas que se desalineen—, más
`scripts/comparar_filtros.py` y 11 pruebas en `tests/test_filtro_de_ritmo.py`, una de ellas de
idempotencia.

### Salidas que quedaron viejas y no se pueden regenerar sin red

Los CSV de temporada y el de validación se volvieron a generar sin tocar la red. **No así** los
`f1_multicarrera_*_degradacion.csv`, los CSV por carrera sueltos y los informes del agente en
`salidas/`: se produjeron con el filtro del 107 % y regenerarlos exige la API o el caché de Redis,
que hoy no está arriba. Una corrida completa del agente cuesta ≈ US$1,50. **Quedan marcados como
viejos en vez de borrados**, porque borrarlos escondería que existieron.

---

## Etapa 9 — El tablero público ✅ TERMINADA (15 dic 2026)

**Rama:** `etapa-9-tablero-publico`. **En vivo:** <https://f1-pit-wall-six.vercel.app>.
**Objetivo:** que alguien pueda ver y probar el proyecto sin clonarlo, sin llaves y sin que cada
visita cueste plata.

**La decisión que lo define:** el sitio es estático. `scripts/exportar_tablero.py` lee los CSV
versionados y escribe seis JSON en `web/public/data/`; `web/` es un Next.js 16.5 con
`output: "export"` que los importa al compilar. No hay backend, no hay Redis, no hay API: lo que
se despliega son archivos. Eso cierra de una vez tres riesgos que no había que administrar
—la cuota de OpenF1, una llave en un proveedor de hosting y el costo por visita— en vez de
mitigarlos.

El sitio publica, en este orden: el resultado incómodo primero (el promedio del calendario no le
gana a suponer que el neumático no se degrada), la cobertura con su cuenta honesta de lo que se
botó, la curva por compuesto con un explorador de un stint real, el costo de parada con su
calculadora de amortización, la evidencia del filtro de la etapa 8b y cómo está hecho el agente.
**Va en inglés** a propósito, porque lo va a abrir alguien que no habla español; el repo sigue
en español.

### Lo que encontró construirlo

| Defecto | Por qué importa |
|---|---|
| El exportador calculaba la pendiente con **intercepto por piloto** y no por stint | Daba HARD −0,0094, MEDIUM −0,0032, SOFT −0,0076: cifras **parecidas** a las publicadas, de otro estimador. Parecidas es peor que distintas, porque no se nota. Reescrito sobre `_suficientes` y `_pendiente_de` reproduce exacto −0,0099 / −0,0011 / −0,0041 |
| El contraste de tráfico publicado no era el documentado | Usaba `gap_antes_de_entrar` a 2,0 s sobre el costo neto; el real usa `gap_en_la_salida` < 1,5 s sobre la ganancia por vuelta. El sitio publica el contraste **y su falsación**: a 0,5 s las dos ganancias se igualan en 1,27 |
| `circuito` era a la vez el nombre del circuito y uno de los cuatro modelos | En el mismo diccionario el error del modelo le pisó el nombre a la carrera y la tabla se quedó sin circuitos. Los errores van con prefijo `error_` |
| La columna `nota` del CSV índice quedó vieja | Dice «cobertura baja» para carreras que hoy pasan del 60 %: se escribió al bajar los datos, antes del filtro de la etapa 8b. El tablero no la publica; recuenta las vueltas neutralizadas desde las vueltas |
| Next.js 15.5.4 traía unos 37 avisos de seguridad | Subido a 16.5.1: `npm audit` queda en 0 |

### Qué lo sostiene

`tests/test_tablero.py`, 11 pruebas; la suite pasa de 162 a **173**. Reexporta los seis JSON y
exige que no cambie ni un byte, fija a mano las cifras que el tablero afirma, y una de ellas no
mira números sino honestidad: que la página no venda el contraste de tráfico como efecto causal.
`uv run python scripts/exportar_tablero.py --verificar` no escribe nada y falla si algún JSON
publicado dejó de coincidir con los CSV, que es lo que impide que el sitio vaya por delante de
los datos.

---

## Etapa 9 del plan original — Desplegar el agente en IBM Code Engine (sin empezar)

**Ojo con la numeración:** esta etapa se planeó como la 9 y sigue sin empezar; la rama
`etapa-9-tablero-publico` se llevó el número. Depende de las etapas 3 o 4, que están canceladas
o pendientes, así que no es lo siguiente a hacer.

**Depende de:** las etapas 3 o 4.

- [ ] Contenedor del agente BeeAI en Code Engine.
- [ ] Capa siempre gratis: 100.000 segundos de vCPU, 200.000 GB-segundos y 100.000 peticiones
      HTTP al mes. Son unas 27 horas de vCPU, suficientes.

Funciona porque **el agente no necesita GPU**: la inferencia está afuera.

**No provisionarlo antes de tener algo que desplegar:** tras 30 días sin actividad de
desarrollo, las instancias con plan Lite se eliminan. Montarlo temprano solo arranca un reloj
en contra.

---

## Etapa 10 — Contenido

- [ ] **Medium, al terminar la etapa 8:** curvas de degradación por compuesto, con la
      historia de cómo la cifra cambió al meter efectos fijos. Ese giro es lo que hace el
      artículo bueno en vez de genérico.
- [ ] **Medium o LinkedIn, al terminar la etapa 5:** el mismo servidor MCP bajo dos runtimes
      de agente, uno comercial y uno de pesos abiertos autohospedado, con el mismo set de
      evaluación midiendo costo y fidelidad.
- [ ] **LinkedIn, al terminar la fase 4:** video del modo repetición.

---

## Etapa 11 — Después

- [ ] **IBM Docling** para el RAG del reglamento deportivo y técnico de la FIA (fase 5B).
      Procesa PDF con tablas preservando la estructura, es de IBM y está en la Linux
      Foundation.
- [ ] **watsonx.ai** como backend alterno de Granite, para tener la experiencia de la
      plataforma. Ojo con el cupo: una corrida completa puede gastar entre 300.000 y 600.000
      tokens de entrada, y el nivel gratuito ronda los 300.000 al mes. No sirve para correr
      la misión, sí para conocer la plataforma.
- [ ] **LiteLLM** como puerta de enlace, cuando ya haya dos o tres destinos que valga la pena
      enrutar. Antes de eso es complejidad sin beneficio.
- [ ] Fases 3, 4 y 5 del plan original: simulador, dashboard, C#/.NET.
- [ ] Del simulador: evaluar **programación dinámica / MDP** además del Monte Carlo. Da una
      política ("qué hacer en cada estado") en vez de un ranking de estrategias fijas, y
      responde de forma natural a "¿y si sale safety car en la vuelta 30?".

---

## Dónde entra cada herramienta de IBM, y por qué importa

| Herramienta | Etapa | Por qué cuenta |
|---|---|---|
| **BeeAI** | 3, 4 | Nacido en IBM, gobernado por la Linux Foundation, nativo de MCP y A2A. Es la pieza de IBM que de verdad se usa fuera de IBM. |
| **Granite 4** | 0, 4, 5 | Modelos de pesos abiertos de IBM, con tool calling mejorado y arquitectura híbrida Mamba-2 que reduce mucho la RAM en contextos largos. |
| **vLLM** (Red Hat) | 5 | Red Hat es de IBM. Red Hat AI Inference Server es vLLM endurecido. Aprender vLLM es aprender el núcleo del stack de inferencia de IBM, sin pagar OpenShift. |
| **IBM Code Engine** | 9 | Despliegue serverless real en IBM Cloud, con capa siempre gratis. |
| **watsonx.ai** | 11 | La plataforma comercial. Vale conocerla, no construir sobre ella con cupo gratuito. |
| **Docling** | 11 | El RAG del reglamento FIA. De IBM, Linux Foundation. |

Lo que **no** se va a usar ahora: OpenShift AI, Kubernetes, watsonx Orchestrate. Son
productos empresariales con costo y curva alta, no aportan a un proyecto personal y no es
donde se evalúa a un candidato junior.

---

## Riesgos

| Riesgo | Mitigación |
|---|---|
| El prefill en ARM hace inusable a Oracle | Es la etapa 0. Se mide antes de construir. |
| Granite tiny no sostiene la misión de 6 pasos | Esperado. El set de evaluación lo cuantifica en vez de adivinarlo. |
| La cifra de degradación cambia y hay que rehacer cosas | Por eso la etapa 1 va antes de la 2. |
| Los cupos gratuitos cambian sin aviso | Oracle ya redujo el suyo a la mitad en junio de 2026 sin anuncio. Confirmar límites en consola, no en guías. |
| OpenF1 tiene huecos en carreras viejas | Documentar qué carreras vienen incompletas (ya está en el plan de la fase 1). |
| Dispersión: 5 fases, 4 stacks, dos pistas | Las etapas 0 a 4 son el camino corto a algo demostrable. Nada de la fase 3 o 4 antes de cerrarlas. |

## Reglas que no cambian

- Todo en español de Colombia: código, comentarios e informes.
- Cálculo pesado dentro de las herramientas MCP, no en el prompt.
- Las descripciones de las herramientas son prompt: cambiarlas cambia el comportamiento.
- No volver a pedir a la API lo que ya se pidió.
- Lo que se mide es pérdida de ritmo por edad del neumático, no desgaste físico.
- Cuando cambien números o decisiones, actualizar este archivo y `CLAUDE.md`.
