# Editor automático de gameplays

Proyecto en Python que convierte un gameplay de 3-4 h en un vídeo de 20-25 min con progresión narrativa
(no cortes sueltos). Responde siempre en español.

## Material de entrada
- Vídeo con el juego y la facecam del jugador superpuesta.
- Pistas de audio separadas: micro (comentarios del jugador) y audio del juego (normalmente pistas de OBS en un MKV).

## Equipo del usuario
Windows, RTX 4080 SUPER (16 GB), Ryzen 7 9800X3D, 32 GB de RAM. Modelos locales con Ollama; Claude (vía Claude Code, con su suscripción) para el montaje.

## Fases
1. **Edición 1 (hecha, pendiente de probar con un gameplay real):** solo cortes, con progresión.
2. **Edición 2 (pendiente):** sobre el resultado de la edición 1 (`trabajo/cortes.json` + pistas separadas),
   añadir música, capas superpuestas (textos, etc.), transiciones…

## Edición 1: arquitectura
Se ejecuta con `python editar.py config.toml [--desde PASO] [--hasta PASO] [--render]` o desde la interfaz.
Cada paso guarda su resultado en `trabajo/` y se puede reanudar. **El proceso termina creando el proyecto
de edición (paso cortes); el render solo se hace cuando el usuario lo pide** (`--render`, `--desde render` o
el botón Renderizar).

- **Varios vídeos = una misma sesión** partida en archivos (el final de uno continúa en el siguiente). Nunca se
  unen en disco: todo trabaja con tiempo global (`util.fuentes`, `util.tramos`). extraer encadena el audio
  ajustando cada archivo a su duración; fotogramas guarda tiempos globales; render y EDL parten las regiones
  que cruzan de un archivo a otro.
- **Instrucciones de edición** (`[montaje] instrucciones`, el «prompt»): guían el guion y la selección. Si dicen
  una duración («15 minutos»), manda sobre duracion_min/max (`montaje.duracion_pedida`).
- **Firmas**: `trabajo/entrada.json` (vídeos y pistas: si cambian, se analiza todo de nuevo), `cronica.json`
  (contexto del juego: si cambia, desde cronica) y `guion.json` (instrucciones, contexto o duración: desde guion;
  la crónica se aprovecha).
- **Proyecto** (`editor/proyecto.py`, `trabajo/proyecto.json`): lista ORDENADA de regiones {id, inicio, fin,
  grupo, descripcion, motivo} en tiempo global. De él salen cortes.json, montaje.edl y montaje_resumen.txt.
  `proyecto_ia.json` = propuesta original; `proyecto_anterior.json` = copia del editado a mano antes de regenerar.

| Paso | Módulo | Salida |
|---|---|---|
| extraer | editor/extraer.py | micro.wav, juego.wav (mono, 16 kHz) |
| transcribir | editor/transcribir.py | transcripcion.json (faster-whisper, marcas por palabra) |
| audio | editor/audio.py | audio.json (dBFS por segundo + `juego_exceso_db`: dB que el impulso más fuerte de cada segundo destaca sobre el fondo = acción: disparos, golpes) |
| fotogramas | editor/fotogramas.py | fotogramas/ + fotogramas.json (cambio de escena, mov_cara) |
| describir | editor/describir.py | descripciones.jsonl (Ollama visión, reanudable): por SECUENCIAS de ~`[vision] secuencia_s` (también se parten en un cambio de escena fuerte), `imagenes` fotogramas repartidos en una sola petición. El id de cada secuencia depende de sus fotogramas y la config; las que no coinciden se descartan |
| sonidos | editor/sonidos.py | sonidos.json: probabilidad 0-100 por segundo de cada categoría (disparos, sirena, coche…) con AST de AudioSet (`transformers`, GPU), ventanas de 2 s cada 1 s (vale la menor de las dos que cubren un segundo). Sin `transformers`, avisa y sigue |
| diario | editor/diario.py | diario.json/.txt (bloques de 30 s, métricas 0-9 por percentil; `sonidos` = s por categoría ≥ `[sonidos] umbral` -> «OYE:») |
| cronica | editor/cronica.py | cronica/tramo_*.json + cronica.json/.txt: la IA «visiona» la sesión en orden por tramos de `[cronica] ventana_min` llevando un ESTADO acumulado (dónde está, qué lleva, qué pretende, conflictos) e hilos; saca EPISODIOS contiguos {id E001, inicio, fin, titulo, que_pasa (con el porqué), objetivo, resultado, tipo, interes 1-5, claves [{t, que}], hilo}. No depende de las instrucciones. Un episodio con `continua` se une con su continuación del tramo siguiente |
| guion | editor/montaje.py | guion.json: con la crónica entera + instrucciones + duración, la IA decide la historia («idea») y las SECUENCIAS del vídeo {funcion, episodios, que_contar, imprescindible, duracion_s} |
| seleccion | editor/montaje.py | seleccion/secuencia_*.json + seleccion.json: montaje fino por secuencia (detalle del tramo: frases exactas con tiempo, VE por secuencia, OYE, ACCION; y lo ya montado) -> clips; luego revisión del corte entero como espectador (quitar/ajustar/añadir, hasta 3 vueltas si la duración no encaja). Clips siempre en orden cronológico y sin solapes |
| cortes | editor/ajustar.py | proyecto.json (+ cortes.json, montaje_resumen.txt, montaje.edl): amplía a frases enteras y quita tiempos muertos (sin voz ni acción > `tiempo_muerto_s`) |
| render | editor/render.py | montaje_edicion1.mp4 desde proyecto.json (3 pistas de audio: mezcla, micro, juego). Solo bajo petición |

