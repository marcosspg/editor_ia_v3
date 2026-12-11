"""Interfaz visual para configurar y lanzar la edición, basada en proyectos.

Uso:
    python interfaz.py                          # abre el último proyecto (o config.toml)
    python interfaz.py proyectos/x/proyecto.toml --puerto 5000

Abre http://localhost:5000 en el navegador.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import string
import subprocess
import sys
import threading
import tomllib
import webbrowser
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from flask import Flask, Response, abort, jsonify, render_template, request

RAIZ = Path(__file__).resolve().parent
EXT_VIDEO = {".mkv", ".mp4", ".mov", ".avi", ".flv", ".ts", ".webm", ".m4v"}
EXT_AUDIO = {".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".opus"}

app = Flask(__name__, template_folder=str(RAIZ / "web" / "plantillas"), static_folder=str(RAIZ / "web" / "estatico"))
CONFIG: Path = RAIZ / "config.toml"


# ---------------------------------------------------------------- TOML (conservando comentarios)
def _valor_toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_valor_toml(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)  # cadena básica de TOML (mismo escapado que JSON)


_LINEA_CLAVE = re.compile(r'^(\s*)([A-Za-z0-9_\-]+)(\s*=\s*)(.*)$')


def _separar_comentario(resto: str) -> tuple[str, str]:
    """Separa 'valor   # comentario' respetando las comillas."""
    en_cadena, escape = None, False
    for i, c in enumerate(resto):
        if escape:
            escape = False
        elif c == "\\" and en_cadena == '"':
            escape = True
        elif en_cadena:
            if c == en_cadena:
                en_cadena = None
        elif c in "\"'":
            en_cadena = c
        elif c == "#":
            j = i
            while j > 0 and resto[j - 1] in " \t":
                j -= 1
            return resto[:j], resto[j:]
    return resto.rstrip(), ""


def escribir_toml(ruta: Path, datos: dict) -> None:
    """Actualiza el TOML línea a línea: cambia valores, añade claves nuevas y quita las que sobran."""
    lineas = ruta.read_text(encoding="utf-8-sig").splitlines() if ruta.exists() else []
    pendientes = {sec: dict(v) for sec, v in datos.items()}
    salida, seccion = [], None

    def cerrar_seccion():
        if seccion in pendientes:
            nuevas = [f"{k} = {_valor_toml(v)}" for k, v in pendientes[seccion].items() if v is not None]
            # Inserta antes de las líneas en blanco del final de la sección
            fin = len(salida)
            while fin > 0 and not salida[fin - 1].strip():
                fin -= 1
            salida[fin:fin] = nuevas
            pendientes.pop(seccion)

    for linea in lineas:
        cab = re.match(r"^\s*\[([^\]]+)\]\s*(#.*)?$", linea)
        if cab:
            cerrar_seccion()
            seccion = cab.group(1).strip()
            salida.append(linea)
            continue
        m = _LINEA_CLAVE.match(linea)
        if m and seccion in pendientes and m.group(2) in pendientes[seccion]:
            nuevo = pendientes[seccion].pop(m.group(2))
            if nuevo is None:
                continue  # clave eliminada
            _, comentario = _separar_comentario(m.group(4))
            salida.append(f"{m.group(1)}{m.group(2)}{m.group(3)}{_valor_toml(nuevo)}{comentario}")
            continue
        salida.append(linea)
    cerrar_seccion()
    for sec, claves in pendientes.items():
        nuevas = [f"{k} = {_valor_toml(v)}" for k, v in claves.items() if v is not None]
        if nuevas:
            salida += ["", f"[{sec}]", *nuevas]

    texto = "\n".join(salida) + "\n"
    tomllib.loads(texto)  # no guarda nada que no se pueda volver a leer
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    tmp.replace(ruta)


def leer_toml() -> dict:
    return tomllib.loads(CONFIG.read_bytes().decode("utf-8-sig"))


def ruta_abs(ruta: str) -> Path:
    p = Path(ruta)
    return p if p.is_absolute() else (CONFIG.parent / p).resolve()


def ruta_rel(ruta: str) -> str:
    """Guarda las rutas relativas al config cuando están dentro de su carpeta."""
    p = ruta_abs(ruta)
    try:
        return p.relative_to(CONFIG.parent).as_posix()
    except ValueError:
        return str(p)


def archivo_existente(ruta: str) -> Path:
    p = ruta_abs(ruta)
    if not p.is_file():
        abort(404, f"No existe: {p}")
    return p


@app.errorhandler(404)
@app.errorhandler(500)
def error_api(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": getattr(e, "description", str(e))}), getattr(e, "code", 500)
    return e


# ---------------------------------------------------------------- Páginas y configuración
@app.get("/")
def inicio():
    return render_template("index.html")


@app.get("/api/config")
def api_config():
    datos = leer_toml()
    entrada = datos.get("entrada", {})
    videos = entrada.get("videos") or ([entrada["video"]] if entrada.get("video") else [])
    return jsonify({
        "ruta": str(CONFIG),
        "proyecto": info_proyecto(CONFIG, datos),
        "datos": datos,
        "videos": [str(ruta_abs(v)) for v in videos],
        "estado": estado_pasos(datos),
    })


@app.post("/api/config")
def api_guardar():
    cuerpo = request.get_json(force=True)
    if EJEC.activa() and EJEC.tipo == "directo":
        return jsonify({"error": "Se está preparando una sesión en directo (cambia los vídeos y la carpeta de "
                                 "trabajo): espera a que termine para guardar"}), 409
    datos = cuerpo["datos"]
    videos = [ruta_rel(v) for v in cuerpo.get("videos", [])]
    entrada = datos.setdefault("entrada", {})
    for k in ("micro", "juego"):
        v = str(entrada.get(k, ""))
        if not v.startswith("pista:"):
            entrada[k] = ruta_rel(v)  # archivo externo: se entiende que cubre toda la sesión
    entrada["video"] = videos[0] if videos else None  # sin vídeos: p. ej. solo se va a capturar en directo
    entrada["videos"] = videos if len(videos) > 1 else None  # None = se borra la clave
    # Respeta el tipo original (JSON no distingue 2 de 2.0)
    original = leer_toml()
    for sec, claves in datos.items():
        for k, v in claves.items():
            if isinstance(original.get(sec, {}).get(k), float) and isinstance(v, int) and not isinstance(v, bool):
                claves[k] = float(v)
    try:
        escribir_toml(CONFIG, datos)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"No se pudo guardar: {e}"}), 400
    return jsonify({"ok": True, "estado": estado_pasos(leer_toml())})


def estado_pasos(datos: dict) -> list[dict]:
    try:
        from editar import PASOS
    except Exception:  # noqa: BLE001  (p. ej. falta numpy en este entorno)
        return []
    trabajo = ruta_abs(datos.get("trabajo", {}).get("carpeta", "trabajo"))
    return [{"nombre": n, "desc": d, "hecho": all((trabajo / s).exists() for s in salidas)}
            for n, _, salidas, d in PASOS]


# ---------------------------------------------------------------- Medios
@app.get("/api/info")
def api_info():
    p = archivo_existente(request.args["ruta"])
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return jsonify({"error": f"ffprobe no puede leer el archivo:\n{r.stderr[-800:]}"}), 400
    d = json.loads(r.stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    audios = []
    for n, s in enumerate(x for x in d["streams"] if x["codec_type"] == "audio"):
        etiquetas = s.get("tags", {})
        audios.append({
            "n": n, "codec": s.get("codec_name", "?"), "canales": s.get("channels"),
            "titulo": etiquetas.get("title") or etiquetas.get("handler_name") or "",
            "idioma": etiquetas.get("language", ""),
        })
    fps = 30.0
    if v and "/" in v.get("avg_frame_rate", ""):
        num, den = v["avg_frame_rate"].split("/")
        fps = float(num) / float(den) if float(den) else 30.0
    return jsonify({
        "ruta": str(p), "nombre": p.name, "tamano": int(d["format"].get("size", 0)),
        "duracion": float(d["format"].get("duration", 0)),
        "ancho": v and v["width"], "alto": v and v["height"], "codec": v and v.get("codec_name"), "fps": fps,
        "audios": audios,
    })


_CACHE_FOTOS: "OrderedDict[tuple, bytes]" = OrderedDict()
_CERROJO_FOTOS = threading.Lock()


@app.get("/api/fotograma")
def api_fotograma():
    p = archivo_existente(request.args["ruta"])
    t = round(max(0.0, float(request.args.get("t", 0))), 1)
    ancho = min(1920, int(request.args.get("ancho", 1280)))
    clave = (str(p), t, ancho)
    with _CERROJO_FOTOS:
        datos = _CACHE_FOTOS.get(clave)
        if datos:
            _CACHE_FOTOS.move_to_end(clave)
    if not datos:
        cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(p), "-frames:v", "1",
               "-vf", f"scale={ancho}:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "-"]
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode != 0 or not r.stdout:
            abort(500, r.stderr.decode(errors="replace")[-500:] or "Sin fotograma")
        datos = r.stdout
        with _CERROJO_FOTOS:
            _CACHE_FOTOS[clave] = datos
            while len(_CACHE_FOTOS) > 600:
                _CACHE_FOTOS.popitem(last=False)
    return Response(datos, mimetype="image/jpeg", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/audio")
def api_audio():
    """Unos segundos de una pista, para escuchar cuál es el micro y cuál el juego."""
    p = archivo_existente(request.args["ruta"])
    t = max(0.0, float(request.args.get("t", 0)))
    dur = min(30.0, float(request.args.get("dur", 8)))
    pista = int(request.args.get("pista", 0))
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-t", f"{dur:.3f}", "-i", str(p),
           "-map", f"0:a:{pista}", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        abort(500, r.stderr.decode(errors="replace")[-500:])
    return Response(r.stdout, mimetype="audio/mpeg")


@app.get("/api/explorar")
def api_explorar():
    ruta = request.args.get("ruta") or str(CONFIG.parent)
    tipo = request.args.get("tipo", "video")
    exts = {"video": EXT_VIDEO, "proyecto": {".toml"}, "carpeta": set()}.get(tipo, EXT_AUDIO | EXT_VIDEO)
    if ruta == "::unidades":
        unidades = [f"{u}:\\" for u in string.ascii_uppercase if os.path.exists(f"{u}:\\")]
        return jsonify({"ruta": "", "padre": None, "carpetas": unidades, "archivos": []})
    p = Path(ruta)
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        return jsonify({"error": f"No existe la carpeta {p}"}), 400
    carpetas, archivos = [], []
    try:
        for hijo in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if hijo.name.startswith((".", "$")):
                continue
            try:
                if hijo.is_dir():
                    carpetas.append(hijo.name)
                elif hijo.suffix.lower() in exts:
                    archivos.append({"nombre": hijo.name, "tamano": hijo.stat().st_size})
            except OSError:
                pass
    except PermissionError:
        return jsonify({"error": f"Sin permiso para leer {p}"}), 400
    padre = str(p.parent) if p.parent != p else ("::unidades" if os.name == "nt" else None)
    return jsonify({"ruta": str(p), "padre": padre, "carpetas": carpetas, "archivos": archivos})


# ---------------------------------------------------------------- Proyecto de edición
def config_proceso() -> dict:
    from editor.util import cargar_config
    try:
        return cargar_config(CONFIG)
    except SystemExit as e:  # p. ej. todavía no hay vídeos
        abort(404, str(e))


@app.get("/api/proyecto")
def api_proyecto():
    """El proyecto (regiones) más lo necesario para dibujar la línea de tiempo: fuentes, frases y audio."""
    from editor import proyecto as proy
    from editor.ajustar import Frases
    from editor.util import cargar_json, fuentes
    cfg = config_proceso()
    trabajo = cfg["trabajo"]["ruta"]
    fs = fuentes(cfg)
    p = proy.cargar(trabajo)
    frases = []
    if (trabajo / "transcripcion.json").exists():
        tr = cargar_json(trabajo / "transcripcion.json")
        texto = sorted(((w["ini"], w["p"]) for s in tr for w in s["palabras"]))
        fr = Frases(tr, float(cfg["ajuste"].get("pausa_frase_s", 1.0)))
        i = 0
        for ini, fin, a, b in fr.frases:
            palabras = []
            while i < len(texto) and texto[i][0] <= fin + 0.01:
                if texto[i][0] >= ini - 0.01:
                    palabras.append(texto[i][1])
                i += 1
            frases.append([round(ini, 2), round(fin, 2), round(a, 2), round(b, 2), " ".join(palabras)])
    audio = cargar_json(trabajo / "audio.json") if (trabajo / "audio.json").exists() else {}
    diario = []
    if (trabajo / "diario.json").exists():  # lo que pasa en cada momento (sin necesidad de proyecto)
        for b in cargar_json(trabajo / "diario.json"):
            diario.append([b["ini"], b["fin"], b.get("situacion", ""), b.get("interes", 1), b.get("accion", 0),
                           " / ".join(b.get("visto", [])), b.get("dicho", ""), " / ".join(b.get("texto_pantalla", [])),
                           ", ".join(f"{k} {v} s" for k, v in sorted(b.get("sonidos", {}).items(), key=lambda x: -x[1]))])
    from editor import capitulos as caps
    return jsonify({
        "proyecto": p,
        "capitulos": caps.cargar(trabajo),
        "hay_capitulos_anterior": (trabajo / "capitulos_anterior.json").exists(),
        "diario": diario,
        "hay_ia": (trabajo / "proyecto_ia.json").exists(),
        "hay_anterior": (trabajo / "proyecto_anterior.json").exists(),
        "fuentes": [{"ruta": f["ruta"], "nombre": f["nombre"], "ini": f["ini"], "dur": f["dur"]} for f in fs],
        "duracion": sum(f["dur"] for f in fs),
        "frases": frases,
        "audio": {k: audio.get(k, []) for k in ("micro_db", "juego_db", "juego_exceso_db")},
        "umbral_accion": float(cfg["ajuste"].get("umbral_accion_db", 20)),
    })


@app.post("/api/proyecto")
def api_proyecto_guardar():
    from editor import proyecto as proy
    cuerpo = request.get_json(force=True)
    cfg = config_proceso()
    actual = proy.cargar(cfg["trabajo"]["ruta"]) or {}
    try:
        p = proy.guardar(cfg, {**actual, "regiones": cuerpo["regiones"]}, origen="usuario")
    except (KeyError, TypeError, ValueError) as e:
        return jsonify({"error": f"Proyecto no válido: {e}"}), 400
    from editor import capitulos as caps
    caps.escribir_texto(cfg)  # los tiempos de los capítulos en el montaje cambian con él
    return jsonify({"ok": True, "proyecto": p})


# ---------------------------------------------------------------- Capítulos (los de YouTube; no cortan nada)
@app.post("/api/capitulos")
def api_capitulos_guardar():
    from editor import capitulos as caps
    cuerpo = request.get_json(force=True) or {}
    cfg = config_proceso()
    actual = caps.cargar(cfg["trabajo"]["ruta"]) or {}
    try:
        d = caps.guardar(cfg, {**actual, "base": cuerpo.get("base"), "capitulos": cuerpo.get("capitulos", [])}, origen="usuario")
    except (KeyError, TypeError, ValueError) as e:
        return jsonify({"error": f"Capítulos no válidos: {e}"}), 400
    return jsonify({"ok": True, "capitulos": d, "texto": caps.texto_youtube(cfg, d)})


@app.post("/api/capitulos/restaurar")
def api_capitulos_restaurar():
    """Vuelve a los capítulos retocados a mano que había antes de la última generación."""
    from editor import capitulos as caps
    from editor.util import cargar_json
    cfg = config_proceso()
    origen = cfg["trabajo"]["ruta"] / "capitulos_anterior.json"
    if not origen.exists():
        return jsonify({"error": "No hay capítulos anteriores"}), 404
    d = caps.guardar(cfg, cargar_json(origen), origen="usuario")
    return jsonify({"ok": True, "capitulos": d})


@app.post("/api/capitulos/generar")
def api_capitulos_generar():
    if EJEC.activa():
        return jsonify({"error": "Ya hay una ejecución en marcha"}), 409
    base = (request.get_json(force=True) or {}).get("base")
    args = [str(CONFIG)] + (["--base", base] if base in ("montaje", "sesion") else [])
    EJEC.lanzar(args, programa=["-m", "editor.capitulos"], tipo="capitulos")
    return jsonify({"ok": True})


@app.post("/api/proyecto/restaurar")
def api_proyecto_restaurar():
    """Vuelve a la propuesta original de la IA o al proyecto que había antes de la última regeneración."""
    from editor import proyecto as proy
    from editor.util import cargar_json
    cual = (request.get_json(force=True) or {}).get("cual", "ia")
    cfg = config_proceso()
    origen = cfg["trabajo"]["ruta"] / ("proyecto_ia.json" if cual == "ia" else "proyecto_anterior.json")
    if not origen.exists():
        return jsonify({"error": "No hay ninguna versión guardada para restaurar"}), 404
    datos = cargar_json(origen)
    datos["editado"] = cual != "ia"
    p = proy.guardar(cfg, datos, origen="usuario")
    return jsonify({"ok": True, "proyecto": p})


@app.get("/api/previa")
def api_previa():
    """Vídeo de previsualización (MP4 fragmentado, baja resolución) de un trozo de UN archivo, con el audio
    mezclado como en el render. tg = tiempo global del trozo (para el audio en archivo aparte)."""
    p = archivo_existente(request.args["ruta"])
    ini = max(0.0, float(request.args.get("ini", 0)))
    dur = max(0.1, min(float(request.args.get("dur", 10)), 4 * 3600))
    tg = float(request.args.get("tg", ini))
    cfg = config_proceso()
    r = cfg["render"]
    entradas = ["-ss", f"{ini:.3f}", "-t", f"{dur:.3f}", "-i", str(p)]
    pistas = {}
    for k in ("micro", "juego"):
        fuente = cfg["entrada"][k]
        if fuente.startswith("pista:"):
            pistas[k] = f"0:a:{int(fuente.split(':')[1])}"
        else:
            entradas += ["-ss", f"{tg:.3f}", "-t", f"{dur:.3f}", "-i", fuente]
            pistas[k] = f"{entradas.count('-i') - 1}:a:0"
    filtro = (f"[0:v]scale=960:-2[v];"
              f"[{pistas['micro']}]aresample=48000,aformat=channel_layouts=stereo,volume={r['volumen_micro']}[m];"
              f"[{pistas['juego']}]aresample=48000,aformat=channel_layouts=stereo,volume={r['volumen_juego']}[j];"
              f"[m][j]amix=inputs=2:normalize=0:duration=longest[a]")
    if str(r.get("codec", "")).endswith("_nvenc"):
        video = ["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-b:v", "3M"]
    else:
        video = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "28"]
    cmd = ["ffmpeg", "-v", "error", *entradas, "-filter_complex", filtro, "-map", "[v]", "-map", "[a]",
           *video, "-g", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-t", f"{dur:.3f}",
           "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def emitir():
        try:
            while True:
                trozo = proc.stdout.read(64 * 1024)
                if not trozo:
                    break
                yield trozo
        finally:  # el navegador ha cortado (pausa, salto...): no dejar ffmpeg colgado
            proc.kill()
            proc.wait()

    return Response(emitir(), mimetype="video/mp4", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Ejecución del proceso
class Ejecucion:
    def __init__(self):
        self.proceso: subprocess.Popen | None = None
        self.lineas: list[str] = []
        self.codigo: int | None = None
        self.cerrojo = threading.Lock()
        self.tipo = "editar"

    def activa(self) -> bool:
        return self.proceso is not None and self.proceso.poll() is None

    def lanzar(self, args: list[str], programa: list[str] | None = None, tipo: str = "editar") -> None:
        programa = programa or [str(RAIZ / "editar.py")]
        self.tipo = tipo
        visible = [Path(x).name if x.endswith(".py") else x for x in programa]
        self.lineas, self.codigo = [f"> python {' '.join(visible + args)}"], None
        entorno = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        self.proceso = subprocess.Popen(
            [sys.executable, *programa, *args], cwd=str(RAIZ), env=entorno,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        threading.Thread(target=self._leer, daemon=True).start()

    def _leer(self) -> None:
        trozo = ""
        while True:
            c = self.proceso.stdout.read(1)
            if not c:
                break
            if c in "\r\n":  # \r: líneas de progreso que se reescriben
                with self.cerrojo:
                    if trozo.strip():
                        self.lineas.append(trozo)
                trozo = ""
            else:
                trozo += c
        if trozo.strip():
            self.lineas.append(trozo)
        self.codigo = self.proceso.wait()
        self.lineas.append(f"— terminado (código {self.codigo}) —")


EJEC = Ejecucion()


@app.post("/api/ejecutar")
def api_ejecutar():
    if EJEC.activa():
        return jsonify({"error": "Ya hay una ejecución en marcha"}), 409
    cuerpo = request.get_json(force=True) or {}
    args = [str(CONFIG)]
    if cuerpo.get("desde"):
        args += ["--desde", cuerpo["desde"]]
    if cuerpo.get("hasta"):
        args += ["--hasta", cuerpo["hasta"]]
    EJEC.lanzar(args)
    return jsonify({"ok": True})


@app.get("/api/ejecucion")
def api_ejecucion():
    desde = int(request.args.get("desde", 0))
    with EJEC.cerrojo:
        lineas = EJEC.lineas[desde:]
        total = len(EJEC.lineas)
    return jsonify({"activa": EJEC.activa(), "codigo": EJEC.codigo, "lineas": lineas, "total": total, "tipo": EJEC.tipo})


@app.post("/api/detener")
def api_detener():
    if EJEC.activa():
        EJEC.proceso.terminate()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- Proyectos
# Un proyecto = una carpeta con proyecto.toml (su configuración: prompt, contexto, pistas, IA, render, directo...)
# y todo su trabajo al lado ([trabajo] carpeta = "."). También vale abrir cualquier .toml (el config.toml de siempre).
# ajustes.json (junto a interfaz.py) guarda lo de ESTE PC: proyectos recientes y dónde crear los nuevos.
AJUSTES = RAIZ / "ajustes.json"


def leer_ajustes() -> dict:
    try:
        return json.loads(AJUSTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def guardar_ajustes(a: dict) -> None:
    AJUSTES.write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")


def recordar_proyecto(ruta: Path) -> None:
    a = leer_ajustes()
    a["recientes"] = [str(ruta)] + [r for r in a.get("recientes", []) if Path(r) != ruta][:14]
    a["ultimo"] = str(ruta)
    guardar_ajustes(a)


def carpeta_proyectos() -> Path:
    return Path(leer_ajustes().get("carpeta_proyectos") or RAIZ / "proyectos")


def info_proyecto(ruta: Path, datos: dict | None = None) -> dict:
    try:
        datos = datos if datos is not None else tomllib.loads(ruta.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        datos = {}
    p = datos.get("proyecto", {})
    nombre = p.get("nombre") or (ruta.parent.name if ruta.name == "proyecto.toml" else ruta.stem)
    return {"ruta": str(ruta), "nombre": nombre, "tipo": p.get("tipo") or "diferido", "existe": ruta.exists()}


def _nombre_carpeta(nombre: str) -> str:
    limpio = re.sub(r'[<>:"/\\|?*]+', "_", nombre).strip(" .")
    return limpio or datetime.now().strftime("proyecto_%Y-%m-%d_%H-%M-%S")


def crear_proyecto(carpeta: Path, nombre: str, tipo: str) -> Path:
    """Proyecto nuevo con la configuración del proyecto abierto (o la de config.toml) como punto de partida:
    sin vídeos ni prompt, con su trabajo en su propia carpeta."""
    origen = CONFIG if CONFIG.exists() else RAIZ / "config.toml"
    destino = carpeta / "proyecto.toml"
    if destino.exists():
        raise RuntimeError(f"Ya existe un proyecto en {carpeta}")
    carpeta.mkdir(parents=True, exist_ok=True)
    texto = origen.read_bytes().decode("utf-8-sig")
    destino.write_text(texto, encoding="utf-8")
    datos = tomllib.loads(texto)
    ent = datos.get("entrada", {})
    cambios = {
        "proyecto": {"nombre": nombre, "tipo": tipo, "creado": datetime.now().isoformat(timespec="seconds"),
                     "captura": "captura" if tipo == "directo" else None},
        "entrada": {"video": None, "videos": None,
                    # un audio en archivo aparte era de la sesión anterior: se vuelve a las pistas del vídeo
                    "micro": ent.get("micro") if str(ent.get("micro", "")).startswith("pista:") else "pista:2",
                    "juego": ent.get("juego") if str(ent.get("juego", "")).startswith("pista:") else "pista:1"},
        "trabajo": {"carpeta": "."},
        "montaje": {"instrucciones": ""},
    }
    obs = str(datos.get("directo", {}).get("carpeta_obs", "")).strip()
    if obs and not Path(obs).is_absolute():  # las rutas relativas lo eran a la carpeta del origen
        cambios["directo"] = {"carpeta_obs": str((origen.parent / obs).resolve())}
    escribir_toml(destino, cambios)
    return destino


def rutas_proyecto(datos: dict, base: Path) -> list[dict]:
    """Todas las rutas del proyecto y si existen en ESTE PC: [{id, etiqueta, ruta, tipo, existe}]."""
    res = []

    def meter(id_, etiqueta, ruta, tipo):
        p = Path(ruta)
        p = p if p.is_absolute() else (base / p)
        try:
            existe = p.is_file() if tipo == "archivo" else p.is_dir()
        except OSError:
            existe = False
        res.append({"id": id_, "etiqueta": etiqueta, "ruta": str(ruta), "absoluta": str(p.resolve()),
                    "tipo": tipo, "existe": existe})

    e = datos.get("entrada", {})
    videos = e.get("videos") or ([e["video"]] if e.get("video") else [])
    for i, v in enumerate(videos):
        meter(f"entrada.videos.{i}", f"Vídeo {i + 1} de {len(videos)}", v, "archivo")
    for k, etq in (("micro", "Audio del micro (archivo aparte)"), ("juego", "Audio del juego (archivo aparte)")):
        v = str(e.get(k, ""))
        if v and not v.startswith("pista:"):
            meter(f"entrada.{k}", etq, v, "archivo")
    meter("trabajo.carpeta", "Carpeta de trabajo (análisis)", datos.get("trabajo", {}).get("carpeta", "trabajo"), "carpeta")
    cap = datos.get("proyecto", {}).get("captura")
    if cap:
        meter("proyecto.captura", "Captura en directo (fotogramas y audio)", cap, "carpeta")
        obs = str(datos.get("directo", {}).get("carpeta_obs", "")).strip()
        if obs and not videos:  # sin preparar: hará falta para buscar los vídeos de OBS
            meter("directo.carpeta_obs", "Carpeta de las grabaciones de OBS", obs, "carpeta")
    return res


def _ocupado() -> str | None:
    if EJEC.activa():
        return "Hay una ejecución en marcha: espera a que termine o detenla"
    if CAPTURA and CAPTURA.activa():
        return "Hay un análisis en directo en marcha: finalízalo primero"
    return None


def abrir_proyecto(ruta: Path) -> None:
    global CONFIG
    CONFIG = ruta.resolve()
    recordar_proyecto(CONFIG)


@app.get("/api/proyectos")
def api_proyectos():
    recientes = [info_proyecto(Path(r)) for r in leer_ajustes().get("recientes", [])]
    return jsonify({"actual": info_proyecto(CONFIG), "recientes": recientes, "carpeta_proyectos": str(carpeta_proyectos())})


@app.post("/api/proyectos/abrir")
def api_proyectos_abrir():
    if (motivo := _ocupado()):
        return jsonify({"error": motivo}), 409
    p = Path((request.get_json(force=True) or {}).get("ruta", "").strip().strip('"'))
    if p.is_dir():
        p = p / "proyecto.toml"
    if not p.is_file() or p.suffix.lower() != ".toml":
        return jsonify({"error": f"No hay ningún proyecto en {p}"}), 404
    try:
        datos = tomllib.loads(p.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError) as e:
        return jsonify({"error": f"No se puede leer el proyecto: {e}"}), 400
    abrir_proyecto(p)
    return jsonify({"ok": True, "proyecto": info_proyecto(CONFIG, datos),
                    "faltan": [r for r in rutas_proyecto(datos, CONFIG.parent) if not r["existe"]]})


@app.post("/api/proyectos/nuevo")
def api_proyectos_nuevo():
    if (motivo := _ocupado()):
        return jsonify({"error": motivo}), 409
    cuerpo = request.get_json(force=True) or {}
    nombre = str(cuerpo.get("nombre", "")).strip() or datetime.now().strftime("Partida %Y-%m-%d %H-%M")
    base = Path(str(cuerpo.get("carpeta", "")).strip() or carpeta_proyectos())
    try:
        ruta = crear_proyecto(base / _nombre_carpeta(nombre), nombre, "diferido")
    except (RuntimeError, OSError) as e:
        return jsonify({"error": str(e)}), 400
    abrir_proyecto(ruta)
    return jsonify({"ok": True, "proyecto": info_proyecto(CONFIG)})


@app.get("/api/proyectos/rutas")
def api_proyectos_rutas():
    return jsonify({"rutas": rutas_proyecto(leer_toml(), CONFIG.parent)})


@app.post("/api/proyectos/rutas")
def api_proyectos_rutas_cambiar():
    """Sustituye rutas del proyecto: {cambios: {id: nueva_ruta}} (ids de rutas_proyecto)."""
    if (motivo := _ocupado()):
        return jsonify({"error": motivo}), 409
    cambios = (request.get_json(force=True) or {}).get("cambios", {})
    datos = leer_toml()
    e = datos.get("entrada", {})
    videos = list(e.get("videos") or ([e["video"]] if e.get("video") else []))
    nuevo: dict = {}
    for id_, ruta in cambios.items():
        ruta = str(ruta).strip().strip('"')
        if not ruta:
            continue
        partes = id_.split(".")
        if partes[:2] == ["entrada", "videos"]:
            videos[int(partes[2])] = ruta_rel(ruta)
        elif len(partes) == 2:
            nuevo.setdefault(partes[0], {})[partes[1]] = ruta_rel(ruta)
    if any(i.startswith("entrada.videos.") for i in cambios):
        nuevo.setdefault("entrada", {}).update({"video": videos[0], "videos": videos if len(videos) > 1 else None})
    escribir_toml(CONFIG, nuevo)
    return jsonify({"ok": True, "faltan": [r for r in rutas_proyecto(leer_toml(), CONFIG.parent) if not r["existe"]]})


@app.get("/api/existe")
def api_existe():
    p = Path(request.args.get("ruta", ""))
    p = p if p.is_absolute() else CONFIG.parent / p
    try:
        ok = p.is_dir() if request.args.get("tipo") == "carpeta" else p.is_file()
    except OSError:
        ok = False
    return jsonify({"existe": ok})


@app.post("/api/ajustes")
def api_ajustes():
    a = leer_ajustes()
    cuerpo = request.get_json(force=True) or {}
    if "carpeta_proyectos" in cuerpo:
        a["carpeta_proyectos"] = str(cuerpo["carpeta_proyectos"]).strip() or None
    guardar_ajustes(a)
    return jsonify({"ok": True})


# ---------------------------------------------------------------- Análisis en directo
CAPTURA = None


def captura():
    global CAPTURA
    if CAPTURA is None:
        from editor.directo import Captura
        CAPTURA = Captura()
    return CAPTURA


def carpeta_captura() -> Path | None:
    """Carpeta de la captura en directo del proyecto abierto (si la tiene)."""
    cap = leer_toml().get("proyecto", {}).get("captura")
    return ruta_abs(cap) if cap else None


@app.get("/api/directo/dispositivos")
def api_directo_dispositivos():
    from editor.directo import dispositivos
    return jsonify(dispositivos())


@app.get("/api/directo/estado")
def api_directo_estado():
    from editor.directo import resumen_captura
    cap = carpeta_captura()
    datos = leer_toml()
    return jsonify({**captura().estado(), "carpeta_proyectos": str(carpeta_proyectos()),
                    "proyecto_captura": resumen_captura(cap) if cap else None,
                    "preparado": bool(datos.get("entrada", {}).get("video") or datos.get("entrada", {}).get("videos")),
                    "analizado": (ruta_abs(datos.get("trabajo", {}).get("carpeta", "trabajo")) / "diario.json").exists()})


@app.post("/api/directo/iniciar")
def api_directo_iniciar():
    """Crea un proyecto nuevo para la partida (con la configuración del abierto), lo abre y empieza a capturar."""
    from editor.directo import Captura
    if (motivo := _ocupado()):
        return jsonify({"error": motivo}), 409
    d = leer_toml()
    dr, fo = d.get("directo", {}), d.get("fotogramas", {})
    try:
        Captura.comprobar(dr.get("video", ""), dr.get("micro", ""), dr.get("juego", ""))
        if not str(dr.get("carpeta_obs", "")).strip():
            raise RuntimeError("Indica la carpeta donde OBS guarda las grabaciones")
        nombre = datetime.now().strftime("Directo %Y-%m-%d %H-%M-%S")
        ruta = crear_proyecto(carpeta_proyectos() / _nombre_carpeta(nombre), nombre, "directo")
        captura().iniciar(ruta.parent, dr["video"], dr["micro"], dr["juego"],
                          float(fo.get("intervalo_s", 4)), int(fo.get("ancho", 768)))
    except (RuntimeError, OSError) as e:
        return jsonify({"error": str(e)}), 400
    abrir_proyecto(ruta)
    return jsonify({"ok": True, "proyecto": info_proyecto(CONFIG)})


def _lanzar_preparar() -> bool:
    if EJEC.activa():
        return False
    EJEC.lanzar([str(CONFIG)], programa=["-m", "editor.directo", "preparar"], tipo="directo")
    return True


@app.post("/api/directo/finalizar")
def api_directo_finalizar():
    carpeta = captura().finalizar()
    if not carpeta:
        return jsonify({"error": "No hay ninguna captura en marcha"}), 400
    preparar = bool(leer_toml().get("directo", {}).get("preparar_al_finalizar", False))
    lanzada = preparar and CONFIG.parent == carpeta.resolve() and _lanzar_preparar()
    return jsonify({"ok": True, "proyecto": info_proyecto(CONFIG), "preparando": lanzada})


@app.post("/api/directo/preparar")
def api_directo_preparar():
    cap = carpeta_captura()
    if not cap or not (cap / "sesion.json").exists():
        return jsonify({"error": "Este proyecto no tiene ninguna captura en directo"}), 400
    if captura().activa() and captura().carpeta and captura().carpeta.resolve() == CONFIG.parent:
        return jsonify({"error": "Este proyecto se está capturando todavía"}), 409
    if not _lanzar_preparar():
        return jsonify({"error": "Ya hay una ejecución en marcha"}), 409
    return jsonify({"ok": True})


@app.get("/api/directo/fotograma")
def api_directo_fotograma():
    cap = captura()
    if not cap.carpeta:
        abort(404, "Sin captura")
    fotos = sorted((cap.carpeta / "captura").glob("f_*.jpg"))
    if not fotos:
        abort(404, "Todavía no hay fotogramas")
    return Response(fotos[-1].read_bytes(), mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("proyecto", nargs="?", help="proyecto.toml (o un config.toml). Por defecto, el último abierto")
    ap.add_argument("--puerto", type=int, default=5000)
    ap.add_argument("--sin-navegador", action="store_true")
    args = ap.parse_args()
    if args.proyecto:
        ruta = Path(args.proyecto)
        if ruta.is_dir():
            ruta = ruta / "proyecto.toml"
    else:
        ultimo = leer_ajustes().get("ultimo")
        ruta = Path(ultimo) if ultimo and Path(ultimo).exists() else RAIZ / "config.toml"
    if not ruta.exists():
        sys.exit(f"No existe {ruta}")
    abrir_proyecto(ruta)
    import atexit
    atexit.register(lambda: CAPTURA and CAPTURA.activa() and CAPTURA.finalizar())  # no dejar ffmpeg capturando
    url = f"http://localhost:{args.puerto}"
    print(f"Interfaz en {url}  (proyecto: {CONFIG})")
    if not args.sin_navegador:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=args.puerto, debug=False, threaded=True)


if __name__ == "__main__":
    main()
