#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Reproductor de música para la terminal (Audius API + pygame).

Controles
---------
  ↑ / ↓      moverse por la lista
  Enter      reproducir la canción seleccionada
  Espacio    pausar / reanudar
  ← / →      canción anterior / siguiente
  , / .      retroceder / adelantar 10 segundos
  /          buscar en Audius
  Tab        cambiar entre Resultados y Cola
  a          añadir el resultado seleccionado a la cola
  d / Supr   quitar la canción seleccionada de la cola
  q          salir

La app descarga cada canción (MP3) en una caché local la primera vez y luego
la reproduce con pygame. Así el avance/retroceso funciona de forma fiable.
"""

import json
import locale
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# pygame imprime un banner al importarse; lo silenciamos antes del import.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
try:
    import pygame  # noqa: E402
except ImportError:
    raise SystemExit(
        "Falta pygame.\n\n"
        "Lo más fácil es ejecutar ./iniciar.sh (crea el entorno e instala todo).\n"
        "O hazlo a mano:\n"
        "  python3 -m venv .venv\n"
        "  source .venv/bin/activate\n"
        "  pip install -r requirements.txt\n"
    )

import curses  # noqa: E402

# ---------------------------------------------------------------------------
# Configuración general
# ---------------------------------------------------------------------------

APP_NAME = "ReproductorTerminal"
API_BASE = "https://api.audius.co/v1"
USER_AGENT = "ReproductorTerminal/1.0 (proyecto educativo)"

CARPETA_CACHE = (
    Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    / "reproductor-terminal"
)

# Símbolos "bonitos" si la terminal usa UTF-8; si no, alternativas ASCII.
_utf8 = "UTF" in (locale.getpreferredencoding(False) or "").upper()
SIMBOLO_SONANDO = "▶" if _utf8 else ">"
SIMBOLO_PAUSA = "❚❚" if _utf8 else "||"
SIMBOLO_DESCARGANDO = "↓" if _utf8 else "v"
BARRA_LLENA = "█" if _utf8 else "#"
BARRA_VACIA = "░" if _utf8 else "-"
PUNTOS_SUSPENSIVOS = "…" if _utf8 else "..."


class ErrorAudius(Exception):
    """Error controlado al hablar con Audius o al descargar una canción."""


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def formatear_tiempo(segundos):
    """Convierte 83.4 en '1:23'."""
    segundos = max(0, int(segundos or 0))
    return f"{segundos // 60}:{segundos % 60:02d}"


def recortar(texto, ancho):
    """Corta un texto para que quepa en 'ancho' columnas."""
    texto = str(texto).replace("\n", " ").replace("\r", " ")
    if ancho <= 0:
        return ""
    if len(texto) <= ancho:
        return texto
    if ancho == 1:
        return PUNTOS_SUSPENSIVOS[0]
    return texto[: ancho - len(PUNTOS_SUSPENSIVOS)] + PUNTOS_SUSPENSIVOS


def barra_progreso(posicion, duracion, ancho):
    """Devuelve una barra tipo █████░░░░░."""
    if ancho <= 0:
        return ""
    if duracion <= 0:
        return BARRA_VACIA * ancho
    fraccion = max(0.0, min(1.0, posicion / duracion))
    llenos = int(round(fraccion * ancho))
    return BARRA_LLENA * llenos + BARRA_VACIA * (ancho - llenos)


def descripcion_track(track):
    """Texto 'Título · Artista' de una canción de Audius."""
    artista = (track.get("user") or {}).get("name") or "Artista desconocido"
    return f"{track.get('title', 'Sin título')}  ·  {artista}"


# ---------------------------------------------------------------------------
# Cliente de la API de Audius
# ---------------------------------------------------------------------------


def _peticion_json(ruta, parametros):
    """Hace un GET a la API y devuelve el JSON ya convertido en dict.

    Reintenta un par de veces los fallos de red puntuales (cortes, 5xx o
    límite de peticiones), que en Audius ocurren de vez en cuando.
    """
    parametros = dict(parametros)
    parametros["app_name"] = APP_NAME
    url = f"{API_BASE}{ruta}?{urllib.parse.urlencode(parametros)}"
    solicitud = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )

    for intento in range(3):
        try:
            with urllib.request.urlopen(solicitud, timeout=15) as respuesta:
                return json.loads(respuesta.read().decode("utf-8"))

        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise ErrorAudius("Audius no encontró ese contenido.") from None
            if error.code == 429:
                raise ErrorAudius(
                    "Demasiadas peticiones a Audius. Espera unos segundos."
                ) from None
            if error.code >= 500 and intento < 2:
                time.sleep(1.0)
                continue
            raise ErrorAudius(
                f"Audius respondió con un error HTTP {error.code}."
            ) from None

        except json.JSONDecodeError:
            raise ErrorAudius("Audius devolvió una respuesta que no se pudo leer.") from None

        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if intento < 2:
                time.sleep(1.0)
                continue
            motivo = getattr(error, "reason", None) or error
            raise ErrorAudius(
                f"No se pudo conectar con Audius ({motivo})."
            ) from None

    raise ErrorAudius("No se pudo conectar con Audius.")


def _solo_reproducibles(lista):
    """Filtra canciones que no se pueden escuchar por streaming."""
    resultado = []
    for track in lista or []:
        if not track.get("id") or not track.get("title"):
            continue
        if track.get("is_streamable") is False:
            continue
        acceso = track.get("access") or {}
        if acceso and acceso.get("stream") is False:
            continue
        resultado.append(track)
    return resultado


def buscar_canciones(texto, limite=30):
    """Busca canciones por texto libre en Audius."""
    datos = _peticion_json("/tracks/search", {"query": texto, "limit": limite})
    return _solo_reproducibles(datos.get("data", []))


def canciones_tendencia(limite=30):
    """Canciones populares del momento (para tener algo al arrancar)."""
    datos = _peticion_json("/tracks/trending", {"limit": limite})
    return _solo_reproducibles(datos.get("data", []))


def _nombre_cache(track):
    """Nombre de archivo seguro para guardar la canción."""
    identificador = "".join(
        caracter for caracter in str(track.get("id", ""))
        if caracter.isalnum() or caracter in "-_"
    )
    if not identificador:
        raise ErrorAudius("La canción no tiene un identificador válido.")
    return f"{identificador}.mp3"


def limpiar_cache(maximo=40):
    """Borra las descargas más antiguas para no llenar el disco."""
    try:
        archivos = sorted(
            CARPETA_CACHE.glob("*.mp3"),
            key=lambda ruta: ruta.stat().st_mtime,
            reverse=True,
        )
        for viejo in archivos[maximo:]:
            viejo.unlink(missing_ok=True)
        for parcial in CARPETA_CACHE.glob("*.part"):
            if time.time() - parcial.stat().st_mtime > 3600:
                parcial.unlink(missing_ok=True)
    except OSError:
        pass


def descargar_cancion(track, tarea=None):
    """
    Descarga el MP3 de una canción y devuelve su ruta local.

    Si ya está en la caché no vuelve a descargarla. 'tarea' (opcional) es el
    hilo que llama a esta función; actualizamos su atributo 'progreso' para
    poder dibujar un porcentaje en la interfaz.
    """
    CARPETA_CACHE.mkdir(parents=True, exist_ok=True)
    destino = CARPETA_CACHE / _nombre_cache(track)

    # Caché: si ya existe y parece un MP3 completo, no descargamos de nuevo.
    if destino.exists() and destino.stat().st_size > 20_000:
        if tarea is not None:
            tarea.progreso = 1.0
        return destino

    parametros = urllib.parse.urlencode({"app_name": APP_NAME})
    identificador = urllib.parse.quote(str(track["id"]), safe="")
    url = f"{API_BASE}/tracks/{identificador}/stream?{parametros}"
    solicitud = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "audio/mpeg,*/*"},
    )
    parcial = destino.with_suffix(".part")
    parcial.unlink(missing_ok=True)

    try:
        with urllib.request.urlopen(solicitud, timeout=30) as respuesta:
            tipo = (respuesta.headers.get("Content-Type") or "").lower()
            if "json" in tipo or "mpegurl" in tipo or "text/" in tipo:
                raise ErrorAudius("Audius no ofrece esta canción para escucharla.")

            try:
                total = int(respuesta.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0

            descargado = 0
            with open(parcial, "wb") as archivo:
                while True:
                    bloque = respuesta.read(64 * 1024)
                    if not bloque:
                        break
                    archivo.write(bloque)
                    descargado += len(bloque)
                    if tarea is not None and total > 0:
                        tarea.progreso = min(0.99, descargado / total)

        if not parcial.exists() or parcial.stat().st_size < 20_000:
            raise ErrorAudius("La descarga quedó incompleta.")

        parcial.replace(destino)

    except urllib.error.HTTPError as error:
        parcial.unlink(missing_ok=True)
        if error.code == 404:
            raise ErrorAudius(
                "Esa canción no está disponible para streaming en Audius."
            ) from None
        raise ErrorAudius(f"Error HTTP {error.code} al descargar la canción.") from None
    except ErrorAudius:
        parcial.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        parcial.unlink(missing_ok=True)
        motivo = getattr(error, "reason", error)
        raise ErrorAudius(f"No se pudo descargar la canción ({motivo}).") from None

    if tarea is not None:
        tarea.progreso = 1.0
    limpiar_cache()
    return destino


# ---------------------------------------------------------------------------
# Reproductor (envoltorio de pygame.mixer.music)
# ---------------------------------------------------------------------------


class Reproductor:
    """Mantiene la cola, la canción actual y el estado de pygame.mixer."""

    def __init__(self):
        pygame.mixer.init()
        pygame.mixer.music.set_volume(0.85)

        self.cola = []          # lista de dicts de Audius
        self.indice = -1        # posición dentro de la cola
        self.pausado = False
        self.cargada = False    # ¿hay un MP3 cargado en pygame?
        self.duracion = 0.0
        self.pos_base = 0.0     # posición en el instante 't0' (o al pausar)
        self.t0 = 0.0           # time.monotonic() del último play/reanudación

    @property
    def actual(self):
        if 0 <= self.indice < len(self.cola):
            return self.cola[self.indice]
        return None

    def cargar(self, ruta, track):
        """Carga un MP3 local y empieza a reproducirlo."""
        pygame.mixer.music.load(str(ruta))
        pygame.mixer.music.play()
        self.duracion = float(track.get("duration") or 0)
        self.pos_base = 0.0
        self.t0 = time.monotonic()
        self.pausado = False
        self.cargada = True

    def posicion(self):
        """Segundos transcurridos de la canción actual."""
        if not self.cargada:
            return 0.0
        posicion = self.pos_base
        if not self.pausado:
            posicion += time.monotonic() - self.t0
        if self.duracion > 0:
            posicion = min(posicion, self.duracion)
        return max(0.0, posicion)

    def pausar_o_reanudar(self):
        if not self.cargada:
            return
        if self.pausado:
            pygame.mixer.music.unpause()
            self.t0 = time.monotonic()
            self.pausado = False
        else:
            self.pos_base = self.posicion()
            pygame.mixer.music.pause()
            self.pausado = True

    def mover(self, segundos):
        """Adelanta (positivo) o retrocede (negativo) 'segundos'."""
        if not self.cargada:
            return
        objetivo = self.posicion() + segundos
        if self.duracion > 0:
            objetivo = min(objetivo, max(0.0, self.duracion - 1.0))
        objetivo = max(0.0, objetivo)

        # set_pos funciona con MP3 en pygame-ce/SDL_mixer, incluso en pausa.
        try:
            pygame.mixer.music.set_pos(objetivo)
        except pygame.error:
            pass

        self.pos_base = objetivo
        if not self.pausado:
            self.t0 = time.monotonic()

    def termino(self):
        """True cuando la canción actual ha llegado al final."""
        if not self.cargada or self.pausado:
            return False
        if self.duracion > 0 and self.posicion() >= self.duracion - 0.25:
            return True
        # Respaldo: si el MP3 real es más corto que la duración de la API.
        if time.monotonic() - self.t0 > 1.0 and not pygame.mixer.music.get_busy():
            return True
        return False

    def detener(self):
        pygame.mixer.music.stop()
        self.cargada = False
        self.pausado = False
        self.pos_base = 0.0
        self.duracion = 0.0

    def cerrar(self):
        try:
            pygame.mixer.music.stop()
            pygame.mixer.quit()
        except pygame.error:
            pass


# ---------------------------------------------------------------------------
# Tareas en segundo plano (para que la interfaz no se congele)
# ---------------------------------------------------------------------------


class Tarea(threading.Thread):
    """Ejecuta una función en un hilo y guarda resultado, error y progreso."""

    def __init__(self, funcion, tipo):
        super().__init__(daemon=True)
        self.funcion = funcion  # se llama como funcion(tarea)
        self.tipo = tipo        # "tendencia", "busqueda" o "descarga"
        self.progreso = 0.0
        self.resultado = None
        self.error = None
        self.terminada = False

    def run(self):
        try:
            self.resultado = self.funcion(self)
        except Exception as error:  # mostramos el error en la interfaz
            self.error = error
        finally:
            self.terminada = True


# ---------------------------------------------------------------------------
# Interfaz de terminal con curses
# ---------------------------------------------------------------------------


class App:
    def __init__(self, pantalla, reproductor):
        self.pantalla = pantalla
        self.rep = reproductor

        # Estado de la interfaz
        self.vista = "resultados"       # "resultados" o "cola"
        self.resultados = []
        self.ultima_busqueda = ""
        self.sel_res = 0
        self.sel_cola = 0

        self.buscando = False
        self.texto_busqueda = ""

        self.tarea = None
        self.track_pendiente = None
        self.mensaje = "Cargando canciones populares de Audius..."
        self.mensaje_error = False

        self._configurar_curses()
        self._iniciar_tendencia()

    # -- configuración y utilidades de dibujo -------------------------------

    def _configurar_curses(self):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.pantalla.keypad(True)
        self.pantalla.timeout(150)  # get_wch() espera 150 ms y luego redibuja

        self.attr_titulo = curses.A_BOLD
        self.attr_aviso = curses.A_BOLD
        self.attr_error = curses.A_BOLD
        self.attr_dim = curses.A_DIM
        self.attr_cyan = curses.A_BOLD
        self.attr_verde = curses.A_BOLD

        try:
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            curses.init_pair(3, curses.COLOR_YELLOW, -1)
            curses.init_pair(4, curses.COLOR_RED, -1)
            self.attr_titulo = curses.color_pair(1) | curses.A_BOLD
            self.attr_cyan = curses.color_pair(1) | curses.A_BOLD
            self.attr_verde = curses.color_pair(2) | curses.A_BOLD
            self.attr_aviso = curses.color_pair(3) | curses.A_BOLD
            self.attr_error = curses.color_pair(4) | curses.A_BOLD
        except curses.error:
            pass

    def escribir(self, fila, columna, texto, atributo=0):
        alto, ancho = self.pantalla.getmaxyx()
        if fila < 0 or fila >= alto or columna < 0 or columna >= ancho:
            return
        texto = recortar(texto, ancho - columna)
        if not texto:
            return
        try:
            self.pantalla.addstr(fila, columna, texto, atributo)
        except curses.error:
            pass  # escribir en la última celda puede lanzar error

    def escribir_derecha(self, fila, texto, atributo=0, margen=1):
        alto, ancho = self.pantalla.getmaxyx()
        texto = recortar(texto, max(0, ancho - 2 * margen))
        columna = max(0, ancho - margen - len(texto))
        self.escribir(fila, columna, texto, atributo)

    def lista_actual(self):
        return self.resultados if self.vista == "resultados" else self.rep.cola

    def seleccion_actual(self):
        return self.sel_res if self.vista == "resultados" else self.sel_cola

    def fijar_seleccion(self, valor):
        if self.vista == "resultados":
            self.sel_res = valor
        else:
            self.sel_cola = valor

    # -- tareas ------------------------------------------------------------

    def _iniciar_tendencia(self):
        self.tarea = Tarea(lambda tarea: canciones_tendencia(30), "tendencia")
        self.tarea.start()

    def _iniciar_busqueda(self, texto):
        if self.tarea is not None:
            self.mensaje = "Espera a que termine la operación actual..."
            return
        self.ultima_busqueda = texto
        self.vista = "resultados"
        self.mensaje = f"Buscando «{texto}» en Audius..."
        self.mensaje_error = False
        self.tarea = Tarea(lambda tarea: buscar_canciones(texto, 30), "busqueda")
        self.tarea.start()

    def _iniciar_reproduccion(self, track):
        """Encola (si hace falta) y descarga la canción; luego la reproduce."""
        if self.tarea is not None:
            self.mensaje = "Espera a que termine la operación actual..."
            return

        indice = next(
            (i for i, guardada in enumerate(self.rep.cola)
             if guardada.get("id") == track.get("id")),
            None,
        )
        if indice is None:
            self.rep.cola.append(track)
            indice = len(self.rep.cola) - 1

        # Ojo: no cambiamos rep.indice todavía. Así la interfaz sigue
        # mostrando la canción que realmente está sonando hasta que el MP3
        # nuevo termine de descargarse y se cargue en pygame.
        self.sel_cola = indice
        self.track_pendiente = track
        self.mensaje = f"Descargando «{track.get('title', 'canción')}»..."
        self.mensaje_error = False

        self.tarea = Tarea(
            lambda tarea: descargar_cancion(track, tarea),
            "descarga",
        )
        self.tarea.start()

    def _procesar_tareas(self):
        if self.tarea is None or not self.tarea.terminada:
            return

        tarea = self.tarea
        self.tarea = None

        if tarea.error is not None:
            self.mensaje = str(tarea.error)
            self.mensaje_error = True
            self.track_pendiente = None
            return

        self.mensaje_error = False

        if tarea.tipo in ("tendencia", "busqueda"):
            self.resultados = tarea.resultado or []
            self.sel_res = 0
            if self.resultados:
                if tarea.tipo == "busqueda":
                    self.mensaje = (
                        f"{len(self.resultados)} canciones para "
                        f"«{self.ultima_busqueda}». Enter para reproducir."
                    )
                else:
                    self.mensaje = (
                        f"{len(self.resultados)} canciones populares. "
                        "Enter para reproducir."
                    )
            else:
                self.mensaje = "No se encontraron canciones reproducibles."
            return

        if tarea.tipo == "descarga":
            track = self.track_pendiente
            self.track_pendiente = None
            if track is None:
                return

            indice = next(
                (i for i, guardada in enumerate(self.rep.cola)
                 if guardada.get("id") == track.get("id")),
                None,
            )
            if indice is None:
                self.mensaje = "La canción descargada ya no está en la cola."
                return

            self.rep.indice = indice
            self.sel_cola = indice
            try:
                self.rep.cargar(tarea.resultado, track)
                self.mensaje = f"Reproduciendo «{track.get('title', 'canción')}»."
            except pygame.error as error:
                self.mensaje = f"pygame no pudo reproducir el MP3: {error}"
                self.mensaje_error = True

    # -- lógica de reproducción --------------------------------------------

    def _reproducir_en_cola(self, indice):
        if not (0 <= indice < len(self.rep.cola)):
            return
        self.sel_cola = indice
        self._iniciar_reproduccion(self.rep.cola[indice])

    def _siguiente(self, automatico=False):
        if not self.rep.cola:
            return
        if self.rep.indice < 0:
            self._reproducir_en_cola(0)
            return
        if self.rep.indice >= len(self.rep.cola) - 1:
            if automatico:
                self.rep.detener()
                self.mensaje = "Fin de la cola. Busca más música con /."
            else:
                self.mensaje = "Ya estás en la última canción de la cola."
            return
        self._reproducir_en_cola(self.rep.indice + 1)

    def _anterior(self):
        if not self.rep.cola:
            return
        if self.rep.indice > 0:
            self._reproducir_en_cola(self.rep.indice - 1)
        elif self.rep.cargada:
            self.rep.mover(-10_000)
            self.mensaje = "Reiniciando la canción..."
        else:
            self._reproducir_en_cola(0)

    def _anadir_a_cola(self, track):
        if any(guardada.get("id") == track.get("id") for guardada in self.rep.cola):
            self.mensaje = "Esa canción ya está en la cola."
            return
        self.rep.cola.append(track)
        self.sel_cola = len(self.rep.cola) - 1
        self.mensaje = f"Añadida a la cola: «{track.get('title', 'canción')}»."

    def _quitar_de_cola(self):
        if self.vista != "cola":
            self.mensaje = "Cambia a la pestaña Cola (Tab) para quitar canciones."
            return
        if not self.rep.cola:
            return

        indice = self.sel_cola
        track = self.rep.cola[indice]
        del self.rep.cola[indice]

        if indice < self.rep.indice:
            self.rep.indice -= 1
        elif indice == self.rep.indice:
            self.rep.detener()
            self.rep.indice = -1
            self.mensaje = (
                f"Quitada «{track.get('title', 'canción')}». "
                "La reproducción se detuvo."
            )
        else:
            self.mensaje = f"Quitada de la cola: «{track.get('title', 'canción')}»."

        if not self.rep.cola:
            self.sel_cola = 0
        else:
            self.sel_cola = min(indice, len(self.rep.cola) - 1)

    def _comprobar_fin(self):
        # Mientras se descarga otra canción no avanzamos automáticamente.
        if self.tarea is not None:
            return
        if self.rep.termino():
            self._siguiente(automatico=True)

    # -- entrada de teclado -------------------------------------------------

    def _manejar_busqueda(self, tecla):
        if tecla == "\x1b":  # Esc
            self.buscando = False
            self.texto_busqueda = ""
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            return

        if tecla in ("\n", "\r", curses.KEY_ENTER):
            texto = self.texto_busqueda.strip()
            self.buscando = False
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            if texto:
                self._iniciar_busqueda(texto)
            return

        if tecla in (curses.KEY_BACKSPACE, "\x7f", "\b", 127, 8):
            self.texto_busqueda = self.texto_busqueda[:-1]
            return

        if isinstance(tecla, str) and tecla.isprintable():
            if len(self.texto_busqueda) < 60:
                self.texto_busqueda += tecla

    def _manejar_tecla(self, tecla):
        """Devuelve False para salir."""
        if self.buscando:
            self._manejar_busqueda(tecla)
            return True

        if tecla in ("q", "Q"):
            return False

        if tecla == "/":
            if self.tarea is not None:
                self.mensaje = "Espera a que termine la operación actual..."
                return True
            self.buscando = True
            self.texto_busqueda = ""
            try:
                curses.curs_set(1)
            except curses.error:
                pass
            return True

        if tecla == " ":
            self.rep.pausar_o_reanudar()
            if self.rep.cargada:
                self.mensaje = (
                    "Pausado. Espacio para continuar."
                    if self.rep.pausado
                    else "Reproduciendo."
                )
            return True

        if tecla in (curses.KEY_RIGHT,):
            self._siguiente()
            return True

        if tecla in (curses.KEY_LEFT,):
            self._anterior()
            return True

        if tecla in (".", ">"):
            self.rep.mover(10)
            return True

        if tecla in (",", "<"):
            self.rep.mover(-10)
            return True

        if tecla in (curses.KEY_UP, "k", "K"):
            self.fijar_seleccion(max(0, self.seleccion_actual() - 1))
            return True

        if tecla in (curses.KEY_DOWN, "j", "J"):
            self.fijar_seleccion(
                min(max(0, len(self.lista_actual()) - 1), self.seleccion_actual() + 1)
            )
            return True

        if tecla in ("\t", curses.KEY_BTAB):
            self.vista = "cola" if self.vista == "resultados" else "resultados"
            self.mensaje = (
                "Pestaña Cola de reproducción."
                if self.vista == "cola"
                else "Pestaña Resultados de búsqueda."
            )
            return True

        if tecla in ("\n", "\r", curses.KEY_ENTER):
            lista = self.lista_actual()
            if not lista:
                self.mensaje = "No hay canciones en esta lista."
            elif self.vista == "resultados":
                self._iniciar_reproduccion(lista[self.sel_res])
            else:
                self._reproducir_en_cola(self.sel_cola)
            return True

        if tecla in ("a", "A"):
            if self.vista == "resultados" and self.resultados:
                self._anadir_a_cola(self.resultados[self.sel_res])
            else:
                self.mensaje = "Selecciona una canción en Resultados para añadirla."
            return True

        if tecla in ("d", "D", curses.KEY_DC):
            self._quitar_de_cola()
            return True

        return True

    # -- dibujo -------------------------------------------------------------

    def _dibujar_encabezado(self, ancho):
        self.escribir(0, 1, "♪ REPRODUCTOR TERMINAL", self.attr_titulo)
        self.escribir_derecha(0, "Audius API + pygame", self.attr_dim, margen=2)

        # Pestañas
        res = f" Resultados ({len(self.resultados)}) "
        cola = f" Cola ({len(self.rep.cola)}) "
        attr_res = curses.A_REVERSE if self.vista == "resultados" else 0
        attr_cola = curses.A_REVERSE if self.vista == "cola" else 0
        self.escribir(1, 1, res, attr_res)
        self.escribir(1, 1 + len(res) + 1, cola, attr_cola)

        if self.vista == "resultados":
            if self.ultima_busqueda:
                subtitulo = f'Resultados para «{self.ultima_busqueda}»'
            else:
                subtitulo = "Canciones populares de Audius"
        else:
            subtitulo = "Cola de reproducción"
        self.escribir(2, 1, subtitulo, self.attr_dim)

    def _dibujar_lista(self, alto, ancho):
        lista = self.lista_actual()
        seleccion = self.seleccion_actual()
        inicio = 3
        visibles = max(0, alto - 12)

        if not lista:
            if self.vista == "resultados":
                self.escribir(
                    inicio + 1, 3,
                    "No hay resultados. Pulsa / y escribe el nombre de una canción.",
                    self.attr_dim,
                )
            else:
                self.escribir(
                    inicio + 1, 3,
                    "La cola está vacía. Busca música con / y pulsa Enter.",
                    self.attr_dim,
                )
            return

        seleccion = max(0, min(seleccion, len(lista) - 1))
        self.fijar_seleccion(seleccion)
        desplazamiento = max(0, seleccion - visibles + 1)

        for fila in range(visibles):
            indice = desplazamiento + fila
            if indice >= len(lista):
                break
            track = lista[indice]

            es_actual = (
                self.vista == "cola"
                and indice == self.rep.indice
                and self.rep.cargada
            )
            es_seleccionada = indice == seleccion
            es_pendiente = (
                self.track_pendiente is not None
                and track.get("id") == self.track_pendiente.get("id")
            )

            if es_actual:
                prefijo = SIMBOLO_PAUSA if self.rep.pausado else SIMBOLO_SONANDO
            elif es_pendiente:
                prefijo = SIMBOLO_DESCARGANDO
            else:
                prefijo = " "

            duracion = formatear_tiempo(track.get("duration"))
            disponible = max(0, ancho - 4)
            izquierda = f"{prefijo} {descripcion_track(track)}"
            izquierda = recortar(izquierda, max(0, disponible - len(duracion) - 2))
            linea = " " + izquierda.ljust(max(0, disponible - len(duracion))) + duracion + " "
            linea = recortar(linea, max(0, ancho - 1))

            atributo = 0
            if es_actual:
                atributo |= self.attr_verde
            if es_seleccionada:
                atributo |= curses.A_REVERSE

            self.escribir(inicio + fila, 0, linea, atributo)

    def _dibujar_reproductor(self, alto, ancho):
        # Solo mostramos canción cuando hay un MP3 cargado de verdad.
        track = self.rep.actual if self.rep.cargada else None

        # Línea "Sonando"
        if track is not None:
            estado = SIMBOLO_PAUSA if self.rep.pausado else SIMBOLO_SONANDO
            self.escribir(
                alto - 7, 1,
                f"{estado} {descripcion_track(track)}",
                self.attr_verde if not self.rep.pausado else self.attr_aviso,
            )
        else:
            self.escribir(alto - 7, 1, "Nada sonando todavía.", self.attr_dim)

        # Barra de progreso
        posicion = self.rep.posicion()
        duracion = self.rep.duracion
        ancho_barra = max(10, ancho - 18)
        barra = barra_progreso(posicion, duracion, ancho_barra)
        texto_progreso = (
            f"  {formatear_tiempo(posicion)} {barra} "
            f"{formatear_tiempo(duracion)}"
        )
        self.escribir(alto - 6, 0, texto_progreso, self.attr_cyan)

        # Mensaje / estado de la tarea
        if self.tarea is not None:
            if self.tarea.tipo == "descarga":
                titulo = "canción"
                if self.track_pendiente is not None:
                    titulo = self.track_pendiente.get("title", "canción")
                porcentaje = int(self.tarea.progreso * 100)
                texto = f"Descargando «{titulo}»"
                if porcentaje > 0:
                    texto += f"... {porcentaje} %"
                else:
                    texto += "..."
            elif self.tarea.tipo == "busqueda":
                texto = f"Buscando «{self.ultima_busqueda}»..."
            else:
                texto = "Cargando canciones populares..."
            self.escribir(alto - 5, 1, "» " + texto, self.attr_aviso)
        else:
            atributo = self.attr_error if self.mensaje_error else 0
            self.escribir(alto - 5, 1, "» " + self.mensaje, atributo)

    def _dibujar_ayuda(self, alto, ancho):
        self.escribir(
            alto - 3, 1,
            "Espacio: pausa   ←/→: canción anterior/siguiente   ,/.: -/+ 10 s",
            self.attr_dim,
        )
        self.escribir(
            alto - 2, 1,
            "Enter: reproducir   /: buscar   Tab: panel   a: añadir   d: quitar   q: salir",
            self.attr_dim,
        )

        if self.buscando:
            etiqueta = "Buscar: "
            disponible = max(1, ancho - len(etiqueta) - 2)
            mostrado = self.texto_busqueda[-disponible:]
            linea = etiqueta + mostrado
            self.escribir(alto - 1, 1, linea, self.attr_cyan)
            try:
                self.pantalla.move(alto - 1, min(ancho - 2, 1 + len(linea)))
            except curses.error:
                pass
        else:
            self.escribir(
                alto - 1, 1,
                "Pulsa / para buscar en Audius.",
                self.attr_dim,
            )

    def dibujar(self):
        alto, ancho = self.pantalla.getmaxyx()
        self.pantalla.erase()

        if alto < 16 or ancho < 54:
            self.escribir(
                max(0, alto // 2), 2,
                "La terminal es demasiado pequeña (mínimo 54x16).",
                self.attr_aviso,
            )
            self.pantalla.refresh()
            return

        self._dibujar_encabezado(ancho)
        self._dibujar_lista(alto, ancho)

        self.escribir(alto - 8, 0, "─" * max(0, ancho - 1), self.attr_dim)
        self._dibujar_reproductor(alto, ancho)
        self.escribir(alto - 4, 0, "─" * max(0, ancho - 1), self.attr_dim)
        self._dibujar_ayuda(alto, ancho)

        self.pantalla.refresh()

    # -- bucle principal ----------------------------------------------------

    def ejecutar(self):
        while True:
            self._procesar_tareas()
            self._comprobar_fin()
            self.dibujar()

            try:
                tecla = self.pantalla.get_wch()
            except curses.error:
                continue

            if tecla == -1:
                continue

            if not self._manejar_tecla(tecla):
                break


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------


def ejecutar_interfaz(pantalla, reproductor):
    """curses.wrapper llama a esta función con la pantalla ya preparada."""
    App(pantalla, reproductor).ejecutar()


def main():
    try:
        reproductor = Reproductor()
    except pygame.error as error:
        print("No se pudo iniciar el audio:", error)
        print()
        print("Comprueba que PulseAudio/PipeWire funciona correctamente. También puedes probar:")
        print("  SDL_AUDIODRIVER=alsa python3 reproductor.py")
        return 1

    try:
        curses.wrapper(ejecutar_interfaz, reproductor)
    except KeyboardInterrupt:
        pass
    finally:
        reproductor.cerrar()

    print("Reproductor cerrado. ¡Hasta la próxima!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
