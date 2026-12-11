"""Paso «sonidos» (antes del diario): qué suena en el juego, segundo a segundo (disparos, sirenas, explosiones, coches...).

Usa un clasificador de sonidos entrenado con AudioSet (AST, `[sonidos] modelo`, se descarga solo la primera vez)
sobre juego.wav, en ventanas de 2 s que avanzan de 1 s en 1 s. Cada categoría propia (`[sonidos.categorias]`)
agrupa varias clases de AudioSet; su puntuación es la de la clase más probable. A diferencia del modelo de visión,
no se inventa nada: solo elige entre sonidos conocidos.

Necesita `transformers` (pip install transformers) y torch. Sin ellos, el paso avisa y el análisis sigue sin sonidos.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .util import guardar_json

MODELO = "MIT/ast-finetuned-audioset-10-10-0.4593"
VENTANA_S = 2
LOTE = 32

CATEGORIAS = {
    "disparos": ["Gunshot, gunfire", "Machine gun", "Fusillade", "Artillery fire", "Cap gun"],
    "explosiones": ["Explosion", "Boom"],
    "sirena": ["Siren", "Police car (siren)", "Ambulance (siren)", "Fire engine, fire truck (siren)",
               "Civil defense siren"],
    "alarma": ["Alarm", "Car alarm", "Smoke detector, smoke alarm", "Fire alarm", "Buzzer"],
    "coche": ["Vehicle", "Car", "Engine", "Accelerating, revving, vroom", "Skidding", "Tire squeal",
              "Vehicle horn, car horn, honking", "Motorcycle"],
    "cristales": ["Glass", "Shatter"],
    "golpes": ["Smash, crash", "Breaking", "Thump, thud", "Whack, thwack", "Slap, smack"],
    "gritos": ["Screaming", "Yell", "Shout", "Battle cry"],
    "dinero": ["Cash register", "Coin (dropping)"],
}


def categorias(cfg: dict) -> dict[str, list[str]]:
    return dict(cfg.get("sonidos", {}).get("categorias") or CATEGORIAS)


def clasificar_sonidos(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    s = cfg.get("sonidos", {})
    if not s.get("activado", True):
        print("  · desactivado en [sonidos] activado")
        return
    try:
        import torch
        from transformers import ASTFeatureExtractor, ASTForAudioClassification
    except ImportError:
        print("  · AVISO: falta la librería transformers (pip install transformers): se sigue sin clasificar sonidos")
        return

    nombre = s.get("modelo", MODELO)
    print(f"  · cargando {nombre} (la primera vez se descarga, ~350 MB)...")
    extractor = ASTFeatureExtractor.from_pretrained(nombre)
    modelo = ASTForAudioClassification.from_pretrained(nombre)
    disp = "cuda" if torch.cuda.is_available() else "cpu"
    modelo = modelo.to(disp).eval()
    if disp == "cuda":
        modelo = modelo.half()
    clases = {v: int(k) for k, v in modelo.config.id2label.items()}
    cats = {}
    for cat, nombres in categorias(cfg).items():
        idx = [clases[n] for n in nombres if n in clases]
        desconocidas = [n for n in nombres if n not in clases]
        if desconocidas:
            print(f"  · AVISO: «{cat}»: clases que no existen en el modelo: {', '.join(desconocidas)}")
        if idx:
            cats[cat] = idx

    with wave.open(str(trabajo / "juego.wav"), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if sr != extractor.sampling_rate:
        raise SystemExit(f"juego.wav está a {sr} Hz y el modelo necesita {extractor.sampling_rate} Hz")
    segundos = len(x) // sr
    n_vent = max(segundos - VENTANA_S + 1, 1)
    print(f"  · {segundos} s de audio del juego en {n_vent} ventanas ({disp})...")

    # Probabilidad de cada categoría en cada ventana [inicio, inicio + 2 s)
    vent = np.zeros((len(cats), n_vent), dtype=np.float32)
    for a in range(0, n_vent, LOTE):
        trozos = [x[i * sr:(i + VENTANA_S) * sr].astype(np.float32) / 32768.0 for i in range(a, min(a + LOTE, n_vent))]
        ent = extractor(trozos, sampling_rate=sr, return_tensors="pt")["input_values"].to(disp)
        if disp == "cuda":
            ent = ent.half()
        with torch.no_grad():
            p = torch.sigmoid(modelo(input_values=ent).logits.float()).cpu().numpy()
        for c, idx in enumerate(cats.values()):
            vent[c, a:a + len(trozos)] = p[:, idx].max(axis=1)
        if (a // LOTE) % 20 == 0:
            print(f"\r  · {min(a + LOTE, n_vent)}/{n_vent}", end="", flush=True)
    print()

    # Cada segundo lo cubren dos ventanas: vale la MENOR, así un disparo no se extiende a los segundos de al lado
    por_seg = np.zeros((len(cats), segundos), dtype=np.float32)
    for k in range(segundos):
        a, b = max(k - VENTANA_S + 1, 0), min(k, n_vent - 1)
        por_seg[:, k] = vent[:, a:b + 1].min(axis=1)
    umbral = float(s.get("umbral", 0.3))
    guardar_json(trabajo / "sonidos.json", {
        "modelo": nombre,
        "categorias": {cat: [int(round(v * 100)) for v in por_seg[c]] for c, cat in enumerate(cats)},
    })
    resumen = ", ".join(f"{cat} {int((por_seg[c] >= umbral).sum())} s" for c, cat in enumerate(cats))
    print(f"  · {resumen}")