- La configuración está en `config.toml`. `editor/llm.py` usa urllib, sin SDK: Ollama `/api/chat` y la API de Claude `/v1/messages` (clave en `ANTHROPIC_API_KEY`).
- Proveedor de montaje por defecto: `claude_code`, que llama a `claude -p` (CLI de Claude Code) y gasta la suscripción
  del usuario, no créditos de API. El usuario no quiere pagar la API aparte. Se quita `ANTHROPIC_API_KEY` del entorno
  del subproceso para que no se facture a la API.
- describir y sonidos cuentan como hechos si ya existe diario.json (análisis viejos: no se rehacen solos; ↻ desde ellos).
- Por qué secuencias: describir cada fotograma suelto (1 cada 1,5 s en directo) era lento, el interés = máximo del
  bloque se disparaba con un solo fotograma mal visto y una imagen fija no distingue apuntar de disparar.
  describir y sonidos probados con Ollama y transformers simulados; falta medir tiempos y calidad reales.
- Por qué crónica + guion + selección (2026-12): con el sistema anterior (momentos sueltos por tramos de 20 min y
  elegir IDs) un vídeo de 1 h -> 15 min no tenía sentido con el prompt ni se veía el progreso. Ahora imita a un
  editor: visionar y entender (con el porqué: defender la base no es lo mismo que asaltar otra), decidir la
  historia y después cortar cada secuencia con el detalle delante, y revisar el resultado. La mejor pista del
  porqué es lo que dice el jugador (DICE). Probado con IA simulada sobre un diario real; falta probarlo con Claude.
- Los capítulos de YouTube usan los episodios de la crónica, si existe, como encabezados de la cronología.
- Se probó de punta a punta con un vídeo sintético, con Whisper, Ollama y Claude simulados. Lo que falta por probar son los modelos reales.

## Proyectos
Flujo real del usuario: captura en directo en el PC de grabación; análisis, montaje y render en el PC de juegos (4080).
- Un proyecto = una carpeta con `proyecto.toml` (misma estructura que config.toml + `[proyecto] nombre, tipo
  (diferido|directo), creado, captura`) y su trabajo al lado (`[trabajo] carpeta = "."`). Rutas dentro de la carpeta
  del proyecto = relativas (viajan con él); las de fuera, absolutas. Cualquier .toml se puede abrir como proyecto
  (el `config.toml` de siempre, con su `trabajo/`, sigue funcionando).
- `ajustes.json` (junto a interfaz.py, por PC, no se comparte): recientes, último abierto, `carpeta_proyectos`.
  `interfaz.py` sin argumentos abre el último proyecto (o config.toml).
- Nuevo proyecto (`crear_proyecto`): copia el .toml del proyecto abierto (con comentarios) quitando vídeos, prompt y
  audios externos; conserva contexto del juego, pistas, IA, render, directo.
