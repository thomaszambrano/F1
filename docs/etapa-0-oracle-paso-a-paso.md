# Etapa 0 — Paso a paso: servidor ARM en Oracle y medición de Granite

> Escrito el 9 de diciembre de 2026. Acompaña a la etapa 0 de
> [`plan-de-ejecucion.md`](plan-de-ejecucion.md). El resultado de la medición se pega
> **allá**, en la sección «Resultado de la medición», no aquí.

## Qué se está midiendo y por qué importa antes de construir

No se está midiendo «qué tan rápido escribe el modelo». Se está midiendo **cuánto tarda en
leer**. Un agente de 10 turnos arrastra la conversación completa en cada turno, y los
resultados de `tabla_vueltas` llegan a 40.000 caracteres (unos 10.000 tokens) cada uno. Si
la caché de prefijo no sobrevive entre peticiones, el turno 10 reprocesa los nueve
anteriores y el costo total crece **al cuadrado**: 550.000 tokens de prefill en vez de
100.000. Esa es la prueba 3 de `scripts/medir_ollama.py`, y es la que decide si las etapas
3 y 4 corren contra Oracle o se van a Modal con GPU (etapa 5).

Por eso esta etapa va primero: **mide antes de construir sobre el supuesto.**

## Los dos límites verificados el 9 dic 2026

| Dato | Valor | Verificado contra |
|---|---|---|
| Always Free ARM | **2 OCPU y 12 GB** (1.500 OCPU-hora y 9.000 GB-hora al mes) | Varias fuentes independientes confirman el recorte desde 4/24. La página oficial de Oracle todavía mostraba la cifra vieja, así que **confirma en la consola al crear la VM**, que es lo que manda. |
| `ibm/granite4:tiny-h` | Existe. 4,2 GB de descarga, 6,94 B de parámetros, híbrido Mamba-2 | Biblioteca de Ollama |

4,2 GB de pesos sobre 12 GB de RAM deja margen de sobra para el contexto de 32.768 tokens
que fija el `docker-compose.granite.yml`.

---

## Paso 1 — Crear la cuenta (la parte con fricción)

Ve a `https://signup.cloud.oracle.com`.

**Tres decisiones que no se pueden deshacer o que cuestan caro:**

1. **La región base (home region) se elige una vez y no se cambia.** Y no todas las regiones
   tienen capacidad de Ampere A1 disponible. Elige una región grande y cercana —
   `us-ashburn-1` (Virginia), `us-phoenix-1`, `sa-saopaulo-1` o `eu-frankfurt-1`. Para
   Colombia, Ashburn o São Paulo dan la mejor latencia; da igual para esta medición, porque
   el script corre **dentro** del servidor.
2. **Pide tarjeta y hace una retención de verificación** (normalmente US$1, en algunas
   regiones más). Es una retención, no un cobro, y se libera sola. Usa una tarjeta de
   crédito real: las prepago y las virtuales son la causa número uno de rechazo.
3. **El nombre y el correo deben cuadrar entre sí.** Los rechazos de registro en Oracle son
   frecuentes y silenciosos; si te rechazan, escribe a soporte en vez de crear otra cuenta
   con otro correo, porque eso empeora el problema.

Al terminar quedas con una **prueba de 30 días y unos US$300 de crédito**, y por debajo, el
**Always Free**, que no caduca. Ojo con la trampa: durante la prueba puedes crear más de
2 OCPU de ARM porque te lo paga el crédito; cuando la prueba termina, Oracle **apaga todas
las instancias A1 que excedan el límite y las borra 30 días después.** Así que crea la VM
dentro del límite gratis desde el principio: 2 OCPU y 12 GB, ni uno más.

## Paso 2 — Crear la máquina virtual

Consola → menú ☰ → **Compute** → **Instances** → **Create instance**.

