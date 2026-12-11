"""Paso 5: describe la partida con un modelo de visión local (Ollama), por SECUENCIAS de fotogramas. Reanudable.

No se describe cada fotograma: los fotogramas se agrupan en secuencias de ~`[vision] secuencia_s` segundos (una
secuencia nueva también empieza en un cambio de escena fuerte) y de cada una se mandan `[vision] imagenes`
fotogramas repartidos en una sola petición. Así el modelo ve cómo evoluciona la escena (apuntar y luego disparar,
subir al coche y huir) y se hacen muchas menos llamadas que fotogramas hay.
"""
import json
import time
from pathlib import Path

import numpy as np

from .llm import ollama_chat
from .util import cargar_json, extraer_json, hms

SISTEMA = ("Eres un analista de gameplays de videojuegos. Describes secuencias de fotogramas de forma breve, "
           "objetiva y en español. Respondes solo con JSON.")

PLANTILLA = """{cabecera}{contexto}
Describe lo que ocurre a lo largo de la secuencia: qué hace el jugador y qué cambia de una imagen a otra.
Describe SOLO lo que se ve. No supongas combates, enemigos ni acciones que no se vean claramente.
Puede haber una facecam del jugador en una esquina: no la confundas con el juego.

Responde SOLO con este JSON:
{{"situacion": "menu|carga|exploracion|conduccion|combate|jefe|puzle|dialogo|cinematica|construccion|inventario|comercio|muerte|victoria|otro",
 "descripcion": "qué ocurre en el juego durante la secuencia, máximo 25 palabras",
 "texto_pantalla": "texto importante visible (objetivos, avisos, nombres de zona) o cadena vacía",
 "cara": "expresión del jugador en la facecam si se ve, 1-3 palabras, o cadena vacía",
 "interes": 1}}
interes (sé estricto, la mayoría de secuencias de una partida son 1 o 2):
1 = no pasa nada: caminar, navegar, conducir sin más, recolectar, menús, inventario, pantallas de carga.
2 = algo de actividad normal: construir, craftear, saquear una caja, explorar un sitio nuevo.
3 = tensión: se ven otros jugadores o enemigos, se apunta con un arma.
4 = acción: disparos, combate, persecución, explosiones.
5 = momento clave: muerte (propia o de otro), victoria, gran botín, sorpresa enorme."""

MIN_SECUENCIA_S = 3.0  # un cambio de escena no parte una secuencia que aún no dura esto


def secuencias(cfg: dict, fotos: list[dict]) -> list[dict]:
    """Agrupa los fotogramas (fotogramas.json, ordenados por t) en secuencias a describir.

    Devuelve [{id, t, t_fin, archivos (los que se mandan al modelo)}]. El id depende de los fotogramas y de la
    configuración: si cambia algo, la secuencia se describe de nuevo."""
    v = cfg["vision"]
    dur = float(v.get("secuencia_s", 10))
    n_img = max(1, int(v.get("imagenes", 4)))
    fotos = sorted(fotos, key=lambda f: f["t"])
    if not fotos:
        return []
    paso = float(np.median(np.diff([f["t"] for f in fotos]))) if len(fotos) > 1 else dur
    cambios = [f.get("cambio", 0) for f in fotos[1:]]
    # Cambio de escena fuerte: de lo más alto de la sesión y, en todo caso, un salto claro de imagen
    fuerte = max(float(np.percentile(cambios, 97)) if cambios else 0.0, 25.0)

    grupos, actual = [], []
    for f in fotos:
        if actual:
            lleva = f["t"] - actual[0]["t"]
            if lleva >= dur or (f.get("cambio", 0) >= fuerte and lleva >= MIN_SECUENCIA_S) or f["t"] - actual[-1]["t"] > 3 * paso:
                grupos.append(actual)
                actual = []
        actual.append(f)
    if actual:
        grupos.append(actual)

    res = []
    for g in grupos:
        idx = sorted({round(i) for i in np.linspace(0, len(g) - 1, min(n_img, len(g)))})
        elegidos = [g[i]["archivo"] for i in idx]
        res.append({"id": f"{g[0]['archivo']}-{g[-1]['archivo']}-{'.'.join(e[2:-4].lstrip('0') for e in elegidos)}",
                    "t": g[0]["t"], "t_fin": round(g[-1]["t"] + paso, 2), "archivos": elegidos})
    return res


