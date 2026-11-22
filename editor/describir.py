"""Paso 5: describe cada fotograma con un modelo de visión local (Ollama). Reanudable."""
import json
import time
from pathlib import Path

from .llm import ollama_chat
from .util import cargar_json, extraer_json, hms

SISTEMA = ("Eres un analista de gameplays de videojuegos. Describes fotogramas de forma breve, "
           "objetiva y en español. Respondes solo con JSON.")

PLANTILLA = """Describe este fotograma de un gameplay.{contexto}
Describe SOLO lo que se ve en ESTA imagen. No supongas combates, enemigos ni acciones que no se vean claramente.
Puede haber una facecam del jugador en una esquina: no la confundas con el juego.

Responde SOLO con este JSON:
{{"situacion": "menu|carga|exploracion|combate|jefe|puzle|dialogo|cinematica|construccion|inventario|muerte|victoria|otro",
 "descripcion": "qué ocurre en el juego, máximo 20 palabras",
 "texto_pantalla": "texto importante visible (objetivos, avisos, nombres de zona) o cadena vacía",
 "cara": "expresión del jugador en la facecam si se ve, 1-3 palabras, o cadena vacía",
 "interes": 1}}
interes (sé estricto, la mayoría de fotogramas de una partida son 1 o 2):
1 = no pasa nada: caminar, navegar, recolectar, menús, inventario, pantallas de carga.
2 = algo de actividad normal: construir, craftear, saquear una caja, explorar un sitio nuevo.
3 = tensión: se ven otros jugadores o enemigos, se apunta con un arma.
4 = acción: disparos, combate, persecución, explosiones.
5 = momento clave: muerte (propia o de otro), victoria, gran botín, sorpresa enorme."""


def describir_fotogramas(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    v = cfg["vision"]
    fotos = cargar_json(trabajo / "fotogramas.json")
    salida = trabajo / "descripciones.jsonl"

    hechos = set()
    if salida.exists():
        for linea in salida.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(linea)
            except json.JSONDecodeError:
                continue
            if "error" in d:  # falló (p. ej. Ollama apagado): se vuelve a intentar
                hechos.discard(d.get("archivo"))
            else:
                hechos.add(d.get("archivo"))

    ctx = cfg["montaje"].get("contexto_juego", "").strip()
    prompt = PLANTILLA.format(contexto=(f"\nContexto del juego (solo para reconocer sus elementos; no significa "
                                        f"que eso esté pasando en esta imagen): {ctx}") if ctx else "")
    pendientes = [f for f in fotos if f["archivo"] not in hechos]
    print(f"  · {len(hechos)} ya descritos, {len(pendientes)} pendientes (modelo {v['modelo']})")

    t0 = time.time()
    fallos_seguidos = 0
    with open(salida, "a", encoding="utf-8") as out:
        for n, f in enumerate(pendientes, 1):
            imagen = (trabajo / "fotogramas" / f["archivo"]).read_bytes()
            try:
                d = extraer_json(ollama_chat(v["url"], v["modelo"], SISTEMA, prompt, [imagen]))
                fallos_seguidos = 0
            except Exception as e:  # un fotograma raro no debe parar todo
                fallos_seguidos += 1
                if fallos_seguidos >= 5 and n == fallos_seguidos:
                    raise SystemExit(f"No puedo usar Ollama ({v['url']}, modelo {v['modelo']}): {str(e)[:200]}\n"
                                     "¿Está abierto Ollama y descargado el modelo (ollama pull)? Lo descrito se conserva; "
                                     "vuelve a pulsar ▶ Analizar cuando esté listo.")
                d = {"situacion": "otro", "descripcion": "", "texto_pantalla": "", "cara": "",
                     "interes": 1, "error": str(e)[:200]}
            d["archivo"], d["t"] = f["archivo"], f["t"]
            out.write(json.dumps(d, ensure_ascii=False) + "\n")
            out.flush()
            if n % 10 == 0 or n == len(pendientes):
                ritmo = (time.time() - t0) / n
                print(f"\r  · {n}/{len(pendientes)}  vídeo {hms(f['t'])}  "
                      f"quedan ~{hms(ritmo * (len(pendientes) - n))}", end="", flush=True)
    print()
