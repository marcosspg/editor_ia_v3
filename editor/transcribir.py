"""Paso 2: transcribe la pista del micro con faster-whisper (marcas por palabra)."""
import os
import sys
import wave
from pathlib import Path

import numpy as np

from .util import guardar_json, hms


def _registrar_dll_cuda() -> None:
    """En Windows, hace visibles las DLL de los paquetes pip nvidia-cublas-cu12 / nvidia-cudnn-cu12."""
    if os.name != "nt":
        return
    for base in map(Path, sys.path):
        nvidia = base / "nvidia"
        if not nvidia.is_dir():
            continue
        for carpeta in nvidia.glob("*/bin"):
            os.add_dll_directory(str(carpeta))
            os.environ["PATH"] = str(carpeta) + os.pathsep + os.environ.get("PATH", "")


def _leer_wav(ruta: Path) -> np.ndarray:
    """Lee el WAV de extraer.py (PCM 16 bits, mono, 16 kHz) como float32 en [-1, 1]."""
    with wave.open(str(ruta), "rb") as w:
        if (w.getsampwidth(), w.getnchannels(), w.getframerate()) != (2, 1, 16000):
            raise SystemExit(f"{ruta.name} no es PCM 16 bits mono 16 kHz. Repite el paso: --desde extraer")
        datos = w.readframes(w.getnframes())
    return np.frombuffer(datos, dtype=np.int16).astype(np.float32) / 32768.0


def transcribir(cfg: dict) -> None:
    _registrar_dll_cuda()
    from faster_whisper import WhisperModel

    t = cfg["transcripcion"]
    trabajo: Path = cfg["trabajo"]["ruta"]
    modelo = WhisperModel(t["modelo"], device=t["dispositivo"], compute_type=t["compute_type"])

    # Se pasa el audio ya decodificado: así no se usa PyAV, cuyas versiones nuevas
    # rompen decode_audio de faster-whisper ("unexpected keyword argument 'metadata_errors'").
    audio = _leer_wav(trabajo / "micro.wav")
    kwargs = dict(language=t["idioma"], word_timestamps=True, vad_filter=True,
                  vad_parameters={"min_silence_duration_ms": 500})
    try:  # versión por lotes: bastante más rápida en GPU
        from faster_whisper import BatchedInferencePipeline
        segmentos, info = BatchedInferencePipeline(model=modelo).transcribe(audio, batch_size=16, **kwargs)
    except ImportError:
        segmentos, info = modelo.transcribe(audio, **kwargs)

    resultado = []
    for s in segmentos:
        palabras = [{"ini": round(w.start, 2), "fin": round(w.end, 2), "p": w.word.strip()}
                    for w in (s.words or [])]
        resultado.append({"ini": round(s.start, 2), "fin": round(s.end, 2),
                          "texto": s.text.strip(), "palabras": palabras})
        print(f"\r  · transcrito hasta {hms(s.end)} / {hms(info.duration)}", end="", flush=True)
    print()
    guardar_json(trabajo / "transcripcion.json", resultado)