| Campo | Valor | Por qué |
|---|---|---|
| Name | `granite-f1` | |
| Image | **Ubuntu 24.04** (aarch64 / ARM) | El `docker-compose.granite.yml` asume el usuario `ubuntu` para el túnel SSH. |
| Shape | **`VM.Standard.A1.Flex`** | Es la ARM gratis. **No** `E2.1.Micro`: esa es x86, tiene 1 GB de RAM y no corre un 7B. |
| OCPUs / Memory | **2** y **12 GB** | El tope Always Free vigente. La consola te muestra el límite real: hazle caso a ella, no a esta guía. |
| Boot volume | 50 GB (el de por defecto) | El tope gratis son 200 GB en total. |
| SSH keys | **Genera el par y descarga la llave privada** | Sin esto no entras nunca más. Guárdala antes de salir de la pantalla. |

### Si acabas creando una AMD `E*.Flex` en vez de la ARM (lo que pasó el 12 dic 2026)

Ante «Out of host capacity» repetido en A1, es tentador crear lo que sí hay: una
`VM.Standard.E5.Flex` con 2 OCPU y 16 GB, Ubuntu x86_64. **Funciona para medir, pero no es
Always Free**, y conviene tenerlo claro desde el primer día en vez de descubrirlo con un correo
de facturación:

| | ARM `A1.Flex` | AMD `E5.Flex`, la que salió de verdad |
|---|---|---|
| Always Free | **Sí**, 2 OCPU y 12 GB | **No.** La única x86 Always Free es `E2.1.Micro`: 1 GB de RAM, no corre un 7B |
| Qué la paga | Nada, no caduca | El crédito de prueba de ~US$300, que **muere con los 30 días** |
| Después del día 30 | Sigue viva | Se apaga (o factura, si pasas a Pay As You Go) |
| CPU real | 2 OCPU = **2 núcleos** Ampere, sin SMT | 1 OCPU = **2 vCPU** = 1 núcleo Zen 4 con SMT, `AMD EPYC 9J14` |
| AVX-512 | No existe en Ampere | Sí, juego completo: `avx512_vnni`, `avx512_bf16` |
| RAM | 12 GB | 12 GB |
| Swap | — | **Ninguna** |

Precios de referencia (`E5.Flex`): US$0,039318 por OCPU-hora y US$0,0026212 por GB-hora. Con
1 OCPU y 12 GB eso da ≈ **US$0,071/hora ≈ US$51/mes**; con 2 OCPU y 16 GB serían ≈ US$0,12/hora
≈ US$88/mes. Confírmalo en el Cost Estimator de la consola antes de confiar en estas cifras, y
pon la alarma de presupuesto del final de esta guía: si alguna vez llega, es que dejaste de
estar en lo gratis.

**Verifica el shape desde dentro, no desde el formulario.** El 12 dic 2026 se pidieron 2 OCPU y
16 GB sobre Ubuntu 24.04 y lo que quedó creado fue **1 OCPU, 12 GB y Ubuntu 20.04**. El comando
`curl` del paso 3 lo destapa en dos segundos. Subir el OCPU después no exige recrear nada:
Compute → Instances → la instancia → Edit → *Edit shape*. Pide reiniciar, pero el volumen de
Ollama y el modelo descargado sobreviven.

**Qué puede y qué no puede concluir una medición hecha ahí.** Con 2 OCPU el argumento era
limpio: la AMD sería la máquina más rápida de las dos y bastaría una corrida para falsar —si la
rápida no pasa, la gratis tampoco—. Con **1 OCPU ese argumento se cae**: un núcleo Zen 4 con dos
hilos contra dos núcleos Ampere reales no es claramente mejor ni peor. AVX-512 juega a favor de
la AMD, que es donde `llama.cpp` tiene sus mejores kernels; el doble de núcleos físicos juega a
favor de la ARM. Entonces:

- Si **no pasa** por un margen amplio, la conclusión sí se extiende: ninguna máquina de 2 vCPU
  sin GPU va a sostener la misión, y se va a Modal (etapa 5).
