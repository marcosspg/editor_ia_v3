"""Editor automático de gameplays — Edición 1 (cortes con progresión).

Uso:
    python editar.py config.toml                  # analiza y crea el proyecto de edición (trabajo/proyecto.json)
    python editar.py config.toml --desde guion     # repite desde un paso (p. ej. otra historia)
    python editar.py config.toml --render         # además renderiza el proyecto en un MP4
    python editar.py config.toml --desde render   # solo renderiza (lo normal tras retocar en la interfaz)

El proceso termina en el paso «cortes», que crea el proyecto. Revísalo y retócalo en la interfaz
(python interfaz.py) y renderiza cuando quieras.

Pasos: extraer, transcribir, audio, fotogramas, describir, sonidos, diario, cronica, guion, seleccion, cortes, render
"""
import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path

from editor.ajustar import ajustar_cortes
from editor.audio import analizar_audio
from editor.describir import describir_fotogramas
from editor.diario import crear_diario
from editor.extraer import extraer
from editor.fotogramas import sacar_fotogramas
from editor import cronica
from editor.montaje import firma_guion, guion, seleccion
from editor.render import renderizar
from editor.sonidos import clasificar_sonidos
from editor.transcribir import transcribir
from editor.util import cargar_config, comprobar_ffmpeg

# (nombre, función, archivos que produce, descripción)
PASOS = [
    ("extraer", extraer, ["micro.wav", "juego.wav"], "Extraer pistas de audio"),
    ("transcribir", transcribir, ["transcripcion.json"], "Transcribir micro (Whisper)"),
    ("audio", analizar_audio, ["audio.json"], "Analizar volumen y acción"),
    ("fotogramas", sacar_fotogramas, ["fotogramas.json", "fotogramas"], "Sacar fotogramas"),
    ("describir", describir_fotogramas, ["descripciones.jsonl"], "Describir secuencias de fotogramas (visión local)"),
    ("sonidos", clasificar_sonidos, ["sonidos.json"], "Clasificar sonidos del juego (disparos, sirenas...)"),
    ("diario", crear_diario, ["diario.json", "diario.txt"], "Crear diario"),
    ("cronica", cronica.crear_cronica, ["cronica.json", "cronica"], "IA: visionar y entender la partida (crónica)"),
    ("guion", guion, ["guion.json"], "IA: decidir la historia del vídeo según las instrucciones (guion)"),
    ("seleccion", seleccion, ["seleccion.json", "seleccion"], "IA: elegir los cortes de cada secuencia y revisar el corte"),
    ("cortes", ajustar_cortes, ["proyecto.json", "cortes.json", "montaje_resumen.txt", "montaje.edl"],
     "Crear el proyecto de edición"),
    ("render", renderizar, ["montaje_edicion1.mp4"], "Renderizar el vídeo final"),
]
NOMBRES = [p[0] for p in PASOS]


def _firma_guardada(ruta) -> str | None:
    try:
        return json.loads(ruta.read_text(encoding="utf-8")).get("firma")
    except (OSError, ValueError):
        return None


def firma_entrada(cfg: dict, antigua: bool = False) -> str:
    """Identifica el material de entrada: si cambian los vídeos o las pistas, todo el análisis deja de valer.
    Usa el nombre y el tamaño de cada archivo, no la ruta completa: al abrir el proyecto en otro PC (otras rutas,
    mismos archivos) el análisis sigue valiendo. antigua=True: la firma de versiones anteriores (con rutas)."""
    e = cfg["entrada"]
    if antigua:
        partes = [[v, Path(v).stat().st_size] for v in e["videos"]] + [e["micro"], e["juego"]]
    else:
        def ident(f):
            return f if f.startswith("pista:") else [Path(f).name, Path(f).stat().st_size]
        partes = [[Path(v).name, Path(v).stat().st_size] for v in e["videos"]] + [ident(e["micro"]), ident(e["juego"])]
    return hashlib.sha1(json.dumps(partes).encode()).hexdigest()[:12]


