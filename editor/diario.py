"""Paso 6: junta todo en un "diario" por bloques de N segundos (lo que se dice, se ve y se oye)."""
import json
from pathlib import Path

import numpy as np

from .describir import secuencias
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
    fotos = sorted(cargar_json(trabajo / "fotogramas.json"), key=lambda f: f["t"])
    # Descripciones por secuencias (describir.py): solo las de las secuencias actuales
    validas = {x["id"] for x in secuencias(cfg, fotos)}
    por_id = {}
    if (trabajo / "descripciones.jsonl").exists():
        for linea in (trabajo / "descripciones.jsonl").read_text(encoding="utf-8").splitlines():
            if linea.strip():
                d = json.loads(linea)
                if d.get("id") in validas:
                    por_id[d["id"]] = d  # si se describió varias veces (reintentos), vale la última
    descripciones = sorted(por_id.values(), key=lambda d: d["t"])
    sonidos = cargar_json(trabajo / "sonidos.json")["categorias"] if (trabajo / "sonidos.json").exists() else {}
    umbral_son = float(cfg.get("sonidos", {}).get("umbral", 0.3)) * 100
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
        # Cada secuencia cuenta en el bloque donde cae su punto medio
        dentro = [d for d in descripciones if ini <= (d["t"] + d.get("t_fin", d["t"])) / 2 < fin]
        en_fotos = [f for f in fotos if ini <= f["t"] < fin]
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
            # Segundos del bloque en que suena cada tipo de sonido del juego (sonidos.py)
            "sonidos": {cat: seg for cat, v in sonidos.items()
                        if (seg := sum(x >= umbral_son for x in v[int(ini):int(fin)]))},
            "_mic": float(np.percentile(mic, 90)),
            "_jue": float(np.max(jue)),
            "_esc": max((f.get("cambio", 0) for f in en_fotos), default=0),
            "_mov": max((f.get("mov_cara", 0) for f in en_fotos), default=0),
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
    if b.get("sonidos"):
        partes.append("OYE: " + ", ".join(f"{k} {v}s" for k, v in sorted(b["sonidos"].items(), key=lambda x: -x[1])))
    if b["visto"]:
        partes.append("VE: " + " / ".join(b["visto"]))
    if b["texto_pantalla"]:
        partes.append("PANTALLA: " + " / ".join(b["texto_pantalla"]))
    if b["cara"]:
        partes.append("CARA: " + ", ".join(b["cara"]))
    if b["dicho"]:
        partes.append(f'DICE: "{b["dicho"]}"')
    return " | ".join(partes)