- Si **pasa**, lo demostrado es que *esta* máquina lo sostiene, y nada más. No autoriza la frase
  «vive gratis en Oracle», que exige repetir en A1.
- Si queda **cerca del umbral**, la medición no decide nada y hay que subir a 2 OCPU y repetir
  antes de escribir un veredicto.

Técnicamente no hay que cambiar nada del compose: `ollama/ollama:latest` y el tag
`ibm/granite4:tiny-h` son multiarquitectura, y los pasos 3 a 6 son idénticos en x86_64. Lo que sí
cambia es el paso 3, porque el comando de instalación de Docker depende de la versión de Ubuntu.

**Ojo con la falta de swap.** Con 12 GB y sin swap, un OOM no se siente como lentitud: el
contenedor muere en seco y `medir_ollama.py` corta con error de conexión. Si pasa, baja
`OLLAMA_CONTEXT_LENGTH` a 16384 en el compose antes de culpar al modelo.

En red, deja la VCN que te propone con IP pública. **No toques las reglas de entrada: el
único puerto que necesitas es el 22.**

### Si sale «Out of host capacity»

Es el tropiezo clásico del tier gratis de Oracle, no un error tuyo. En orden:

1. Reintenta cambiando el **Availability Domain** (AD-1, AD-2, AD-3) en la misma región.
2. Reintenta a otra hora: la capacidad gratis se libera por rachas, normalmente de madrugada.
3. Si insiste, **subir la cuenta a Pay As You Go** le da prioridad de capacidad y mantiene
   el Always Free gratis igual. Pero deja de haber una red de contención: si algún día
   excedes el límite, te cobran de verdad. Es una decisión tuya, no la tomes por inercia.

## Paso 3 — Entrar y preparar Docker

La llave privada es el archivo `.key` que descargaste al crear la instancia; en un Mac con
el sistema en español la carpeta sigue llamándose `Downloads` por dentro aunque el Finder la
muestre como «Descargas».

```bash
chmod 600 ~/Downloads/ssh-key-*.key               # OpenSSH rechaza llaves con permisos abiertos
ssh -i ~/Downloads/ssh-key-*.key ubuntu@IP_DEL_SERVIDOR
```

El usuario es `ubuntu` **porque la imagen es Ubuntu**. Con Oracle Linux sería `opc`, y el
error de usuario equivocado se ve idéntico a una llave mala: `Permission denied (publickey)`.

Antes de instalar nada, confirma qué máquina te dio Oracle de verdad. La consola muestra lo
que *pediste*; esto muestra lo que *tienes*:

```bash
curl -s -H "Authorization: Bearer Oracle" http://169.254.169.254/opc/v2/instance/ \
  | python3 -m json.tool | grep -E 'shape|ocpus|memoryInGBs'
nproc; free -g | head -2; . /etc/os-release && echo $PRETTY_NAME
```

El 12 dic 2026 esto destapó que la instancia creada no era la pedida: **1 OCPU y 12 GB sobre
Ubuntu 20.04**, no 2 OCPU y 16 GB sobre 24.04. El formulario de Oracle vuelve a su valor por
defecto (1 OCPU) si tocas el shape después de mover el deslizador, y la imagen por defecto no
siempre es la última LTS.

### Instalar Docker

En **Ubuntu 24.04** basta con los paquetes de la distribución:

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2
```

En **Ubuntu 20.04 (focal)** eso falla: `docker-compose-v2` no existe en sus repos, y sin el
plugin `compose` el paso 5 no corre. Hay que usar el repo oficial de Docker:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg --yes
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu focal stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
```

En los dos casos, al final:

```bash
sudo usermod -aG docker ubuntu
exit                                              # el grupo nuevo aplica al volver a entrar
```

Si no quieres salir y volver a entrar, `sudo docker ...` funciona desde el primer momento.

## Paso 4 — Subir los dos archivos del repo

Desde el Mac, en la carpeta del proyecto:

