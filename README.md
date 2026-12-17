# Agente de datos de F1 — muro de boxes

[![CI](https://github.com/thomaszambrano/F1/actions/workflows/ci.yml/badge.svg)](https://github.com/thomaszambrano/F1/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-black.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-black.svg)](pyproject.toml)
[![Tablero en vivo](https://img.shields.io/badge/tablero-en%20vivo-e10600.svg)](https://f1-pit-wall-six.vercel.app)

> **Tablero público, sin instalar nada: <https://f1-pit-wall-six.vercel.app>**
> Estático de verdad: no le cuesta una petición a OpenF1 ni necesita una llave.

| | |
|---|---|
| **71 carreras** de 2024, 2025 y 2026 | **79.801** vueltas leídas · **54.122** utilizables (67,8 %) |
| **9 herramientas** MCP en proceso | **176 pruebas** en 2 s, ninguna toca la red |
| **2.586 paradas** medidas | **165** filas de validación dejando una carrera afuera |

Agente autónomo construido con el **Claude Agent SDK para Python** que usa la API pública de
[OpenF1](https://openf1.org) para producir dos cosas que un modelo de estrategia necesita
antes de existir:

1. Una **tabla de vueltas limpias**, con el compuesto y la edad del neumático de cada vuelta y
   el motivo por el que una vuelta queda excluida.
2. Una **línea base de degradación por compuesto**, en segundos perdidos por vuelta de
   envejecimiento, **descontado el efecto del combustible** —y una declaración explícita de
   cuándo esa separación **no** es posible con los datos de una sola carrera.

Es la pieza de datos de un proyecto más grande de pit wall (simulador de estrategia +
dashboard); la especificación completa está en
[`docs/proyecto-pitwall-f1.md`](docs/proyecto-pitwall-f1.md).

## Resultado medido (2 carreras de 2024)

> Cifras revisadas el **1 de diciembre de 2026**, con un estimador de efectos fijos por
> piloto. Las de la primera versión están al lado, porque **la diferencia entre las dos es
> el hallazgo.**

| | Imola (`9515`) | Hungaroring (`9566`) |
|---|---|---|
| Vueltas limpias | 1.142 / 1.239 (92,2 %) | 1.204 / 1.356 (88,8 %) |
| **HARD — degradación pura** | **no estimable** | **0,074** ± 0,004 s/vuelta |
| HARD — cifra del modelo sin efectos fijos | 0,078 | 0,078 |
| **HARD — pendiente neta** (lo único comparable) | **0,015** ± 0,002 | **0,028** ± 0,003 |
| MEDIUM — degradación pura | 0,070 ± 0,005 | 0,061 ± 0,006 |
| MEDIUM — sin efectos fijos | 0,057 | 0,076 |
| SOFT | no concluyente (11 vueltas) | pendiente negativa, no interpretable |
| Efecto del combustible | 0,037 s/vuelta restante | 0,042 s/vuelta restante |

**El «0,078 s/vuelta replicado en dos circuitos» no existe: eran dos cosas distintas con el
mismo número.** En Hungaroring la cifra sobrevive (0,074 pura, con un sesgo de composición de
apenas 0,005): allí 16 de 43 pares piloto-compuesto hicieron dos stints, y esa variación
*entre* stints es la que permite separar neumático de combustible. En Imola los 19 stints de
duro son 19 pilotos con un stint cada uno, así que el intercepto por piloto equivale al
intercepto por stint y la separación es **matemáticamente imposible**. El modelo viejo la
«resolvió» apoyándose en las diferencias de velocidad entre pilotos: le cargó 0,078 al
neumático y 0,064 al combustible —casi el doble del efecto físico— cuando lo único medible
ahí es una pendiente neta de 0,015 s/vuelta.

Comparando lo comparable, las netas, que es lo único que existe en las dos carreras: **el duro
pierde 0,015 s/vuelta en Imola y 0,028 en Hungaroring, un factor de casi 2 entre circuitos.**
Eso sí es un hallazgo, y es el contrario del que decía la réplica falsa.

Lo que sigue en pie de la versión anterior: **sin separar el combustible, los tiempos en bruto
dicen que el neumático duro casi no se degrada.** El carro se aligera unos 0,04 s por vuelta
restante —consistente en las dos carreras y del orden físico correcto (≈1,7 kg/vuelta ×
≈0,03 s/kg)— y eso cancela buena parte del desgaste. La diferencia es que ahora la herramienta
**declara cuándo el combustible no es identificable** en vez de devolver un número de todos
modos.

### Con la temporada entera: la cifra existe, pero el método no se valida

`degradacion_multicarrera` junta las 22 carreras utilizables de 2024 con un intercepto por cada
(carrera, piloto) y **errores agrupados por stint**, estima el coeficiente por vuelta restante
una sola vez con todo el calendario y se lo impone a cada circuito. Eso le devuelve una cifra a
Imola (**duro 0,069 s/vuelta, IC [0,056, 0,081]**), pero la propia prueba de validación de la
herramienta —comparar la cifra impuesta contra la local donde las dos existen— sale
**`NO VALIDADA`**: solo 4 de 11 carreras coinciden dentro de su intervalo en el duro, y 6 de 12
en el medio.

La razón no es de código: **el coeficiente por vuelta restante no es solo combustible.** Las
vueltas restantes bajan mientras la pista se engoma, así que mezcla el carro que se aligera con
la pista que mejora. El aligeramiento es parejo entre circuitos; la evolución de pista no, y por
eso Montreal, Jeddah y Lusail dan pendientes negativas. Otros dos resultados del mismo cálculo:
sin efectos fijos el duro sale en **−0,189 s/vuelta** (un sesgo de composición de −0,236: cinco
veces el efecto medido), y la dispersión real entre circuitos —tau 0,038 contra un promedio de
0,047, I² de 97,7 %— dice que **«la degradación del duro» no es un número solo**.

### Lo que cuesta parar en boxes: 22,85 s, y tres hallazgos que contradicen al folclore

`costo_neto_de_parada` mide los segundos que pierde quien para **contra su propio ritmo en el
mismo stint**, no el tiempo en el carril de boxes. Sobre las tres temporadas: **2.586 paradas,
1.828 medibles (70,7 %), 1.497 en carrera normal, 22,85 s de mediana** y un rango por circuito de
**19,1 s en Spa a 28,2 s en Imola**.

- **La vuelta de calentamiento no cuesta nada medible**: −0,11 s de mediana sobre 1.497 paradas.
  Todo el costo está en la vuelta de salida (+19,14 s), que es carril de boxes, no goma fría.
- **Parar bajo safety car no es gratis**: 21,96 s contra 22,85 s, menos de 1 s de diferencia. La
  ventaja real está en las *posiciones*, y eso la herramienta no lo mide.
- **El tráfico no mostró pérdida aerodinámica.** Salir a menos de 1,5 s del carro de adelante
  baja la ganancia por vuelta de 1,29 a 1,20 s, pero **al apretar el umbral a 0,5 s el efecto
  desaparece** (1,27 contra 1,27). Si el mecanismo fuera aerodinámico, a 0,5 s tendría que ser
  peor. Parece composición, no aerodinámica, y queda declarado como tal.

Y una advertencia de método: **`race_control` no sirve para detectar neutralizaciones.** En las 71
carreras marcó 873 vueltas y el campo se frenó de verdad en 254, porque marca amarillas locales
igual que safety cars. La herramienta decide por el reloj del campo y, cuando no hay al menos 5
carros con tiempo de vuelta normal, **se niega a medir** en vez de inventarse una referencia: en
Silverstone 2024 eso descarta 31 de 45 paradas.

### Lo que pasa cuando al modelo se le esconde una carrera

Dejando **cada una de las 68 carreras afuera** del entrenamiento que la predice, el resultado
incomoda: **ningún modelo le gana a suponer que el neumático no se degrada.**

| Compuesto | Carreras | Sin degradación | Promedio del calendario | Historia del circuito |
|---|---|---|---|---|
| SOFT | 37 | 0,0186 | 0,0173 | **0,0124** |
| MEDIUM | 64 | **0,0180** | 0,0194 | 0,0193 |
| HARD | 58 | **0,0183** | 0,0186 | 0,0191 |

Error mediano de la pendiente predicha, en segundos por vuelta. La pendiente agrupada de todas
las demás carreras gana **30 de 64** en MEDIUM (prueba de signo pareada, p = 0,708): predecir con
ella es predecir con cero haciendo más ruido.

Esta tabla tenía otras cifras hasta que se cambió el filtro de vueltas lentas, y el cambio se
llevó por delante la única conclusión significativa que había: las otras ediciones del mismo
circuito parecían informar —36 de 55 en HARD, p = 0,030— y hoy quedan en **32 de 55** (p = 0,281).
No es el filtro nuevo escondiendo la señal: el piso de ruido de cada carrera bajó de 0,0033 a
0,0022 s/vuelta, o sea que cada carrera quedó **mejor** medida, y con mejor medición la ventaja no
apareció. Lo que sigue en pie es que la dispersión entre circuitos (τ = 0,0215 a 0,0318 s/vuelta)
es varias veces el promedio que se les querría imponer, el mismo I² de la sección anterior medido
por fuera de muestra.

Y una cosa que quedó demostrada de paso: dentro de un stint, la edad del neumático y las vueltas
que faltan son **colineales exactas** (su suma es constante; verificado a cero de máquina sobre
3.187 stints). Fuera de muestra solo se identifica la degradación **neta**. La degradación pura
que publica este README no es validable dejando carreras afuera, y decirlo es parte del
resultado.

Informes completos en [`salidas/`](salidas/), trazas de las dos corridas en
[`docs/corridas/`](docs/corridas/) y el grafo del razonamiento del agente en
`docs/razonamiento-del-agente.html`.

## Arranque rápido

```bash
uv sync
docker compose -f scripts/docker-compose.redis.yml up -d   # caché en RAM (opcional)
uv run agente.py mision_degradacion.md      # corrida completa del agente
```

No hace falta API key si ya iniciaste sesión con el CLI `claude`: el SDK hereda esa sesión.
Para facturar contra una API key, copia `.env.example` a `.env` y pon `ANTHROPIC_API_KEY`.

Para probar las herramientas sin gastar tokens de modelo:

```bash
uv run datos_f1.py                                        # lista las 9 herramientas
uv run datos_f1.py ver tabla_vueltas                      # esquema de una herramienta
uv run datos_f1.py buscar_sesiones year=2024 circuito=Monza tipo=Race
uv run datos_f1.py tabla_vueltas session_key=9515
uv run datos_f1.py construir_temporada year=2024          # temporada completa (~5 min la 1ª vez)
uv run cache.py estado                                    # qué hay en la caché y si toca disco
```

Para analizar otra carrera **solo se cambia la línea `CARRERA:`** de `mision_degradacion.md`.

## Cómo está armado

| Archivo | Qué contiene |
|---|---|
| `datos_f1.py` | Servidor MCP en proceso: 9 herramientas. **Cómo** se consultan los datos y se calcula. |
| `agente.py` | System prompt y bucle del agente. **Cómo** trabaja un analista. |
| `mision_degradacion.md` | **Qué** se investiga en este caso. |
| `comun.py` | Utilidades: respuesta MCP, errores, nombres de archivo, modo prueba. |
| `cache.py` | Caché de OpenF1 en **Redis, solo en RAM**, con respaldo en memoria si Redis no está. |

Las 9 herramientas: `buscar_sesiones`, `consultar_openf1`, `exportar_openf1_csv`,
`tabla_vueltas`, `construir_temporada`, `degradacion_por_compuesto`,
`degradacion_multicarrera`, `costo_neto_de_parada`, `validar_por_carreras`.

El agente corre **sin Bash y sin ejecutar código**: solo `Read`, `Write`, `Edit` y las
herramientas MCP. Por eso todo el cálculo (unir 5 endpoints, 7 reglas de exclusión, mínimos
cuadrados resueltos a mano sin numpy) vive dentro de las herramientas, y cada número del
informe es trazable a una llamada concreta.

El contexto completo —decisiones, trampas verificadas de la API, metodología y hoja de ruta—
está en [`CLAUDE.md`](CLAUDE.md), que Claude Code lee automáticamente al abrir la carpeta.

### El tablero público

**En vivo: <https://f1-pit-wall-six.vercel.app>**

`web/` es un Next.js con export estático que publica estas cifras para que alguien las pueda
mirar sin clonar nada. **No consulta a OpenF1 ni necesita una llave:** los seis JSON que lee
los escribe `scripts/exportar_tablero.py` desde los CSV versionados, y
`scripts/exportar_tablero.py --verificar` falla si alguno dejó de coincidir con ellos, así que
el sitio no puede ir por delante de los datos. El texto del sitio está **en inglés** a
propósito; el repo sigue en español.

```bash
uv run python scripts/exportar_tablero.py      # regenera los JSON desde los CSV
cd web && npm install && npm run build         # genera web/out, estático
```

### Qué revisa la CI

`uv run pytest`: **176 pruebas en 2 s, ninguna toca la red** (un arreglo de pytest revienta
cualquier intento de salir a OpenF1, cuyo tope real son 24 peticiones por minuto).

| Suite | Qué protege |
|---|---|
| `test_econometria.py` | Los mínimos cuadrados escritos a mano, con datos sintéticos de respuesta conocida: equivalencia del centrado por grupo con variables dummy, y que el error agrupado salga más ancho que el clásico cuando el ruido es común dentro del grupo |
| `test_reglas_de_datos.py` | Qué vuelta cuenta como neutralizada, las fechas raras de OpenF1, el TTL por edad de sesión y que el nombre de archivo que propone el modelo no escriba fuera de `salidas/` |
| `test_contrato_csv.py` | Los CSV versionados contra las listas de columnas del código, y que cada fila cuadre consigo misma |
| `test_cifras_documentadas.py` | Cada cifra de este README, de `CLAUDE.md` y del plan, recalculada desde los CSV |
| `test_herramientas.py` | Que ninguna descripción de herramienta —que es prompt— cite una columna que no existe, y que toda herramienta definida esté registrada en el servidor |
| `test_tablero.py` | Que lo que publica el sitio sea lo que sale de los CSV: reexporta los seis JSON y exige que no cambie nada, y fija a mano las cifras que el tablero afirma |
| `test_validacion.py` | Que dejar una carrera afuera la deje afuera de verdad, y que restar sus estadísticos suficientes dé exactamente lo mismo que reajustar el modelo entero |

Más `ruff` con reglas de error y un trabajo que rechaza un `.env` versionado, una llave de API, un
archivo de más de 10 MB o un puerto de Redis u Ollama publicado en `0.0.0.0`.

**Lo que la CI no revisa:** que las cifras sean correctas. Comprueba que los documentos digan lo
que dicen los datos, no que la metodología sea la adecuada.

## Qué falta

Las temporadas **2024, 2025 y 2026** están completas (71 carreras, 79.801 vueltas, **54.122
limpias**) y la caché vive en Redis en RAM, así que la segunda corrida de cualquier carrera no le
pide nada a OpenF1. La degradación multicarrera, el costo neto de parada, el contexto de
tráfico y la validación dejando carreras afuera ya existen, y el filtro tosco del 107 % del mejor
tiempo propio **ya salió**: lo reemplazó la mediana del propio stint, elegida midiendo solo
2024-2025 y confirmada una vez contra 2026. Deja menos vueltas limpias que el filtro viejo, no
más.

Por orden, lo que falta: una **covariable de evolución de pista** (ritmo del líder vuelta a
vuelta, o temperatura) para separar el combustible de la pista que se engoma —es lo único que
cerraría el `NO VALIDADA`—, la **bandera de tráfico** en la tabla de vueltas, que era la otra
mitad del cambio de filtro y sigue sin hacerse, y medir cuánto se degrada la transferencia entre
ediciones de un circuito al cruzar el **cambio de reglamento de 2026**.

En paralelo corre una segunda pista: montar estas mismas 9 herramientas MCP bajo un runtime de
pesos abiertos (BeeAI + Granite 4) y comparar costo y fidelidad contra Claude con el mismo set
de evaluación. El plan completo, con sus dependencias, está en
[`docs/plan-de-ejecucion.md`](docs/plan-de-ejecucion.md).

## Licencia y datos

El código de este repositorio se publica bajo la **licencia MIT** (ver [`LICENSE`](LICENSE)):
se puede usar, copiar, modificar y redistribuir, conservando el aviso de copyright y sin
garantía de ninguna clase.

Los **datos** no son míos y no los cubre esa licencia: vienen de
[OpenF1](https://openf1.org), un proyecto comunitario que publica el cronometraje oficial
(plan gratuito: histórico desde 2023, 3 peticiones por segundo y 30 por minuto). Los CSV
versionados en [`salidas/`](salidas/) son derivados de esos datos y están aquí para que
cualquiera pueda recalcular las cifras sin volver a consultar la API.

Proyecto personal, sin relación ni respaldo de la Fórmula 1, la FIA ni ningún equipo.
«F1» y «Formula 1» son marcas de sus dueños.
