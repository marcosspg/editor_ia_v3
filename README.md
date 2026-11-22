# Editor automático de gameplays — Edición 1 (cortes con progresión)

Convierte una sesión de 3-4 h en un vídeo de 20-25 min con hilo narrativo: planteamiento, intentos,
avances, momentos fuertes y cierre. Solo cortes (la música, los textos y las transiciones son la edición 2).

## Cómo funciona

| Paso | Qué hace | Dónde corre |
|---|---|---|
| extraer | Saca micro y juego a WAV | ffmpeg |
| transcribir | Todo lo que dices, con tiempo por palabra | Whisper en tu GPU |
| audio | Volumen por segundo de voz y juego, y acción del juego (disparos, golpes) | Python |
| fotogramas | 1 imagen cada 8 s + cambios de escena + movimiento de la facecam | ffmpeg + Python |
| describir | Qué pasa en cada imagen (situación, interés 1-5, texto en pantalla) | Ollama (visión, local) |
| diario | Lo junta todo en bloques de 30 s | Python |
| pasada1 | La IA lee el diario por tramos y saca capítulos y momentos candidatos | Claude u Ollama |
| pasada2 | La IA elige los momentos para 20-25 min con progresión | Claude u Ollama |
| cortes | Amplía los cortes para no partir frases, une clips cercanos, quita tiempos muertos (sin voz ni acción), crea EDL | Python |
| render | Corta y une el vídeo final | ffmpeg (NVENC) |

## Instalación (Windows)

1. **Python 3.11 o superior** y **ffmpeg** en el PATH (`winget install Gyan.FFmpeg`).
2. Dependencias: `pip install -r requirements.txt`
   - Para Whisper en GPU hacen falta las librerías CUDA de NVIDIA (cuBLAS y cuDNN). La forma más fácil:
     `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`. Si da problemas, pon `dispositivo = "cpu"` y
     `compute_type = "int8"` (más lento).
3. **Ollama** con un modelo de visión: `ollama pull qwen2.5vl:7b`
   (si usas Ollama también para el montaje: `ollama pull qwen2.5:14b`).
4. Si usas la API de Claude (`proveedor = "claude"`) para el montaje: crea una clave en console.anthropic.com y en la terminal:
   `setx ANTHROPIC_API_KEY "tu-clave"` (cierra y abre la terminal).

## Interfaz visual (la forma normal de trabajar)
```
python interfaz.py            # o: python interfaz.py otro.toml --puerto 5000
```
1. **Fuentes**: añade el vídeo de la sesión. Si OBS la partió en varios archivos, añádelos en orden con
   «+ Vídeo»: se tratan como una sola sesión (el final de uno sigue en el principio del siguiente). Marca qué pista
   es el MICRO y cuál el JUEGO (🔊 para escucharlas) y dibuja la zona de la facecam (tecla F).
2. **Prompt**: escribe las instrucciones del vídeo que quieres, por ejemplo: «Crea un vídeo de 15 minutos que
   muestre la progresión y las jugadas clave: cuando mato enemigos, los saqueo, vendo los objetos y vuelvo a base».
   Añade también el contexto del juego.
3. **▶ Analizar**: hace todo el análisis y crea el **proyecto de edición** (no renderiza). Si luego cambias las
   instrucciones, al volver a analizar solo se repite la parte de IA.
4. **Edición**: la línea de tiempo muestra el vídeo completo con lo incluido (=, en color) y lo excluido
   (X, rayado). Puedes:
   - arrastrar los bordes de una región para ampliarla o recortarla (se pegan a los silencios entre frases para
     no cortar palabras; Alt para soltarlos libres; un borde rojo indica que corta una frase);
   - arrastrar una región para cambiarla de orden; S corta en el cabezal; Supr la quita; «+ incluir» recupera
     un tramo excluido; [ y ] ponen el inicio o el final en el cabezal; Ctrl+Z / Ctrl+Y deshacen y rehacen;
   - reproducir el montaje con la barra espaciadora (vista previa con el audio mezclado);
   - cambiar a «Solo lo incluido» para verlo como quedará.
   Vídeo y audio de una región se mueven siempre juntos.
5. **Guardar** (Ctrl+S) y **🎬 Renderizar** cuando esté a tu gusto: `trabajo/montaje_edicion1.mp4`.

## Análisis en directo (mientras juegas)
Pensado para el PC de grabación (con OBS y la capturadora). Pestaña **Directo** de la interfaz:
1. En OBS, **Iniciar cámara virtual** y empieza a grabar como siempre (con el corte automático cada 30 min).
2. **Buscar dispositivos** y elige: la cámara virtual de OBS, el dispositivo del micro y el del audio del juego.
   Indica la carpeta donde OBS guarda los vídeos y el formato del nombre (`%Y-%m-%d %H-%M-%S` = el de OBS).
