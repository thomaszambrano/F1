"""
Caché de respuestas de OpenF1 en Redis, con respaldo en memoria.

Por qué existe: el plan gratuito de OpenF1 da 30 peticiones por minuto y una temporada
completa son ~145. La caché anterior vivía en un diccionario del proceso, así que cada
corrida del agente volvía a pagar ese peaje desde cero. Redis es un proceso aparte: la
caché sobrevive entre corridas.

Decisiones de diseño:

  - **Nada de disco.** `scripts/docker-compose.redis.yml` arranca Redis con
    `--save "" --appendonly no`: sin snapshot RDB ni AOF, y sin volumen. La caché es
    puramente RAM y se pierde si el contenedor se reinicia. Es lo pedido, y el costo es
    conocido: tras un reinicio, la primera temporada se vuelve a descargar.
  - **Sin vencimiento para datos de carreras pasadas, PERO no para la de ayer.** La vuelta 14
    de Imola 2024 no va a cambiar nunca; la de una carrera que terminó hace tres horas sí,
    porque OpenF1 sigue completando datos después de la bandera a cuadros. Guardar eso para
    siempre congela una versión incompleta, que es peor que no tener caché: no se nota. Por eso
    el vencimiento depende de la ANTIGÜEDAD DE LA SESIÓN, no del endpoint: menos de 48 h desde
    `date_end` (o fecha futura) vence en 1 h. `sessions` y `meetings` vencen siempre a las 24 h,
    porque durante una temporada en curso aparecen sesiones nuevas.
  - **Nunca rompe el servidor MCP.** Si Redis no está, se avisa UNA vez por stderr y se
    sigue con el diccionario en memoria de siempre. Una herramienta no debe fallar porque
    falte la caché.
  - **JSON, y gzip por encima de 8 KB** (un prefijo de un byte dice cuál de los dos es):
    las ~1.300 filas de `laps` de una carrera bajan de unos 400 KB a unos 40 KB, así que
    una temporada entera cabe en pocos MB de RAM.

Variables de entorno (ver `.env.example`):
    REDIS_URL   redis://localhost:6379/0 por defecto
    F1_CACHE    0 para apagar Redis y usar solo memoria (útil para medir sin caché)

Operación, sin agente y sin gastar tokens:
    uv run cache.py estado      # backend, llaves guardadas, RAM usada
    uv run cache.py vaciar      # borra solo las llaves de OpenF1 (prefijo openf1:v1:)
"""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

PREFIJO = "openf1:v1:"
TTL_LISTADOS = 24 * 3600      # sessions y meetings: crecen durante la temporada en curso
TTL_HISTORICO = 0             # el resto: datos de una sesión ya corrida, inmutables
TTL_RECIENTE = 3600           # sesión de hace menos de 48 h: OpenF1 todavía la está completando
VENTANA_FRESCA = 48 * 3600
UMBRAL_GZIP = 8 * 1024        # por debajo de esto, comprimir no paga
ENDPOINTS_QUE_VENCEN = {"sessions", "meetings"}

_MARCA_JSON = b"J"
_MARCA_GZIP = b"Z"


def recien_corrida(fin_sesion: str | None) -> bool:
    """¿La sesión terminó hace menos de 48 h, o todavía no termina?

    Sin fecha devuelve False: el que llama no sabe de qué sesión es el dato, y para
    datos históricos —que son casi todos— no vencer es lo correcto.
    """
    if not fin_sesion:
        return False
    try:
        fin = datetime.fromisoformat(str(fin_sesion))
    except (TypeError, ValueError):
        return False
    if fin.tzinfo is None:
        fin = fin.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - fin).total_seconds() < VENTANA_FRESCA


def ttl_de(endpoint: str, fin_sesion: str | None = None) -> int:
    """Segundos de vida de la entrada. 0 = sin vencimiento."""
    if endpoint in ENDPOINTS_QUE_VENCEN:
        return TTL_LISTADOS
    return TTL_RECIENTE if recien_corrida(fin_sesion) else TTL_HISTORICO


def _empacar(filas: Any) -> bytes:
    crudo = json.dumps(filas, ensure_ascii=False, default=str).encode("utf-8")
    if len(crudo) < UMBRAL_GZIP:
        return _MARCA_JSON + crudo
    return _MARCA_GZIP + gzip.compress(crudo, compresslevel=6)


def _desempacar(dato: bytes) -> Any:
    marca, cuerpo = dato[:1], dato[1:]
    if marca == _MARCA_GZIP:
        cuerpo = gzip.decompress(cuerpo)
    elif marca != _MARCA_JSON:
        raise ValueError("entrada de caché con formato desconocido")
    return json.loads(cuerpo.decode("utf-8"))