def describir_fotogramas(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    v = cfg["vision"]
    secs = secuencias(cfg, cargar_json(trabajo / "fotogramas.json"))
    validas = {s["id"] for s in secs}
    salida = trabajo / "descripciones.jsonl"

    # Se conservan solo las descripciones de las secuencias actuales (las de otra configuración o de la versión
    # anterior, que describía fotogramas sueltos, se descartan) y sin los fallos, que se reintentan.
    hechas = {}
    if salida.exists():
        for linea in salida.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(linea)
            except json.JSONDecodeError:
                continue
            if d.get("id") in validas and "error" not in d:
                hechas[d["id"]] = d
        salida.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in hechas.values()), encoding="utf-8")

    ctx = cfg["montaje"].get("contexto_juego", "").strip()
    contexto = (f"\nContexto del juego (solo para reconocer sus elementos; no significa que eso esté pasando en "
                f"estas imágenes): {ctx}") if ctx else ""
    pendientes = [s for s in secs if s["id"] not in hechas]
    n_fotos = sum(len(s["archivos"]) for s in secs)
    print(f"  · {len(secs)} secuencias de ~{float(v.get('secuencia_s', 10)):g} s ({n_fotos} imágenes): "
          f"{len(hechas)} ya descritas, {len(pendientes)} pendientes (modelo {v['modelo']})")

    t0 = time.time()
    fallos_seguidos = 0
    with open(salida, "a", encoding="utf-8") as out:
        for n, s in enumerate(pendientes, 1):
            imagenes = [(trabajo / "fotogramas" / a).read_bytes() for a in s["archivos"]]
            if len(imagenes) > 1:
                cabecera = (f"Estas {len(imagenes)} imágenes son fotogramas SEGUIDOS de un gameplay, en orden, de "
                            f"{hms(s['t'])} a {hms(s['t_fin'])} ({round(s['t_fin'] - s['t'])} s).")
            else:
                cabecera = f"Esta imagen es un fotograma de un gameplay ({hms(s['t'])})."
            prompt = PLANTILLA.format(cabecera=cabecera, contexto=contexto)
            try:
                d = extraer_json(ollama_chat(v["url"], v["modelo"], SISTEMA, prompt, imagenes))
                fallos_seguidos = 0
            except Exception as e:  # una secuencia rara no debe parar todo
                fallos_seguidos += 1
                if fallos_seguidos >= 5 and n == fallos_seguidos:
                    raise SystemExit(f"No puedo usar Ollama ({v['url']}, modelo {v['modelo']}): {str(e)[:200]}\n"
                                     "¿Está abierto Ollama y descargado el modelo (ollama pull)? Lo descrito se conserva; "
                                     "vuelve a pulsar ▶ Analizar cuando esté listo.")
                d = {"situacion": "otro", "descripcion": "", "texto_pantalla": "", "cara": "",
                     "interes": 1, "error": str(e)[:200]}
            d.update(id=s["id"], t=s["t"], t_fin=s["t_fin"], archivos=s["archivos"])
            out.write(json.dumps(d, ensure_ascii=False) + "\n")
            out.flush()
            if n % 5 == 0 or n == len(pendientes):
                ritmo = (time.time() - t0) / n
                print(f"\r  · {n}/{len(pendientes)}  vídeo {hms(s['t'])}  "
                      f"quedan ~{hms(ritmo * (len(pendientes) - n))}", end="", flush=True)
    print()