- Al abrir: `rutas_proyecto` lista vídeos, audios externos, carpeta de trabajo, captura y (si no está preparado)
  carpeta de OBS; las que no existen se piden en un diálogo (al corregir una, las de la misma carpeta vieja se
  prueban en la nueva). `POST /api/proyectos/rutas` las sustituye.
- `editar.firma_entrada` usa nombre + tamaño de los archivos (no la ruta) para que cambiar de PC no obligue a
  reanalizar; acepta también la firma antigua (con rutas) de análisis previos.
- Probado (Chrome por CDP): directo crea y abre su proyecto; abrir en «otro PC» pide la carpeta de OBS, prepara y
  analiza; vídeos movidos -> se corrige uno, el otro se rellena solo y editar.py no repite nada.

## Análisis en directo (`editor/directo.py`, pestaña Directo)
Para el PC de grabación (OBS + capturadora; el juego corre en el PC de la 4080). Se mantiene el flujo de vídeos ya
grabados; esto es otra forma de llegar al mismo `trabajo/`.
- **Captura** (`Captura`, la lanza la interfaz): un solo ffmpeg con 3 entradas DirectShow (cámara virtual de OBS,
  micro, juego) -> `captura/f_*.jpg` (1 cada `intervalo_s`) + `micro.pcm`/`juego.pcm` (s16 mono 16 kHz, crudos para no
  perder nada si se cuelga; `-flush_packets 1` para los medidores). Sin IA ni vídeo: <1 % CPU, ~100 MB RAM.
  `sesion.json` guarda la hora real de la 1.ª muestra del micro y el desfase micro/juego (campo `start` de ffmpeg).
  Se para con «q» por stdin. Los dispositivos tardan 1-3 s en arrancar.
- **Preparar** (`python -m editor.directo preparar proyecto.toml`; en el mismo PC si `preparar_al_finalizar`, o en
  otro PC abriendo el proyecto): busca en `[directo] carpeta_obs` los
  archivos cuya hora (por `formato_nombre`) cubre la captura y espera a que OBS los cierre; estima el desfase por
  los relojes y lo afina correlando (FFT, 8 kHz) el audio capturado con las pistas micro/juego de OBS, cada una por su
  lado; escribe micro.wav/juego.wav/fotogramas en tiempo de OBS, apunta el proyecto a esos vídeos,
  escribe entrada.json con la firma y ejecuta `editar.py --hasta diario`. Sin prompt hasta entonces.
- «● Iniciar» crea un proyecto nuevo por partida (`<carpeta_proyectos>/Directo <fecha>/`, con la configuración del
  proyecto abierto) y lo abre; la captura va en su `captura/` (`[proyecto] captura`).
- Modo Edición sin proyecto: si hay diario, se ve la sesión entera (bloque tipo "a"), la pista «Qué pasa» (diario) y
  la pestaña Momento. El prompt + ▶ Analizar crean el proyecto como siempre.
- Probado: captura real con los dispositivos de este PC; preparar con datos sintéticos (2 vídeos OBS, reloj con 1,7 s
  de error -> sincronizado a 0 ms), Whisper y Ollama reales hasta el diario.

## Capítulos de YouTube (`editor/capitulos.py`, pestaña Capítulos)
Herramienta aparte de la edición: titula los tramos del vídeo cada vez que cambia el contexto (no cada X min, a alto
nivel). No corta nada. `python -m editor.capitulos proyecto.toml [--base montaje|sesion]` (si falta el diario, ejecuta
antes `editar.py --hasta diario`). Config `[capitulos] base, cantidad (0 = auto ≈ 2,2-3,2·√min), instrucciones`.
- Base «montaje» (lo que se sube; cronología = regiones partidas por bloques del diario, con saltos del original para
  detectar avances) o «sesion» (el diario). Si el texto no cabe en el modelo, agrupa tramos.
- `trabajo/capitulos.json`: inicio de cada capítulo en tiempo ORIGINAL (global); el fin es el inicio del siguiente y el
  primero va siempre a 0. Así siguen al contenido si se retoca el montaje (`montaje_de_global`/`global_de_montaje`,
  iguales en app.js). `capitulos.txt` (formato YouTube: MM:SS, o H:MM:SS si dura ≥ 1 h) se reescribe al guardar el
  proyecto o los capítulos. `capitulos_anterior.json` = los retocados a mano antes de regenerar.
