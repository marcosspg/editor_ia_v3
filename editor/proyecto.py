"""El proyecto de edición: la lista ordenada de regiones del vídeo original que forman el montaje.

trabajo/proyecto.json es lo que se edita en la interfaz (ampliar, recortar, quitar y reordenar regiones) y lo que
se renderiza. De él salen también cortes.json (para la edición 2), montaje.edl (DaVinci Resolve) y
montaje_resumen.txt. Los tiempos son globales de la sesión (con varios vídeos, el segundo empieza donde acaba el
primero).
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from .util import cargar_json, fuentes, guardar_json, hms

DURACION_MINIMA = 0.3


def cargar(trabajo: Path) -> dict | None:
    ruta = trabajo / "proyecto.json"
    return cargar_json(ruta) if ruta.exists() else None


def normalizar(regiones: list[dict], duracion: float) -> list[dict]:
    res = []
    for n, r in enumerate(regiones, 1):
        ini = max(0.0, min(float(r["inicio"]), duracion))
        fin = max(0.0, min(float(r["fin"]), duracion))
        if fin - ini < DURACION_MINIMA:
            continue
        res.append({**r, "id": str(r.get("id") or f"R{n:04d}"), "inicio": round(ini, 3), "fin": round(fin, 3)})
    return res


def guardar(cfg: dict, proyecto: dict, origen: str) -> dict:
    """Guarda el proyecto y regenera los archivos derivados. origen: "ia" (paso cortes) o "usuario" (interfaz)."""
    trabajo: Path = cfg["trabajo"]["ruta"]
    fs = fuentes(cfg)
    duracion = sum(f["dur"] for f in fs)
    ruta = trabajo / "proyecto.json"
    if origen == "ia":
        anterior = cargar(trabajo)
        if anterior and anterior.get("editado"):  # no perder ediciones a mano al rehacer la selección
            shutil.copy2(ruta, trabajo / "proyecto_anterior.json")
    proyecto = {
        "version": 1,
        "titulo": proyecto.get("titulo", ""),
        "arco": proyecto.get("arco", ""),
        "instrucciones": proyecto.get("instrucciones", ""),
        "editado": origen == "usuario" or bool(proyecto.get("editado")),
        "guardado": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duracion_original": round(duracion, 3),
        "fuentes": [{"ruta": f["ruta"], "ini": round(f["ini"], 3), "dur": round(f["dur"], 3)} for f in fs],
        "regiones": normalizar(proyecto.get("regiones", []), duracion),
    }
    guardar_json(ruta, proyecto)
    if origen == "ia":
        guardar_json(trabajo / "proyecto_ia.json", proyecto)  # para «Restaurar la propuesta de la IA»

    regiones = proyecto["regiones"]
    total = sum(r["fin"] - r["inicio"] for r in regiones)
    guardar_json(trabajo / "cortes.json", {
        "titulo": proyecto["titulo"], "arco": proyecto["arco"], "duracion_total": round(total, 1),
        "clips": [{k: r[k] for k in ("inicio", "fin", "grupo", "ids", "descripcion", "motivo") if k in r}
                  for r in regiones],
    })
    _resumen(trabajo / "montaje_resumen.txt", proyecto, duracion)
    escribir_edl(trabajo / "montaje.edl", regiones, fs)
    return proyecto


def _resumen(ruta: Path, p: dict, duracion: float) -> None:
    regiones = p["regiones"]
    total = sum(r["fin"] - r["inicio"] for r in regiones)
    lineas = [f"TÍTULO: {p['titulo']}", f"ARCO: {p['arco']}"]
    if p.get("instrucciones"):
        lineas.append(f"INSTRUCCIONES: {p['instrucciones']}")
    lineas += [f"DURACIÓN: {hms(total)} de {hms(duracion)} ({len(regiones)} regiones)"
               f"{'  [editado a mano]' if p['editado'] else ''}", ""]
    pos, grupo = 0.0, None
    for n, r in enumerate(regiones, 1):
        d = r["fin"] - r["inicio"]
        cabecera = r.get("grupo") != grupo and r.get("descripcion")
        grupo = r.get("grupo")
        lineas.append(f"{n:03d}. [montaje {hms(pos)}] original {hms(r['inicio'])}-{hms(r['fin'])} ({d:.1f} s)"
                      + (f"  {r['descripcion']}" if cabecera else ""))
        if cabecera and r.get("motivo"):
            lineas.append(f"      ↳ {r['motivo']}")
        pos += d
    ruta.write_text("\n".join(lineas), encoding="utf-8")


def _tc(seg: float, fps: int) -> str:
    f = int(round(seg * fps))
    return f"{f // (3600 * fps):02d}:{f // (60 * fps) % 60:02d}:{f // fps % 60:02d}:{f % fps:02d}"


def escribir_edl(ruta: Path, regiones: list[dict], fs: list[dict]) -> None:
    """EDL CMX3600: en DaVinci Resolve, Archivo > Importar > Línea de tiempo y enlaza los vídeos originales.
    Una región que cruza de un vídeo al siguiente se parte en dos eventos."""
    from .util import tramos
    fps_i = int(round(fs[0]["fps"])) if fs else 30
    lineas = ["TITLE: Montaje automatico", "FCM: NON-DROP FRAME", ""]
    pos, n = 0.0, 0
    for r in regiones:
        for f, a, b, _ in tramos(fs, r["inicio"], r["fin"]):
            n += 1
            d = b - a
            lineas.append(f"{n:03d}  AX       AA/V  C        {_tc(a, fps_i)} {_tc(b, fps_i)} "
                          f"{_tc(pos, fps_i)} {_tc(pos + d, fps_i)}")
            lineas.append(f"* FROM CLIP NAME: {f['nombre']}")
            lineas.append("")
            pos += d
    ruta.write_text("\n".join(lineas), encoding="utf-8")
