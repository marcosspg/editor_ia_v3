"""Paso 3: volumen (dBFS) por segundo de micro y juego, y eventos del juego (disparos, golpes, explosiones)."""
import wave
from pathlib import Path

import numpy as np

from .util import guardar_json

VENTANA_S = 0.05     # los disparos y golpes son impulsos muy cortos
FONDO_S = 21         # el "fondo" (motor, viento, pasos…) es la mediana de los segundos de alrededor


def _por_segundo(ruta: Path) -> tuple[list[float], list[float]]:
    """Devuelve, para cada segundo, el volumen RMS (dBFS) y el pico de las ventanas de 50 ms (dBFS)."""
    with wave.open(str(ruta), "rb") as w:
        sr = w.getframerate()
        v = int(sr * VENTANA_S)
        volumen, picos = [], []
        while True:
            datos = w.readframes(sr)  # 1 segundo
            if not datos:
                break
            x = np.frombuffer(datos, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
            volumen.append(round(20 * np.log10(max(rms, 1e-5)), 1))
            n = len(x) // v
            if n:
                ventanas = np.sqrt((x[:n * v].reshape(n, v) ** 2).mean(axis=1))
                picos.append(float(20 * np.log10(max(float(ventanas.max()), 1e-5))))
            else:
                picos.append(volumen[-1])
    return volumen, picos


def _exceso_sobre_fondo(volumen: list[float], picos: list[float]) -> list[float]:
    """dB que el impulso más fuerte de cada segundo destaca sobre el sonido de fondo de alrededor.

    Un ruido constante (motor del barco, lluvia) sube el fondo y no cuenta; un disparo sí.
    """
    vol = np.asarray(volumen, dtype=float)
    medio = FONDO_S // 2
    fondo = np.array([np.median(vol[max(0, i - medio):i + medio + 1]) for i in range(len(vol))])
    return [round(float(p - f), 1) for p, f in zip(picos, fondo)]


def analizar_audio(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    micro_db, _ = _por_segundo(trabajo / "micro.wav")
    juego_db, juego_picos = _por_segundo(trabajo / "juego.wav")
    exceso = _exceso_sobre_fondo(juego_db, juego_picos)
    umbral = float(cfg["ajuste"].get("umbral_accion_db", 20))
    guardar_json(trabajo / "audio.json", {
        "micro_db": micro_db,
        "juego_db": juego_db,
        "juego_exceso_db": exceso,
    })
    print(f"  · {sum(e >= umbral for e in exceso)} s con acción en el juego (de {len(exceso)} s)")
