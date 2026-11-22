"""Utilidades comunes: configuración, ffmpeg, JSON y tiempos."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path


def cargar_config(ruta: str | Path, sin_videos: bool = False) -> dict:
    """Carga un proyecto (proyecto.toml, o el config.toml de siempre). Las rutas relativas lo son a su carpeta.
    sin_videos=True: vale un proyecto que todavía no tiene vídeos (p. ej. capturado en directo sin preparar)."""
    ruta = Path(ruta)
    cfg = tomllib.loads(ruta.read_bytes().decode("utf-8-sig"))  # tolera el BOM que añaden algunos editores
    base = ruta.resolve().parent
    trabajo = (base / cfg["trabajo"]["carpeta"]).resolve()
    trabajo.mkdir(parents=True, exist_ok=True)
    cfg["trabajo"]["ruta"] = trabajo
    # Rutas relativas respecto al config. Varios vídeos = la MISMA sesión partida en archivos seguidos:
    # el final de uno continúa en el principio del siguiente. Nunca se unen en disco; todo el proceso
    # trabaja con un tiempo "global" (ver fuentes / tramos).
    entrada = cfg["entrada"]
    lista = entrada.get("videos") or ([entrada["video"]] if entrada.get("video") else [])
    entrada["videos"] = [str((base / v).resolve()) for v in lista]
    if not entrada["videos"] and not sin_videos:
        raise SystemExit("No hay ningún vídeo en [entrada] (video o videos).")
    entrada["video"] = entrada["videos"][0] if entrada["videos"] else None
    for k in ("micro", "juego"):
        v = entrada[k]
        if not v.startswith("pista:"):
            entrada[k] = str((base / v).resolve())  # archivo externo: cubre toda la sesión
    return cfg


_INFO_CACHE: dict = {}


def info_video_cache(ruta: str) -> dict:
    """info_video con caché (por ruta, tamaño y fecha): leer por red varios vídeos largos tarda."""
    p = Path(ruta)
    st = p.stat()
    clave = (str(p), st.st_size, st.st_mtime)
    if clave not in _INFO_CACHE:
        _INFO_CACHE[clave] = info_video(str(p))
    return _INFO_CACHE[clave]


def fuentes(cfg: dict) -> list[dict]:
    """Los vídeos de la sesión con su posición en el tiempo global: [{ruta, nombre, ini, dur, ...info}]."""
    if "_fuentes" not in cfg:
        res, t = [], 0.0
        for ruta in cfg["entrada"]["videos"]:
            info = info_video_cache(ruta)
            res.append({**info, "ruta": ruta, "nombre": Path(ruta).name, "ini": t, "dur": info["duracion"]})
            t += info["duracion"]
        cfg["_fuentes"] = res
    return cfg["_fuentes"]


def info_entrada(cfg: dict) -> dict:
    """Datos de la sesión completa: duración total y formato (del primer vídeo)."""
    fs = fuentes(cfg)
    return {**fs[0], "duracion": sum(f["dur"] for f in fs), "num_audios": min(f["num_audios"] for f in fs)}


def tramos(fs: list[dict], ini: float, fin: float) -> list[tuple[dict, float, float, float]]:
    """Parte el intervalo global [ini, fin] por archivos: [(fuente, ini_local, fin_local, ini_global)]."""
    res = []
    for f in fs:
        a, b = max(ini, f["ini"]), min(fin, f["ini"] + f["dur"])
        if b - a > 0.02:
            res.append((f, a - f["ini"], b - f["ini"], a))
    return res


def comprobar_ffmpeg() -> None:
    for prog in ("ffmpeg", "ffprobe"):
        if not shutil.which(prog):
            sys.exit(f"No encuentro '{prog}'. Instálalo y añádelo al PATH.")


def ejecutar(cmd: list[str], silencioso: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=silencioso, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        detalle = (r.stderr or "")[-3000:] if silencioso else ""
        raise RuntimeError(f"Falló el comando:\n{' '.join(cmd)}\n{detalle}")
    return r


def info_video(video: str) -> dict:
    r = ejecutar(["ffprobe", "-v", "error", "-print_format", "json",
                  "-show_format", "-show_streams", video])
    d = json.loads(r.stdout)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    num, den = v.get("avg_frame_rate", "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    audios = [s for s in d["streams"] if s["codec_type"] == "audio"]
    return {
        "duracion": float(d["format"]["duration"]),
        "fps": fps,
        "fps_texto": v.get("avg_frame_rate", "30/1"),
        "ancho": int(v["width"]),
        "alto": int(v["height"]),
        "num_audios": len(audios),
    }


def guardar_json(ruta: Path, datos) -> None:
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    tmp.replace(ruta)


def cargar_json(ruta: Path):
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def hms(seg: float) -> str:
    seg = max(0, int(round(seg)))
    return f"{seg // 3600:02d}:{seg % 3600 // 60:02d}:{seg % 60:02d}"


def a_segundos(valor) -> float:
    """Acepta 'HH:MM:SS', 'MM:SS', 'HH:MM:SS.s' o un número."""
    if isinstance(valor, (int, float)):
        return float(valor)
    partes = [float(p) for p in str(valor).strip().split(":")]
    s = 0.0
    for p in partes:
        s = s * 60 + p
    return s


def extraer_json(texto: str):
    """Saca el primer objeto JSON de una respuesta de LLM (tolera ```json ... ```)."""
    texto = re.sub(r"```(?:json)?", "", texto)
    ini = texto.find("{")
    fin = texto.rfind("}")
    if ini == -1 or fin == -1:
        raise ValueError("La respuesta no contiene JSON")
    return json.loads(texto[ini:fin + 1])


def fuente_audio(fuente: str, video: str) -> tuple[str, str]:
    """Devuelve (archivo de entrada, selector de pista) para ffmpeg."""
    if fuente.startswith("pista:"):
        return video, f"a:{int(fuente.split(':')[1])}"
    return fuente, "a:0"
