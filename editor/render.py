"""Paso 10 (solo cuando lo pides): renderiza el proyecto de edición (trabajo/proyecto.json) en un MP4.

Corta cada región con ffmpeg (corte exacto) y las une en el orden del proyecto. Una región que cruza de un
vídeo al siguiente se corta en dos trozos seguidos.
"""
from pathlib import Path

from . import proyecto as proy
from .util import cargar_json, ejecutar, fuentes, hms, info_video, tramos

FUNDIDO = 0.04  # micro-fundido de audio en cada corte para evitar chasquidos


def _args_codec(r: dict) -> list[str]:
    codec, q = r["codec"], str(r["calidad"])
    if codec.endswith("_nvenc"):
        return ["-c:v", codec, "-preset", "p5", "-rc", "vbr", "-cq", q, "-b:v", "0"]
    return ["-c:v", codec, "-preset", "medium", "-crf", q]


def renderizar(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    r = cfg["render"]
    fs = fuentes(cfg)
    p = proy.cargar(trabajo)
    regiones = p["regiones"] if p else cargar_json(trabajo / "cortes.json")["clips"]
    if not regiones:
        raise SystemExit("El proyecto no tiene ninguna región: no hay nada que renderizar.")
    carpeta = trabajo / "clips"
    carpeta.mkdir(exist_ok=True)
    separadas = bool(r.get("pistas_separadas", True))
    fps_texto = fs[0]["fps_texto"]

    trozos = [t for reg in regiones for t in tramos(fs, reg["inicio"], reg["fin"])]
    hechos = []
    for n, (f, ini, fin, ini_global) in enumerate(trozos, 1):
        dur = fin - ini
        salida = carpeta / f"clip_{fs.index(f):02d}_{int(ini * 100)}_{int(fin * 100)}.mp4"
        hechos.append(salida)
        if salida.exists():
            continue  # ya renderizado antes (mismos tiempos): se reutiliza
        print(f"\r  · trozo {n}/{len(trozos)}  {hms(ini_global)} ({dur:.0f} s)        ", end="", flush=True)

        # Entradas: el vídeo del trozo y, si el audio es un archivo aparte, ese archivo en el tiempo global
        entradas = ["-ss", f"{ini:.3f}", "-t", f"{dur:.3f}", "-i", f["ruta"]]
        fuentes_audio = {}
        for k in ("micro", "juego"):
            fuente = cfg["entrada"][k]
            if fuente.startswith("pista:"):
                fuentes_audio[k] = f"0:a:{int(fuente.split(':')[1])}"
            else:
                entradas += ["-ss", f"{ini_global:.3f}", "-t", f"{dur:.3f}", "-i", fuente]
                fuentes_audio[k] = f"{entradas.count('-i') - 1}:a:0"

        fade = f"afade=t=in:d={FUNDIDO},afade=t=out:st={max(dur - FUNDIDO, 0):.3f}:d={FUNDIDO}"
        n_sal = 2 if separadas else 1
        filtro = (
            f"[{fuentes_audio['micro']}]aresample=48000,aformat=channel_layouts=stereo,asplit={n_sal}[m0]{'[m1]' if separadas else ''};"
            f"[{fuentes_audio['juego']}]aresample=48000,aformat=channel_layouts=stereo,asplit={n_sal}[j0]{'[j1]' if separadas else ''};"
            f"[m0]volume={r['volumen_micro']}[mv];[j0]volume={r['volumen_juego']}[jv];"
            f"[mv][jv]amix=inputs=2:normalize=0:duration=longest,{fade}[mezcla]"
        )
        mapas = ["-map", "0:v:0", "-map", "[mezcla]"]
        if separadas:
            filtro += f";[m1]{fade}[micro];[j1]{fade}[juego]"
            mapas += ["-map", "[micro]", "-map", "[juego]"]

        ejecutar(["ffmpeg", "-y", "-v", "error", *entradas, "-filter_complex", filtro, *mapas,
                  *_args_codec(r), "-pix_fmt", "yuv420p", "-fps_mode", "cfr", "-r", fps_texto,
                  "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{dur:.3f}", str(salida)])
    print()

    lista = carpeta / "lista.txt"
    lista.write_text("".join(f"file '{q.as_posix()}'\n" for q in hechos), encoding="utf-8")
    final = trabajo / "montaje_edicion1.mp4"
    meta = ["-metadata:s:a:0", "title=Mezcla"]
    if separadas:
        meta += ["-metadata:s:a:1", "title=Micro", "-metadata:s:a:2", "title=Juego"]
    ejecutar(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lista),
              "-map", "0", "-c", "copy", *meta, "-movflags", "+faststart", str(final)])
    # Los trozos que ya no usa el proyecto ocupan disco: se borran
    for viejo in carpeta.glob("clip_*.mp4"):
        if viejo not in hechos:
            viejo.unlink()
    print(f"  · vídeo final: {final}  ({hms(info_video(str(final))['duracion'])})")