def borrar_desde(trabajo, desde: str) -> None:
    for nombre, _, salidas, _ in PASOS[NOMBRES.index(desde):]:
        if nombre == "describir" and desde != "describir":
            continue  # lo más lento: solo se borra si lo pides expresamente
        for s in salidas:
            ruta = trabajo / s
            if ruta.name == "proyecto.json" and ruta.exists():
                ruta.replace(trabajo / "proyecto_anterior.json")  # por si tenía retoques a mano
            elif ruta.is_dir():
                shutil.rmtree(ruta)
            elif ruta.exists():
                ruta.unlink()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--desde", choices=NOMBRES, help="borra los resultados desde este paso y los repite")
    ap.add_argument("--hasta", choices=NOMBRES, help="para después de este paso")
    ap.add_argument("--render", action="store_true", help="renderiza también el vídeo final")
    args = ap.parse_args()

    comprobar_ffmpeg()
    cfg = cargar_config(args.config)
    trabajo = cfg["trabajo"]["ruta"]

    desde = args.desde
    # ¿Es la misma sesión que se analizó en esta carpeta de trabajo?
    firma = firma_entrada(cfg)
    guardada = _firma_guardada(trabajo / "entrada.json")
    if guardada != firma and guardada == firma_entrada(cfg, antigua=True):
        guardada = firma  # análisis de una versión anterior con los mismos vídeos: sigue valiendo
    if (trabajo / "micro.wav").exists() and guardada != firma:
        print("Los vídeos o las pistas de audio han cambiado: se analiza todo de nuevo.")
        borrar_desde(trabajo, "extraer")
        for viejo in ("descripciones.jsonl", "proyecto_ia.json"):
            (trabajo / viejo).unlink(missing_ok=True)
        desde = None
    (trabajo / "entrada.json").write_text(json.dumps({"firma": firma, "videos": cfg["entrada"]["videos"]},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
    if not desde:
        # La crónica solo depende del contexto del juego; el guion, de las instrucciones y la duración
        if (trabajo / "cronica.json").exists() and _firma_guardada(trabajo / "cronica.json") != cronica.firma(cfg):
            print("El contexto del juego ha cambiado: la IA vuelve a visionar la partida (crónica).")
            desde = "cronica"
        elif (trabajo / "guion.json").exists() and _firma_guardada(trabajo / "guion.json") != firma_guion(cfg):
            print("Las instrucciones o la duración han cambiado: se repite el guion (la crónica se aprovecha).")
            desde = "guion"
    if desde:
        borrar_desde(trabajo, desde)

    if args.hasta:
        fin = NOMBRES.index(args.hasta)
    elif args.render or args.desde == "render":
        fin = len(PASOS) - 1
    else:
        fin = NOMBRES.index("cortes")  # el render se hace cuando el usuario lo pide
    for i, (nombre, funcion, salidas, desc) in enumerate(PASOS[:fin + 1], 1):
        hecho = all((trabajo / s).exists() for s in salidas)
        if nombre in ("describir", "sonidos") and (trabajo / "diario.json").exists():
            hecho = True  # el diario ya está hecho con lo que hubiera: para rehacerlos, --desde describir/sonidos
        elif nombre == "describir":
            hecho = False  # se reanuda solo y salta lo ya descrito
        if hecho:
            print(f"[{i}/{len(PASOS)}] {desc}: ya hecho")
            continue
        print(f"[{i}/{len(PASOS)}] {desc}...")
        t0 = time.time()
        funcion(cfg)
        print(f"      listo en {time.time() - t0:.0f} s")
    if fin < len(PASOS) - 1 and (trabajo / "proyecto.json").exists():
        print("\nProyecto de edición listo. Revísalo en la interfaz (python interfaz.py) y renderiza desde allí.")


if __name__ == "__main__":
    main()
