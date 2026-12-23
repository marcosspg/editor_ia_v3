"""Paso «cronica»: la IA ve la partida entera EN ORDEN y la entiende, como un editor que la visiona antes de cortar.

No depende de las instrucciones de edición: es el «visionado» de la sesión y se hace una vez. Lee el diario por
tramos de `[cronica] ventana_min` llevando un ESTADO acumulado (dónde está el jugador, qué tiene, qué pretende,
qué conflictos hay abiertos), así sabe POR QUÉ pasa cada cosa: no es lo mismo disparar defendiendo tu base que
asaltando otra. Divide la sesión en EPISODIOS contiguos (qué pasa, por qué, cómo acaba, interés) agrupados en HILOS
(historias que cruzan varios episodios: el raid a la base, conseguir dinero para algo...).

Salida: cronica.json (+ cronica.txt, legible) y cronica/tramo_*.json (reanudable).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .diario import linea_diario
from .llm import pedir_json
from .util import a_segundos, cargar_json, guardar_json, hms

SISTEMA = ("Eres un editor de vídeo experto en gameplays de YouTube en español. Antes de editar, visionas la partida "
           "entera y tomas notas: entiendes qué pasa, por qué pasa (qué pretende el jugador, de dónde viene cada "
           "situación) y cómo acaba, igual que lo entendería un espectador atento. Respondes solo con JSON.")

LEYENDA = """Formato del diario: cada línea es un bloque de 30 s.
- DICE: lo que comenta el jugador (transcripción automática, puede tener errores). Suele ser la MEJOR pista de lo
  que pasa y de por qué: explica qué intenta, qué le ha pasado, qué ha ganado o perdido.
- ACCION=Ns/30s: segundos con acción en el audio del juego (disparos, golpes, impactos). fuerza = cuánto destaca.
  Fiable. ACCION=0 = en el juego no suena nada destacado.
- OYE: sonidos del juego reconocidos por un clasificador (disparos, sirena, coche, alarma...) y sus segundos. Fiable,
  aunque puede confundir sonidos parecidos o lejanos.
- VE: lo que describe un modelo de visión pequeño en secuencias de ~10 s. Poco fiable: puede inventar o mezclar
  cosas. Úsalo como apoyo (lugar, situación general), nunca para afirmar algo que lo demás contradice.
- PANTALLA: texto visible. situacion/int: clasificación de la visión (poco fiable).
- voz/juego/escena/reac: intensidad 0-9 relativa a toda la sesión (volumen de la voz, del juego, cambio de imagen,
  movimiento de la cara del jugador)."""

PROMPT = """{contexto}{estado}{hilos}{en_curso}{leyenda}

DIARIO del tramo {ini} - {fin}:
{diario}

TAREA: toma tus notas de editor de este tramo.
1. "episodios": divide el tramo en episodios CONTIGUOS que lo cubran entero (sin huecos ni solapes), cada vez que
   cambia lo que el jugador está haciendo o intentando (otro objetivo, otro lugar, una pelea que empieza, una huida,
   la vuelta a base, una charla...). Normalmente de 1 a 6 minutos; nunca de menos de 30 s.
   - "que_pasa": 2-4 frases con lo que pasa EN CONTEXTO: por qué ocurre (de dónde viene, qué pretende el jugador),
     cómo se desarrolla. Basado en lo que dice el jugador y en las señales fiables; no te inventes nada.
   - "objetivo": qué intenta el jugador. "resultado": cómo acaba (consigue, pierde, huye, muere, gana X...).
   - "tipo": atraco, pelea, defensa, persecucion, huida, viaje, preparacion, gestion, comercio, apuesta, exploracion,
     charla, espera, menu, otro (o el que mejor lo describa).
   - "interes" 1-5 para un espectador (1 = relleno: viajar, esperar, menús; 3 = se entiende y aporta a la historia;
     5 = momento clave: gran botín, muerte, giro, clímax, algo muy gracioso). "por_que_interesa": una frase.
   - "claves": los instantes concretos más importantes del episodio (inicio de la pelea, una baja, el botín, una
     frase que lo explica o una reacción buena), con su tiempo HH:MM:SS.
   - "hilo": nombre corto de la historia a la que pertenece (reutiliza los nombres de hilos existentes; uno nuevo
     si empieza otra historia).
   - "continua": true solo en el último episodio si sigue en curso al acabar el tramo.
