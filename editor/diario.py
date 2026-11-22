"""Paso 6: junta todo en un "diario" por bloques de N segundos (lo que se dice, se ve y se oye)."""
import json
from pathlib import Path

import numpy as np

from .util import cargar_json, guardar_json, hms, info_entrada


def _rango_0_9(valores: list[float]) -> list[int]:
    """Convierte valores a 0-9 según su percentil dentro de todo el vídeo."""
    a = np.asarray(valores, dtype=float)
    if a.size == 0 or np.ptp(a) == 0:
        return [0] * len(valores)
    orden = a.argsort().argsort()
    return [int(x) for x in np.floor(orden / max(len(a) - 1, 1) * 9.999)]


def crear_diario(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    bloque = float(cfg["diario"]["bloque_s"])
    duracion = info_entrada(cfg)["duracion"]

    transcripcion = cargar_json(trabajo / "transcripcion.json")
    audio = cargar_json(trabajo / "audio.json")
    fotos = {f["archivo"]: f for f in cargar_json(trabajo / "fotogramas.json")}
    por_archivo = {}  # si un fotograma se describió varias veces (reintentos), vale la última
    if (trabajo / "descripciones.jsonl").exists():
        for linea in (trabajo / "descripciones.jsonl").read_text(encoding="utf-8").splitlines():
            if linea.strip():
                d = json.loads(linea)
                if d.get("archivo") not in fotos:
                    continue  # de una extracción anterior
                d.update({k: fotos[d["archivo"]].get(k, 0) for k in ("cambio", "mov_cara")})
                d["t"] = fotos[d["archivo"]]["t"]
                por_archivo[d["archivo"]] = d
    descripciones = sorted(por_archivo.values(), key=lambda d: d["t"])
    palabras = [w for s in transcripcion for w in s["palabras"]]
    if "juego_exceso_db" not in audio:
        raise SystemExit("audio.json es de una versión anterior. Repite desde el paso de audio: --desde audio")
    exceso = audio["juego_exceso_db"]
    umbral = float(cfg["ajuste"].get("umbral_accion_db", 20))

    bloques = []
    n = int(np.ceil(duracion / bloque))
    for i in range(n):
        ini, fin = i * bloque, min((i + 1) * bloque, duracion)
        if fin - ini < 1:
            continue
        dentro = [d for d in descripciones if ini <= d["t"] < fin]
        texto = " ".join(w["p"] for w in palabras if ini <= w["ini"] < fin)
        mic = audio["micro_db"][int(ini):int(fin) + 1] or [-100]
        jue = audio["juego_db"][int(ini):int(fin) + 1] or [-100]
        exc = exceso[int(ini):int(fin)]
        vistos = []
        for d in dentro:  # quita descripciones repetidas seguidas
            txt = d.get("descripcion", "").strip()
            if txt and (not vistos or vistos[-1] != txt):
                vistos.append(txt)
        bloques.append({
            "ini": round(ini, 2), "fin": round(fin, 2),
            "situacion": max((d.get("situacion", "otro") for d in dentro),
                             key=lambda s: sum(x.get("situacion") == s for x in dentro), default="?"),
            "interes": max((int(d.get("interes", 1) or 1) for d in dentro), default=1),
            "visto": vistos,
            "texto_pantalla": sorted({d["texto_pantalla"] for d in dentro if d.get("texto_pantalla")}),
            "cara": sorted({d["cara"] for d in dentro if d.get("cara")}),
            "dicho": texto,
            # Segundos del bloque con acción en el juego (disparos, golpes, explosiones) y la más fuerte
            "accion": sum(e >= umbral for e in exc),
            "accion_max": round(max(exc, default=0), 0),
            "_mic": float(np.percentile(mic, 90)),
            "_jue": float(np.max(jue)),
            "_esc": max((d.get("cambio", 0) for d in dentro), default=0),
            "_mov": max((d.get("mov_cara", 0) for d in dentro), default=0),
            "_palabras": len(texto.split()),
        })

    for clave, nueva in (("_mic", "voz"), ("_jue", "juego"), ("_esc", "escena"),
                         ("_mov", "reaccion"), ("_palabras", "habla")):
        for b, v in zip(bloques, _rango_0_9([b[clave] for b in bloques])):
            b[nueva] = v
    for b in bloques:
        for k in [k for k in b if k.startswith("_")]:
            del b[k]

    guardar_json(trabajo / "diario.json", bloques)
    (trabajo / "diario.txt").write_text("\n".join(linea_diario(b) for b in bloques), encoding="utf-8")
    print(f"  · {len(bloques)} bloques de {bloque:g} s")


def linea_diario(b: dict) -> str:
    partes = [f"[{hms(b['ini'])}-{hms(b['fin'])}] {b['situacion']} int={b['interes']} "
              f"ACCION={b.get('accion', 0)}s/{int(b['fin'] - b['ini'])}s fuerza={int(b.get('accion_max', 0))} "
              f"voz={b['voz']} juego={b['juego']} escena={b['escena']} reac={b['reaccion']}"]
    if b["visto"]:
        partes.append("VE: " + " / ".join(b["visto"]))
    if b["texto_pantalla"]:
        partes.append("PANTALLA: " + " / ".join(b["texto_pantalla"]))
    if b["cara"]:
        partes.append("CARA: " + ", ".join(b["cara"]))
    if b["dicho"]:
        partes.append(f'DICE: "{b["dicho"]}"')
    return " | ".join(partes)