```bash
cd "/Users/thomasosorio/Documents/Proyecto F1 - Pit Wall de estrategia/F1"
scp -i ~/Downloads/ssh-key-*.key \
  scripts/docker-compose.granite.yml scripts/medir_ollama.py \
  ubuntu@IP_DEL_SERVIDOR:~/
```

`medir_ollama.py` usa **solo la librería estándar** (`urllib`, `json`, `time`): no hay que
instalar nada de Python en el servidor.

## Paso 5 — Levantar Ollama y bajar el modelo

De vuelta en el servidor:

```bash
docker compose -f docker-compose.granite.yml up -d
docker ps                                          # debe aparecer 'granite'
docker exec granite ollama pull ibm/granite4:tiny-h    # 4,2 GB, tarda unos minutos
docker exec granite ollama list
```

Si el `pull` dice *not found*, el tag cambió: mira los disponibles en
`https://ollama.com/library/granite4/tags` y pásale el nuevo al script como primer
argumento.

**Por qué no hay que abrir el puerto 11434 en el firewall de Oracle:** el compose ata el
puerto a `127.0.0.1`, así que solo es visible desde dentro del servidor. Ollama **no tiene
autenticación**, y un 11434 en una IP pública es alguien más usando tu GPU y tu cuota. El
acceso remoto, cuando llegue la etapa 4, va por túnel SSH:

```bash
ssh -N -L 11434:127.0.0.1:11434 ubuntu@IP_DEL_SERVIDOR
```

## Paso 6 — Medir

Desde el servidor, **no** por el túnel: el túnel agrega latencia de red a una medición que
es de CPU.

```bash
python3 medir_ollama.py
```

Tarda. La prueba 2 manda 80.000 caracteres en frío y en 2 OCPU de ARM eso puede ser varios
minutos — el `timeout` del script está en 2 horas por esa razón. Si prefieres no depender de
la sesión SSH:

```bash
python3 medir_ollama.py 2>&1 | tee medicion-granite-tiny.txt
```

### Si da OOM o se muere el contenedor

Baja el contexto: en `docker-compose.granite.yml`, `OLLAMA_CONTEXT_LENGTH` de `32768` a
`16384`, y `docker compose -f docker-compose.granite.yml up -d` otra vez. Si vuelve a pasar,
mide `ibm/granite4:micro-h` (3,19 B, 1,9 GB) y anota que tiny-h no cupo: **eso también es un
resultado**, y de los útiles.

## Paso 7 — Cerrar la etapa

1. Pega la salida completa en `docs/plan-de-ejecucion.md`, en «Resultado de la medición».
2. Aplica la regla de decisión, que quedó fijada **antes** de medir para que el resultado no
   la mueva:

| Si | Entonces |
|---|---|
| Prefill de 20k tokens **< 60 s** y generación **> 10 tok/s** | El nivel mecánico vive gratis en Oracle. La etapa 3 (port a BeeAI) apunta a Oracle. |
| Prefill de varios minutos | Oracle queda solo para tareas de un turno. La misión completa se va a Modal con vLLM (etapa 5). |

El script imprime el veredicto ya calculado, más la proyección de la misión de 10 turnos con
caché y sin caché. **La línea de la caché de prefijo es la que hay que leer primero**, porque
es la diferencia entre 100.000 y 550.000 tokens de prefill en la misma misión.

## Higiene, para que esto no cueste dinero ni se borre solo

- La VM gratis **no se apaga sola** y no genera costo mientras esté dentro de 2 OCPU / 12 GB.
- Apagar la instancia **no** libera cuota de OCPU-hora, pero tampoco hace falta apagarla.
- Oracle manda correos de «tu prueba termina en N días». No son una factura; el Always Free
  sigue después. Lo único que hay que atender es la advertencia de **exceso de A1**, si llegas
  a crear más instancias.
- Pon una alarma de presupuesto en US$1 (Billing → Budgets). Si alguna vez llega un correo de
  esa alarma, algo se salió del tier gratis y lo sabes el mismo día.