3. **● Iniciar análisis en directo**. Mientras juegas solo guarda un fotograma cada pocos segundos y los dos audios
   (16 kHz): sin IA, menos del 1 % de CPU y unos 100 MB de RAM. No graba vídeo (lo graba OBS).
4. Al acabar: **■ Finalizar** y detén la grabación de OBS. El editor espera a que OBS cierre el último archivo, busca
   los vídeos de la partida por la hora del nombre, se sincroniza con ellos comparando el audio (precisión de
   milisegundos) y analiza: Whisper, volumen/acción y descripción de fotogramas con Ollama. No tiene que leer los
   vídeos enteros por la red ni decodificarlos para sacar fotogramas: eso ya está hecho.
5. La línea de tiempo (modo Edición) muestra la partida con la pista **📝 Qué pasa** y la pestaña **Momento**, sin
   cortes. Escribe en **Prompt** lo que quieres sacar y pulsa **▶ Analizar**: solo trabaja la IA de montaje.

Cada partida en directo es un **proyecto** propio (ver abajo). Por defecto, al finalizar solo se guarda la captura:
el análisis y el render se hacen donde abras el proyecto. Marca «Al finalizar, preparar y analizar en este PC» si
quieres hacerlo todo en el mismo PC.
Ollama puede estar en otro PC: pon su dirección en IA → URL de Ollama (y en ese PC, `OLLAMA_HOST=0.0.0.0`).

## Proyectos
Cada proyecto es una carpeta con `proyecto.toml` (prompt, contexto del juego, pistas, IA, cortes, render, directo…) y
todo su trabajo: captura en directo, análisis, proyecto de edición y render. Botón **📁** arriba a la izquierda:
nuevo proyecto, abrir y recientes. Los proyectos nuevos parten de la configuración del que tengas abierto.

Para llevar un proyecto a otro PC (p. ej. del de grabación al de juegos): copia o comparte su carpeta y ábrela.
Si alguna ruta no existe en ese PC (vídeos de OBS, carpeta de OBS, audio aparte…), se te pregunta por la nueva; al
corregir una, las que estaban en la misma carpeta se rellenan solas. El análisis ya hecho se conserva.
El `config.toml` de siempre también se abre como proyecto.

## Uso

1. Copia `config.toml`, pon la ruta del vídeo y revisa:
   - `micro` / `juego`: qué pista es cada una. Para verlo: `ffprobe tu_video.mkv`.
   - `facecam`: zona donde está tu cámara.
   - `contexto_juego`: escribe una frase sobre el juego y lo que haces en la sesión. Mejora mucho el resultado.
2. Ejecuta hasta los cortes para revisar antes de renderizar:
   ```
   python editar.py config.toml --hasta cortes
   ```
3. Lee `trabajo/montaje_resumen.txt`. Si quieres, retoca `trabajo/cortes.json` a mano.
4. Renderiza:
   ```
   python editar.py config.toml
   ```
   (`python editar.py config.toml --desde render`). Resultado: `trabajo/montaje_edicion1.mp4`, con 3 pistas
   de audio: mezcla, micro y juego.

### Repetir solo una parte
- Otra selección de momentos (por ejemplo, con otra duración): `python editar.py config.toml --desde pasada2`
- Volver a analizar la partida: `--desde pasada1`
- Todo se reanuda: si se corta a mitad de la descripción de fotogramas, sigue donde lo dejó.

### Pulirlo en DaVinci Resolve
`trabajo/montaje.edl` → Archivo > Importar > Línea de tiempo (EDL) y enlaza el vídeo original.
Tendrás los cortes en la línea de tiempo para ajustarlos a mano.

## Tiempos aproximados para 4 h (RTX 4080 SUPER)
- Whisper large-v3: 10-20 min
- Descripción de ~1800 fotogramas con un modelo de 7B: 30-60 min (sube `intervalo_s` para ir más rápido)
- Pasadas de IA: unos minutos. Con Claude solo se envía texto (~100.000 tokens en total).
- Render: unos minutos con NVENC.

## Claude u Ollama para el montaje
- **Claude Code** (`proveedor = "claude_code"`, por defecto): usa tu suscripción de Claude (Pro/Max) a través
  de la CLI `claude`, sin API key ni pago por tokens. Requisito: tener Claude Code instalado y haber iniciado sesión
  una vez (`claude` → `/login`). Cada vídeo gasta unos 100.000 tokens del cupo de la suscripción.
- **Claude** (`proveedor = "claude"`): entiende mejor la historia de la partida y la continuidad. Es lo recomendado.
- **Ollama** (`proveedor = "ollama"`): gratis y local. Con un modelo de 14B funciona, pero la selección suele
  ser más plana. Si notas que se olvida de cosas, baja `ventana_min` a 10-15.
