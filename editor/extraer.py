"""Paso 1: extrae micro y juego de toda la sesión a WAV mono 16 kHz (para Whisper y análisis).

Con varios vídeos, el audio de cada uno se ajusta a la duración exacta de su vídeo y se encadenan,
así los tiempos del WAV coinciden con el tiempo global de la sesión.
"""
from pathlib import Path

from .util import ejecutar, fuentes


def extraer(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    fs = fuentes(cfg)
    for nombre in ("micro", "juego"):
        fuente = cfg["entrada"][nombre]
        salida = trabajo / f"{nombre}.wav"
        if not fuente.startswith("pista:"):
            print(f"  · {nombre}: {Path(fuente).name} -> {salida.name}")
            ejecutar(["ffmpeg", "-y", "-v", "error", "-i", fuente, "-map", "0:a:0",
                      "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(salida)])
            continue
        pista = int(fuente.split(":")[1])
        for f in fs:
            if pista >= f["num_audios"]:
                raise SystemExit(f"{f['nombre']} solo tiene {f['num_audios']} pistas de audio; "
                                 f"'{nombre} = {fuente}' no existe. Revisa [entrada] en config.toml.")
        print(f"  · {nombre}: pista {pista} de {len(fs)} vídeo(s) -> {salida.name}")
        entradas, filtro = [], []
        for i, f in enumerate(fs):
            entradas += ["-i", f["ruta"]]
            filtro.append(f"[{i}:a:{pista}]aresample=16000,aformat=channel_layouts=mono,"
                          f"apad=whole_dur={f['dur']:.3f},atrim=end={f['dur']:.3f},asetpts=N/SR/TB[a{i}]")
        filtro.append("".join(f"[a{i}]" for i in range(len(fs))) + f"concat=n={len(fs)}:v=0:a=1[sal]")
        ejecutar(["ffmpeg", "-y", "-v", "error", *entradas, "-filter_complex", ";".join(filtro),
                  "-map", "[sal]", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(salida)])