2. "hilos": los hilos que aparecen en este tramo, con su resumen ACTUALIZADO (cómo va esa historia hasta ahora).
3. "estado": cómo queda la partida al final del tramo: dónde está el jugador, qué lleva o ha ganado, qué pretende,
   conflictos abiertos (alguien le persigue, su base está en peligro...). 2-4 frases.

Responde SOLO con este JSON:
{{"episodios": [{{"inicio": "HH:MM:SS", "fin": "HH:MM:SS", "titulo": "", "que_pasa": "", "objetivo": "",
   "resultado": "", "tipo": "", "interes": 3, "por_que_interesa": "", "claves": [{{"t": "HH:MM:SS", "que": ""}}],
   "hilo": "", "continua": false}}],
 "hilos": [{{"nombre": "", "resumen": ""}}],
 "estado": ""}}"""


def firma(cfg: dict) -> str:
    c = cfg.get("cronica", {})
    partes = [cfg["montaje"].get("contexto_juego", "").strip(), c.get("ventana_min", 10)]
    return hashlib.sha1(json.dumps(partes, ensure_ascii=False).encode()).hexdigest()[:12]


def _contexto(cfg: dict) -> str:
    c = cfg["montaje"].get("contexto_juego", "").strip()
    return f"CONTEXTO DEL JUEGO Y DE LA SESIÓN: {c}\n\n" if c else ""


def crear_cronica(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    carpeta = trabajo / "cronica"
    carpeta.mkdir(exist_ok=True)
    bloques = cargar_json(trabajo / "diario.json")
    ventana = float(cfg.get("cronica", {}).get("ventana_min", 10)) * 60

    tramos, actual = [], []
    for b in bloques:
        if actual and b["ini"] - actual[0]["ini"] >= ventana:
            tramos.append(actual)
            actual = []
        actual.append(b)
    if actual:
        if tramos and actual[-1]["fin"] - actual[0]["ini"] < ventana / 3:
            tramos[-1] += actual  # un último trozo muy corto va con el anterior
        else:
            tramos.append(actual)

    episodios, hilos, estado = [], {}, ""
    for i, tramo in enumerate(tramos, 1):
        ini, fin = tramo[0]["ini"], tramo[-1]["fin"]
        destino = carpeta / f"tramo_{i:03d}.json"
        r = cargar_json(destino) if destino.exists() else None
        if not r or r.get("firma") != firma(cfg) or r.get("tramo", {}).get("ini") != ini:
            print(f"  · tramo {i}/{len(tramos)}  ({hms(ini)} - {hms(fin)})")
            txt_estado = f"CÓMO ESTÁ LA PARTIDA AL EMPEZAR ESTE TRAMO:\n{estado}\n\n" if estado else \
                "Este es el PRINCIPIO de la sesión.\n\n"
            txt_hilos = ("HISTORIAS (HILOS) HASTA AHORA:\n" + "\n".join(f"- {n}: {h}" for n, h in hilos.items()) + "\n\n"
                         if hilos else "")
            previo = episodios[-1] if episodios else None
            txt_curso = (f"EPISODIO QUE VENÍA EN CURSO (continúalo con el mismo título si sigue): "
                         f"«{previo['titulo']}» desde {hms(previo['inicio'])}: {previo['que_pasa']}\n\n"
                         if previo and previo.get("continua") else "")
            prompt = PROMPT.format(contexto=_contexto(cfg), estado=txt_estado, hilos=txt_hilos, en_curso=txt_curso,
                                   leyenda=LEYENDA, ini=hms(ini), fin=hms(fin),
                                   diario="\n".join(linea_diario(b) for b in tramo))
            r = pedir_json(cfg, SISTEMA, prompt)
            r.update(firma=firma(cfg), tramo={"ini": ini, "fin": fin})
            guardar_json(destino, r)
        estado = r.get("estado", estado)
        for h in r.get("hilos", []):
            if h.get("nombre"):
                hilos[h["nombre"]] = h.get("resumen", "")
        for e in _normalizar(r.get("episodios", []), ini, fin):
            previo = episodios[-1] if episodios else None
            if previo and previo.get("continua") and e["titulo"] == previo["titulo"] and abs(e["inicio"] - ini) < 31:
                previo.update(fin=e["fin"], que_pasa=f"{previo['que_pasa']} {e['que_pasa']}".strip(),
                              resultado=e["resultado"] or previo["resultado"], continua=e["continua"],
                              interes=max(previo["interes"], e["interes"]), claves=previo["claves"] + e["claves"],
                              por_que_interesa=e["por_que_interesa"] or previo["por_que_interesa"])
            else:
                episodios.append(e)

    for n, e in enumerate(episodios, 1):
        e["id"] = f"E{n:03d}"
        e.pop("continua", None)
    guardar_json(trabajo / "cronica.json", {"firma": firma(cfg), "episodios": episodios,
                                            "hilos": [{"nombre": n, "resumen": h} for n, h in hilos.items()],
                                            "estado_final": estado})
    (trabajo / "cronica.txt").write_text(texto_cronica(episodios, hilos), encoding="utf-8")
    print(f"  · {len(episodios)} episodios en {len(hilos)} hilos (léelos en cronica.txt)")


def _normalizar(lista: list[dict], ini: float, fin: float) -> list[dict]:
    """Tiempos a segundos, dentro del tramo, ordenados y contiguos."""
    res = []
    for e in lista:
        try:
            a, b = a_segundos(e["inicio"]), a_segundos(e["fin"])
        except (KeyError, ValueError, TypeError):
            continue
        claves = []
        for c in e.get("claves") or []:
            try:
                claves.append({"t": a_segundos(c["t"]), "que": str(c.get("que", ""))})
            except (KeyError, ValueError, TypeError):
                pass
        try:
            interes = max(1, min(5, int(e.get("interes", 3))))
        except (ValueError, TypeError):
            interes = 3
        res.append({"inicio": max(a, ini), "fin": min(b, fin), "titulo": str(e.get("titulo", "")).strip(),
                    "que_pasa": str(e.get("que_pasa", "")).strip(), "objetivo": str(e.get("objetivo", "")).strip(),
                    "resultado": str(e.get("resultado", "")).strip(), "tipo": str(e.get("tipo", "")).strip(),
                    "interes": interes, "por_que_interesa": str(e.get("por_que_interesa", "")).strip(),
                    "claves": claves, "hilo": str(e.get("hilo", "")).strip(), "continua": bool(e.get("continua"))})
    res = sorted((e for e in res if e["fin"] > e["inicio"]), key=lambda e: e["inicio"])
    if not res:
        return [{"inicio": ini, "fin": fin, "titulo": "(sin notas)", "que_pasa": "", "objetivo": "", "resultado": "",
                 "tipo": "otro", "interes": 1, "por_que_interesa": "", "claves": [], "hilo": "", "continua": False}]
    # Contiguos: cada episodio acaba donde empieza el siguiente (los que se quedan sin duración, fuera)
    res[0]["inicio"] = ini
    for _ in range(2):
        for a, b in zip(res, res[1:]):
            a["fin"] = b["inicio"]
        res[-1]["fin"] = fin
        res = [e for e in res if e["fin"] - e["inicio"] >= 1] or res[-1:]
    res[0]["inicio"] = ini
    return res


def linea_episodio(e: dict, detalle: bool = True) -> str:
    s = (f"{e['id']} [{hms(e['inicio'])}-{hms(e['fin'])}] ({int(e['fin'] - e['inicio'])} s) {e['tipo']} "
         f"interés={e['interes']} hilo={e['hilo'] or '-'} | {e['titulo']}: {e['que_pasa']}")
    if e.get("resultado"):
        s += f" Resultado: {e['resultado']}."
    if detalle and e.get("claves"):
        s += " Claves: " + "; ".join(f"{hms(c['t'])} {c['que']}" for c in e["claves"])
    return s


def texto_cronica(episodios: list[dict], hilos: dict) -> str:
    out = ["HILOS (historias de la sesión):"] + [f"- {n}: {h}" for n, h in hilos.items()] + ["", "EPISODIOS:"]
    for e in episodios:
        out.append(f"\n{e['id']}  {hms(e['inicio'])} - {hms(e['fin'])}  [{e['tipo']}, interés {e['interes']}, "
                   f"hilo: {e['hilo'] or '-'}]\n  {e['titulo']}\n  {e['que_pasa']}")
        if e["objetivo"] or e["resultado"]:
            out.append(f"  Objetivo: {e['objetivo'] or '-'} -> Resultado: {e['resultado'] or '-'}")
        if e["por_que_interesa"]:
            out.append(f"  Interesa: {e['por_que_interesa']}")
        for c in e["claves"]:
            out.append(f"    · {hms(c['t'])} {c['que']}")
    return "\n".join(out) + "\n"
