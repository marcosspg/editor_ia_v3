"""Paso 4: saca un fotograma cada N s de toda la sesión y mide cambios de escena y movimiento de la facecam."""
from pathlib import Path

import numpy as np
from PIL import Image

from .util import ejecutar, fuentes, guardar_json


def _miniatura(img: Image.Image, caja=None) -> np.ndarray:
    if caja:
        w, h = img.size
        x, y, cw, ch = caja
        img = img.crop((int(x * w), int(y * h), int((x + cw) * w), int((y + ch) * h)))
    return np.asarray(img.convert("L").resize((64, 36)), dtype=np.float32)


def sacar_fotogramas(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    f = cfg["fotogramas"]
    carpeta = trabajo / "fotogramas"
    carpeta.mkdir(exist_ok=True)
    for viejo in carpeta.glob("f_*.jpg"):
        viejo.unlink()

    intervalo = float(f["intervalo_s"])
    tiempos = {}  # archivo -> tiempo global
    fs = fuentes(cfg)
    for i, fuente in enumerate(fs, 1):
        primero = len(tiempos) + 1
        print(f"  · vídeo {i}/{len(fs)}: 1 fotograma cada {intervalo:g} s (puede tardar unos minutos)...")
        ejecutar(["ffmpeg", "-y", "-v", "error", "-i", fuente["ruta"],
                  "-vf", f"fps=1/{intervalo},scale={f['ancho']}:-2", "-q:v", "3",
                  "-start_number", str(primero), str(carpeta / "f_%06d.jpg")])
        n = len(list(carpeta.glob("f_*.jpg"))) - len(tiempos)
        for k in range(n):
            tiempos[f"f_{primero + k:06d}.jpg"] = round(fuente["ini"] + k * intervalo, 2)

    lista = medir_fotogramas(carpeta, tiempos, f.get("facecam") or None)
    guardar_json(trabajo / "fotogramas.json", lista)
    print(f"  · {len(lista)} fotogramas")


def medir_fotogramas(carpeta: Path, tiempos: dict, facecam=None) -> list[dict]:
    """Cambio de escena y movimiento de la facecam entre fotogramas seguidos. tiempos: archivo -> tiempo global."""
    lista, prev, prev_cara = [], None, None
    for archivo in sorted(carpeta.glob("f_*.jpg")):
        if archivo.name not in tiempos:
            continue
        img = Image.open(archivo)
        mini = _miniatura(img)
        cara = _miniatura(img, facecam) if facecam else None
        cambio = float(np.mean(np.abs(mini - prev))) if prev is not None else 0.0
        mov_cara = float(np.mean(np.abs(cara - prev_cara))) if cara is not None and prev_cara is not None else 0.0
        lista.append({"t": tiempos[archivo.name], "archivo": archivo.name,
                      "cambio": round(cambio, 2), "mov_cara": round(mov_cara, 2)})
        prev, prev_cara = mini, cara
    return lista