- Tras la IA: inicios a ≤5 s de un corte se pegan al corte; si no, fuera de la frase; se quitan los de < 10 s.
- Interfaz: carril «📑 Capítulos» encima del vídeo (modo Edición); clic = ir, doble clic = título, arrastrar el borde
  izquierdo = mover el inicio (se pega a cortes y frases; Alt no), C = nuevo en el cabezal, Supr en la pestaña =
  quitar. Deshacer/rehacer comparten historia con las regiones. API: `POST /api/capitulos`, `/api/capitulos/generar`,
  `/api/capitulos/restaurar`; `GET /api/proyecto` incluye `capitulos`.
- Probado (Chrome por CDP, vídeo sintético, IA simulada con un `claude` falso): generar, arrastrar, renombrar, C,
  Ctrl+Z/Y, guardar, recortar el montaje (los tiempos se recalculan) y restaurar.
- En «Vídeo completo» con un montaje que no es cronológico (avance al principio), los capítulos del montaje no
  pueden verse seguidos: se ven bien en «Solo lo incluido».

## Interfaz visual (`interfaz.py`, Flask)
`python interfaz.py [config.toml]` → http://localhost:5000. Archivos: `interfaz.py` (API: config, info, fotograma,
audio, explorar, ejecutar), `web/plantillas/index.html`, `web/estatico/app.js|app.css`.
- Fotogramas y fragmentos de audio con ffmpeg bajo demanda: no depende de que el navegador reproduzca MKV/HEVC.
- Guarda `config.toml` línea a línea, conservando los comentarios (`escribir_toml`).
- Modo **Fuentes**: vídeos de la sesión y asignación de pistas (MICRO/JUEGO). Modo **Edición**: línea de tiempo del
  proyecto con regiones incluidas (=) y excluidas (X, rayado); vistas «Vídeo completo» y «Solo lo incluido».
  Arrastrar bordes (se pegan a los silencios entre frases; Alt para no pegar; borde rojo = corta una frase),
  arrastrar regiones para reordenar, S cortar, Supr quitar, [ ] bordes al cabezal, Ctrl+Z/Y, «+ incluir» en lo
  excluido. Vídeo y audio de una región van siempre juntos (son la misma región de tiempo).
- Línea de tiempo: rueda = zoom alrededor del ratón (no hay slider); Mayús+rueda o arrastrar con el botón central =
  desplazar la vista sin tocar regiones ni cabezal. El explorador de «+ Vídeo» permite marcar varios archivos
  (clic) y los añade en el orden en que se marcaron.
- Reproducción: `/api/previa` transcodifica con ffmpeg (NVENC, 960 px, MP4 fragmentado) el trozo de un archivo
  con el audio mezclado; el cliente encadena los trozos con dos `<video>` alternos.
- La pista del micro dibuja volumen + frases (barras claras); la del juego, volumen + acción (naranja).
- Probado con Chrome por CDP (ratón y teclado reales) sobre 2 vídeos de 30 min: bordes, reordenar, cortar, quitar,
  deshacer/rehacer, incluir, vistas, reproducción y guardado.

## Criterios de montaje (pedidos por el usuario)
- Manda lo que pasa en el juego sobre lo que comenta el jugador; nada de relleno (caminar o navegar sin más).
- Nunca cortar palabras ni frases del jugador: si una jugada cae a mitad de una frase, entra la frase entera.
- La duración es un tope (`duracion_max` y `proporcion_max` del original), no un objetivo que obligue a rellenar.
- Primera prueba real: Rust, 30 min. La visión (qwen2.5vl:7b) puntuaba casi todo con interés 4 y el contexto le
  hacía inventarse peleas; por eso la acción se mide sobre todo con el audio del juego.

## Siguiente paso
Probar crónica + guion + selección con Claude real (leer cronica.txt: ¿entiende la partida?) y ajustar los prompts
de `cronica.py`/`montaje.py` según la calidad. Después, diseñar la edición 2.
