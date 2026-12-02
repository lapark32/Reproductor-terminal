# Reproductor Terminal 🎧

Un reproductor de música para la terminal escrito en Python. Busca canciones
en la **API pública de Audius**, las descarga y las reproduce con **pygame**.
La interfaz está hecha con `curses`, así que funciona sin abrir ninguna
ventana: todo ocurre en la terminal.

Probado en Linux con Python 3.14 y pygame-ce 2.5 (pensado para **Kali Linux**).

---

## Funciones

- 🔎 Buscador de canciones de Audius (por título o artista).
- ▶️ Reproducir, pausar y reanudar.
- ⏩ Adelantar 10 segundos y ⏪ retroceder 10 segundos.
- ⬅️➡️ Cambiar de canción con las flechas izquierda/derecha.
- 📃 Cola de reproducción: añadir canciones, ver cuál suena y quitarlas.
- ⏭️ Al terminar una canción pasa sola a la siguiente de la cola.
- 💾 Caché local: la segunda vez que suena una canción no se descarga otra vez.
- 🌐 Al arrancar carga las canciones populares del momento, para que puedas
  probar sin escribir nada.

---

## Instalación (Kali Linux)

### Opción fácil: el lanzador

Abre una terminal dentro de la carpeta del proyecto y ejecuta:

```bash
cd "/home/edgard/Documents/python/reproductor terminal"
chmod +x iniciar.sh
./iniciar.sh
```

La primera vez crea un entorno virtual (`.venv`) e instala `pygame-ce`
automáticamente. Las siguientes veces arranca directamente.

### Opción manual

```bash
cd "/home/edgard/Documents/python/reproductor terminal"

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python reproductor.py
```

> **Nota sobre Kali/Debian:** si `python3 -m venv` falla, instala las
> herramientas necesarias con:
>
> ```bash
> sudo apt install python3 python3-venv python3-pip
> ```
>
> No hace falta `sudo pip install`: todo se instala dentro de `.venv`, que es
> lo recomendado (así no rompes el Python del sistema).

Requisitos: Python 3.10 o superior, conexión a internet y audio funcionando
(PulseAudio/PipeWire, lo normal en Kali con escritorio).

---

## Cómo se usa

Al arrancar verás una lista con canciones populares de Audius.

| Tecla        | Acción                                            |
| ------------ | ------------------------------------------------- |
| `↑` / `↓`    | Moverse por la lista (también `k` / `j`)          |
| `Enter`      | Reproducir la canción seleccionada                |
| `Espacio`    | Pausar / reanudar                                 |
| `←`          | Canción anterior de la cola                       |
| `→`          | Canción siguiente de la cola                      |
| `,`          | Retroceder 10 segundos                            |
| `.`          | Adelantar 10 segundos                             |
| `/`          | Abrir el buscador (Enter busca, Esc cancela)      |
| `Tab`        | Cambiar entre **Resultados** y **Cola**           |
| `a`          | Añadir el resultado seleccionado a la cola        |
| `d` / `Supr` | Quitar la canción seleccionada de la cola         |
| `q`          | Salir                                             |

**Flujo típico:**

1. Pulsa `/`, escribe `daft punk` y pulsa `Enter`.
2. Muévete con `↑`/`↓` y pulsa `Enter` sobre una canción.
3. Espera un momento: abajo verás el porcentaje de descarga.
4. Usa `Espacio`, `,`, `.`, `←` y `→` mientras suena.
5. Pulsa `Tab` para ver la cola; con `a` puedes ir añadiendo más canciones.

Si una canción no se puede escuchar, la app lo indica y no se queda colgada.
Las canciones que Audius no permite reproducir por streaming se ocultan del
buscador.

---

## Cómo funciona (para aprender)

- **Búsqueda:** `GET https://api.audius.co/v1/tracks/search?query=...&app_name=...`
- **Populares:** `GET https://api.audius.co/v1/tracks/trending?limit=30`
- **Audio:** `GET https://api.audius.co/v1/tracks/{id}/stream`, que redirige al
  MP3 real. Se descarga a la caché y se reproduce con
  `pygame.mixer.music.load()`.
- **Avance/retroceso:** `pygame.mixer.music.set_pos(segundos)`. Por eso se
  descarga el archivo completo antes de reproducir: el salto es fiable.
- **Caché:** `~/.cache/reproductor-terminal/*.mp3`. Se guardan como máximo 40
  canciones; las más antiguas se borran solas.

El código está en un solo archivo, `reproductor.py`, dividido en secciones:
cliente de Audius, clase `Reproductor`, tareas en segundo plano (para que la
interfaz no se congele mientras descarga) y la interfaz `curses`.

---

## Problemas frecuentes

**"No se pudo iniciar el audio"**

Comprueba que tienes sonido en el sistema (por ejemplo, con
`speaker-test -c 2`). Si usas PipeWire/PulseAudio, prueba:

```bash
SDL_AUDIODRIVER=pulseaudio python3 reproductor.py
# o
SDL_AUDIODRIVER=alsa python3 reproductor.py
```

**La canción se queda en "Descargando..."**

Puede ser la conexión o que Audius esté limitando las peticiones. Espera unos
segundos y vuelve a intentarlo. También puedes borrar la caché:

```bash
rm -rf ~/.cache/reproductor-terminal
```

**"Esa canción no está disponible para streaming"**

Algunos artistas suben temas que Audius solo permite ver, no escuchar. Prueba
con otra canción; el buscador ya oculta la mayoría de esos casos.

**Se ven símbolos raros (cuadrados, `?`)**

Tu terminal no está en UTF-8. En la mayoría de terminales de Kali ya lo está;
puedes comprobarlo con `echo $LANG` (debe contener `UTF-8`). El programa
detecta codificaciones no UTF-8 y usa símbolos ASCII, pero el título de la
canción puede necesitar UTF-8.

**La terminal es demasiado pequeña**

Amplía la ventana: el mínimo es 54 columnas × 16 filas.

**Error `externally-managed-environment` al instalar**

Estás usando el `pip` del sistema. Usa el entorno virtual como se explica
arriba (o ejecuta `./iniciar.sh`, que lo hace por ti).

---

## Aviso

La música pertenece a sus artistas. Este proyecto solo usa la API pública de
Audius para escuchar contenido que la propia plataforma ofrece, y está pensado
como ejercicio de aprendizaje. No redistribuyas las descargas de la caché.

## Ideas para ampliarlo

- Control de volumen con `+` / `-`.
- Guardar la cola en un archivo JSON entre sesiones.
- Mostrar la portada con `chafa` o `viu`.
- Búsqueda de listas de reproducción (`/v1/playlists/search`).
- Barra de progreso interactiva con el ratón (curses no lo hace fácil, ¡pero
  se puede intentar!).