class Cache:
    """Caché de llave/valor para respuestas de OpenF1. Redis si está; si no, memoria."""

    def __init__(self, url: str | None = None, usar_redis: bool | None = None) -> None:
        self.url = url or os.getenv("REDIS_URL") or "redis://localhost:6379/0"
        if usar_redis is None:
            usar_redis = os.getenv("F1_CACHE", "1").strip().lower() not in ("0", "no", "false", "off")
        self._usar_redis = usar_redis
        self._redis: Any = None
        self._caido = False          # ya se avisó y no se vuelve a intentar en esta corrida
        self._memoria: dict[str, Any] = {}
        self.aciertos = 0
        self.aciertos_memoria = 0
        self.fallos = 0
        self.guardados = 0
        self.bytes_guardados = 0

    # ---- conexión ---------------------------------------------------------

    @property
    def backend(self) -> str:
        if not self._usar_redis:
            return "memoria (F1_CACHE=0)"
        if self._caido:
            return "memoria (Redis no respondió)"
        return "redis" if self._redis is not None else "redis (sin conectar aún)"

    async def _cliente(self) -> Any:
        """Conexión perezosa. Devuelve None si Redis no está disponible."""
        if not self._usar_redis or self._caido:
            return None
        if self._redis is not None:
            return self._redis
        try:
            from redis.asyncio import Redis
        except ImportError:
            self._avisar("la librería 'redis' no está instalada (uv sync)")
            return None
        try:
            cliente = Redis.from_url(
                self.url, socket_connect_timeout=1.5, socket_timeout=3.0, health_check_interval=30
            )
            await cliente.ping()
        except Exception as e:  # noqa: BLE001 — cualquier fallo de Redis degrada a memoria, no rompe
            self._avisar(f"{type(e).__name__} al conectar a {self.url}")
            return None
        self._redis = cliente
        return cliente

    def _avisar(self, detalle: str) -> None:
        self._caido = True
        print(
            f"[caché] Redis no disponible ({detalle}). Se sigue con caché en memoria, que muere "
            f"con el proceso. Para levantarlo: docker compose -f scripts/docker-compose.redis.yml up -d",
            file=sys.stderr,
        )

    # ---- uso --------------------------------------------------------------

    async def obtener(self, clave: str) -> Any | None:
        if clave in self._memoria:
            self.aciertos += 1
            self.aciertos_memoria += 1
            return self._memoria[clave]
        cliente = await self._cliente()
        if cliente is not None:
            try:
                dato = await cliente.get(PREFIJO + clave)
                if dato is not None:
                    filas = _desempacar(dato)
                    self._memoria[clave] = filas      # segundo nivel: no desempacar dos veces
                    self.aciertos += 1
                    return filas
            except Exception as e:  # noqa: BLE001
                self._avisar(f"{type(e).__name__} al leer")
        self.fallos += 1
        return None

    async def guardar(
        self, clave: str, filas: Any, endpoint: str = "", fin_sesion: str | None = None
    ) -> None:
        self._memoria[clave] = filas
        cliente = await self._cliente()
        if cliente is None:
            return
        try:
            dato = _empacar(filas)
            ttl = ttl_de(endpoint, fin_sesion)
            await cliente.set(PREFIJO + clave, dato, ex=ttl or None)
            self.guardados += 1
            self.bytes_guardados += len(dato)
        except Exception as e:  # noqa: BLE001
            self._avisar(f"{type(e).__name__} al escribir")

    def resumen(self) -> dict[str, Any]:
        """Para el informe de una herramienta: cuántas peticiones se ahorraron."""
        return {
            "backend": self.backend,
            "aciertos": self.aciertos,
            "fallos": self.fallos,
            "guardados": self.guardados,
            "kb_escritos": round(self.bytes_guardados / 1024, 1),
        }

    async def estado(self) -> dict[str, Any]:
        cliente = await self._cliente()  # antes del resumen, para que 'backend' ya esté resuelto
        datos = self.resumen() | {"url": self.url, "llaves_en_memoria": len(self._memoria)}
        if cliente is None:
            return datos
        try:
            llaves = [k async for k in cliente.scan_iter(match=PREFIJO + "*", count=500)]
            info = await cliente.info("memory")
            datos |= {
                "llaves_en_redis": len(llaves),
                "ram_usada": info.get("used_memory_human"),
                "persistencia_en_disco": await self._persistencia(cliente),
            }
        except Exception as e:  # noqa: BLE001
            datos["error"] = f"{type(e).__name__}"
        return datos

    async def _persistencia(self, cliente: Any) -> str:
        """Confirma que Redis no esté escribiendo en disco (es el punto de este diseño)."""
        try:
            save = (await cliente.config_get("save")).get("save", "")
            aof = (await cliente.config_get("appendonly")).get("appendonly", "no")
        except Exception:  # noqa: BLE001
            return "no se pudo consultar"
        if save.strip() or aof == "yes":
            return f"SÍ escribe en disco (save='{save}', appendonly={aof})"
        return "no (solo RAM)"

    async def vaciar(self) -> int:
        self._memoria.clear()
        cliente = await self._cliente()
        if cliente is None:
            return 0
        borradas = 0
        try:
            async for llave in cliente.scan_iter(match=PREFIJO + "*", count=500):
                await cliente.delete(llave)
                borradas += 1
        except Exception as e:  # noqa: BLE001
            self._avisar(f"{type(e).__name__} al borrar")
        return borradas

    async def cerrar(self) -> None:
        if self._redis is not None:
            try:
                await self._redis.aclose()
            except Exception:  # noqa: BLE001
                pass
            self._redis = None


CACHE = Cache()  # una sola instancia por proceso: la comparten todas las herramientas


async def _cli(argumentos: list[str]) -> int:
    comando = (argumentos[0] if argumentos else "estado").lower()
    if comando == "estado":
        print(json.dumps(await CACHE.estado(), ensure_ascii=False, indent=1))
    elif comando == "vaciar":
        print(f"{await CACHE.vaciar()} llaves borradas del prefijo {PREFIJO}")
    else:
        print("Uso: uv run cache.py [estado|vaciar]")
        return 1
    await CACHE.cerrar()
    return 0


if __name__ == "__main__":
    try:
        from dotenv import load_dotenv
        from pathlib import Path

        load_dotenv(Path(__file__).resolve().parent / ".env")
    except ImportError:
        pass
    sys.exit(asyncio.run(_cli(sys.argv[1:])))
