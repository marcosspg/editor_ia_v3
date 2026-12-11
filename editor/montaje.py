"""Pasos 7 y 8: la IA entiende la partida (1.ª pasada) y elige los momentos (2.ª pasada).

Las dos pasadas siguen las INSTRUCCIONES DE EDICIÓN del usuario ([montaje] instrucciones): qué historia contar,
qué tipo de jugadas destacar, cuánto debe durar… Sin instrucciones, se hace un resumen con progresión centrado en
lo que pasa en el juego.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .diario import linea_diario
from .llm import pedir_json
from .util import a_segundos, cargar_json, guardar_json, hms, info_entrada

SISTEMA = ("Eres un editor de vídeo experto en YouTube gaming en español. Entiendes cómo avanza una "
           "partida y sabes resumir horas de gameplay en un vídeo con hilo narrativo: el espectador "
           "debe entender siempre qué se intenta, por qué importa y cómo se avanza. Sigues al pie de la letra "
           "las instrucciones del creador del vídeo. Respondes solo con JSON.")

LEYENDA = """Formato del diario: cada línea es un bloque de tiempo.
- ACCION=Ns/30s: segundos del bloque con acción en el juego detectada en el audio del juego (disparos, golpes,
  explosiones, impactos). fuerza = cuánto destaca el sonido más fuerte (más de 30 = muy fuerte).
  Es la señal MÁS FIABLE de que hay acción. ACCION=0 significa que en el juego no suena nada destacado
  (caminar, navegar, recolectar en calma, menús, comerciar…).
- OYE: segundos del bloque en que un clasificador de sonidos reconoce cada tipo de sonido en el audio del juego
  (disparos, sirena, explosiones, coche, alarma, cristales, gritos...). Es fiable: no se inventa sonidos, aunque
  puede confundir sonidos parecidos o lejanos.
- situacion/int: lo que detecta un modelo de visión al ver una secuencia de imágenes (int 1-5 = interés visual).
  Es poco fiable: puede inventarse cosas, úsalo solo como apoyo.
- voz/juego/escena/reac: intensidad 0-9 relativa al vídeo completo (volumen de la voz, volumen del juego,
  cambio de imagen, movimiento de la cara del jugador). 8-9 = de lo más intenso de toda la sesión.
- VE: lo que se ve. PANTALLA: texto en pantalla. DICE: lo que comenta el jugador (transcripción automática,
  puede tener errores)."""

INSTRUCCIONES_POR_DEFECTO = ("Un resumen de la partida con progresión (planteamiento, desarrollo, momentos fuertes y "
                             "cierre) centrado en lo que pasa en el juego, sin relleno.")

PASADA1 = """{contexto}INSTRUCCIONES DEL CREADOR PARA EL VÍDEO FINAL (lo más importante):
{instrucciones}
{anterior}
{leyenda}

DIARIO del tramo {ini} - {fin}:
{diario}

TAREA: analiza este tramo y devuelve:
1. "capitulos": divide el tramo en etapas de la partida (qué objetivo se persigue y cómo acaba).
2. "momentos": los fragmentos que podrían entrar en el vídeo que piden las instrucciones.
   - Busca sobre todo lo que las instrucciones piden contar, aunque no sea acción: si piden mostrar que se
     vende el botín o que se vuelve a base, esos momentos son tan importantes como un combate.
   - Salvo que las instrucciones digan otra cosa, lo que PASA EN EL JUEGO manda sobre lo que comenta el jugador.
     Los combates, muertes, emboscadas y saqueos suelen estar en los bloques con ACCION alta.
   - Un momento en el que solo se camina o navega mientras el jugador habla NO vale por sí solo, salvo que sea
     imprescindible para la historia que piden (y entonces que dure poco: solo lo que importa).
   - Ajusta cada momento a lo que interesa: empieza justo antes y termina cuando se resuelve. Entre 5 y 90 s.
     No te preocupes por cortar frases: el programa amplía los cortes para que las frases del jugador queden
     enteras y quita los tiempos muertos (tramos sin voz ni acción) de dentro de cada momento.
   - "sin_recorte": true si el momento hay que verlo seguido aunque tenga silencios sin acción (p. ej. una
     transacción en una tienda, un recorrido que las instrucciones piden mostrar). Normalmente false.
   - "encaja": cómo sirve este momento a las instrucciones (una frase).
   - Usa tiempos absolutos HH:MM:SS dentro del tramo.
3. "resumen": 2-4 frases de cómo avanza la partida en este tramo (estado al final del tramo).

Tipos de momento: contexto, objetivo, intento, fracaso, logro, giro, combate, botin, comercio, viaje, humor,
reaccion, cierre.
"depende_de": qué hay que haber visto antes para entender este momento (vacío si nada).

Responde SOLO con este JSON:
{{"capitulos": [{{"inicio": "HH:MM:SS", "fin": "HH:MM:SS", "titulo": "", "objetivo": "", "resultado": ""}}],
 "momentos": [{{"inicio": "HH:MM:SS", "fin": "HH:MM:SS", "tipo": "", "descripcion": "", "encaja": "",
               "importancia": 3, "depende_de": "", "sin_recorte": false}}],
 "resumen": ""}}"""

PASADA2 = """{contexto}INSTRUCCIONES DEL CREADOR PARA EL VÍDEO FINAL (síguelas al pie de la letra):
{instrucciones}

Tienes el análisis completo de una sesión de {total}. Elige los momentos que forman el vídeo que piden las
instrucciones. Tiene que tener sentido de principio a fin (el espectador entiende qué se intenta y cómo avanza),
no ser una lista de jugadas sueltas, y no puede tener relleno: cada segundo tiene que aportar a lo que se pide.

Reglas:
- Orden cronológico.
- Si eliges un momento con "depende_de", elige también el momento que lo explica.
- Si las instrucciones describen una secuencia (p. ej. matar, saquear, vender, volver a base), asegúrate de que
  cada parte de esa secuencia aparece cada vez que se cuenta.
- Salvo que las instrucciones digan otra cosa, lo que pasa en el juego es lo principal y los comentarios del
  jugador acompañan.
- Evita repetir el mismo tipo de jugada si no aporta algo nuevo.
- DURACIÓN: {regla_duracion}

RESUMEN DE LA PARTIDA POR TRAMOS:
{resumenes}

CAPÍTULOS:
{capitulos}

MOMENTOS CANDIDATOS (id | inicio-fin | duración | tipo | importancia | descripción | cómo encaja | depende de):
{momentos}

Responde SOLO con este JSON:
{{"titulo": "título sugerido para el vídeo", "arco": "2-3 frases con la historia que cuenta el montaje",
 "seleccion": [{{"id": "M001", "motivo": "por qué entra y qué aporta a lo que piden las instrucciones"}}]}}"""


def _contexto(cfg: dict) -> str:
    c = cfg["montaje"].get("contexto_juego", "").strip()
    return f"CONTEXTO DEL JUEGO Y DE LA SESIÓN: {c}\n\n" if c else ""


def _instrucciones(cfg: dict) -> str:
    return cfg["montaje"].get("instrucciones", "").strip() or INSTRUCCIONES_POR_DEFECTO


def duracion_pedida(texto: str) -> float | None:
    """Minutos que piden las instrucciones ("un vídeo de 15 minutos", "1 hora", "10 min"…), o None."""
    t = texto.lower().replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h\b|horas?)", t)
    if m:
        return float(m.group(1)) * 60
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:min\b|mins\b|minutos?)", t)
    return float(m.group(1)) if m else None


def limites_duracion(cfg: dict, total: float) -> tuple[float, float, bool]:
    """(mínimo, máximo, pedida) en segundos. Si las instrucciones piden una duración, manda esa."""
    m = cfg["montaje"]
    pedida = duracion_pedida(m.get("instrucciones", ""))
    if pedida:
        smax = min(total, pedida * 60 * 1.08)
        return min(pedida * 60 * 0.9, smax), smax, True
    smax = min(m["duracion_max"] * 60, total * float(m.get("proporcion_max", 0.35)))
    return min(m["duracion_min"] * 60, smax * 0.8), smax, False


def _firma(*partes) -> str:
    return hashlib.sha1(json.dumps(partes, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def firma_pasada1(cfg: dict) -> str:
    m = cfg["montaje"]
    return _firma(m.get("instrucciones", "").strip(), m.get("contexto_juego", "").strip())


def firma_pasada2(cfg: dict) -> str:
    m = cfg["montaje"]
    return _firma(firma_pasada1(cfg), m.get("duracion_min"), m.get("duracion_max"), m.get("proporcion_max"))


def pasada1(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    carpeta = trabajo / "pasada1"
    carpeta.mkdir(exist_ok=True)
    bloques = cargar_json(trabajo / "diario.json")
    ventana = float(cfg["montaje"]["ventana_min"]) * 60
    instrucciones = _instrucciones(cfg)
    print(f"  · instrucciones: {instrucciones}")

    tramos, actual = [], []
    for b in bloques:
        if actual and b["ini"] - actual[0]["ini"] >= ventana:
            tramos.append(actual)
            actual = []
        actual.append(b)
    if actual:
        tramos.append(actual)

    resumenes = []
    for i, tramo in enumerate(tramos, 1):
        destino = carpeta / f"tramo_{i:03d}.json"
        ini, fin = tramo[0]["ini"], tramo[-1]["fin"]
        if destino.exists():
            r = cargar_json(destino)
        else:
            print(f"  · tramo {i}/{len(tramos)}  ({hms(ini)} - {hms(fin)})")
            anterior = ""
            if resumenes:
                anterior = "\nLO QUE HA PASADO ANTES EN LA PARTIDA:\n" + "\n".join(resumenes[-6:]) + "\n"
            prompt = PASADA1.format(contexto=_contexto(cfg), instrucciones=instrucciones, anterior=anterior,
                                    leyenda=LEYENDA, ini=hms(ini), fin=hms(fin),
                                    diario="\n".join(linea_diario(b) for b in tramo))
            r = pedir_json(cfg, SISTEMA, prompt)
            r["tramo"] = {"ini": ini, "fin": fin}
            guardar_json(destino, r)
        resumenes.append(f"[{hms(ini)}-{hms(fin)}] {r.get('resumen', '')}")

    # Une todos los tramos y normaliza
    capitulos, momentos = [], []
    for destino in sorted(carpeta.glob("tramo_*.json")):
        r = cargar_json(destino)
        t_ini, t_fin = r["tramo"]["ini"], r["tramo"]["fin"]
        for c in r.get("capitulos", []):
            try:
                capitulos.append({**c, "inicio": a_segundos(c["inicio"]), "fin": a_segundos(c["fin"])})
            except (KeyError, ValueError):
                pass
        for m in r.get("momentos", []):
            try:
                ini, fin = a_segundos(m["inicio"]), a_segundos(m["fin"])
            except (KeyError, ValueError):
                continue
            ini, fin = max(ini, t_ini - 30), min(fin, t_fin + 30)
            if fin - ini < 3:
                continue
            momentos.append({**m, "inicio": ini, "fin": fin})
    momentos.sort(key=lambda m: m["inicio"])
    for n, m in enumerate(momentos, 1):
        m["id"] = f"M{n:03d}"
    guardar_json(trabajo / "analisis.json", {"firma": firma_pasada1(cfg), "instrucciones": instrucciones,
                                             "resumenes": resumenes, "capitulos": capitulos,
                                             "momentos": momentos})
    print(f"  · {len(capitulos)} capítulos y {len(momentos)} momentos candidatos")


def _duracion(ids: list[str], por_id: dict) -> float:
    return sum(por_id[i]["fin"] - por_id[i]["inicio"] for i in ids if i in por_id)


def _ajuste_automatico(ids: list[str], momentos: list[dict], smax: float) -> list[str]:
    """Último recurso si la IA se pasa de duración: quita lo menos importante. Nunca añade relleno."""
    por_id = {m["id"]: m for m in momentos}
    ids = list(ids)
    protegidos = {"objetivo", "logro", "cierre"}
    charla = {"contexto", "humor", "reaccion"}  # lo primero que sale
    while _duracion(ids, por_id) > smax and len(ids) > 1:
        quitable = [i for i in ids if por_id[i].get("tipo") not in protegidos] or ids
        ids.remove(min(quitable, key=lambda i: (por_id[i].get("tipo") not in charla,
                                                int(por_id[i].get("importancia", 3) or 3), -por_id[i]["inicio"])))
    return sorted(ids, key=lambda i: por_id[i]["inicio"])


def pasada2(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    a = cargar_json(trabajo / "analisis.json")
    momentos = a["momentos"]
    por_id = {x["id"]: x for x in momentos}
    extra = 3.0  # margen medio que añade el ajuste de cortes por momento (frases enteras)

    total = info_entrada(cfg)["duracion"]
    smin, smax, pedida = limites_duracion(cfg, total)
    if pedida:
        regla = (f"las instrucciones piden unos {smin / 0.9 / 60:.0f} minutos: la suma de duraciones de los elegidos "
                 f"debe quedar entre {int(smin * 0.88)} y {int(smax * 0.88)} segundos. Si de verdad no hay material "
                 "que encaje con lo que piden, puede quedar algo más corto, pero nunca metas relleno.")
    else:
        regla = (f"la suma de duraciones de los elegidos debe ser COMO MÁXIMO {int(smax * 0.88)} segundos. Si hay "
                 f"material bueno de sobra, acércate a {int(smin * 0.88)} s. Si no lo hay, el vídeo puede quedar más "
                 "corto: NUNCA rellenes con momentos flojos (caminar, navegar, esperar, charla sin interés).")
    print(f"  · duración objetivo: hasta {smax / 60:.1f} min" + (" (pedida en las instrucciones)" if pedida else ""))
    lineas_m = [f"{x['id']} | {hms(x['inicio'])}-{hms(x['fin'])} | {int(x['fin'] - x['inicio'])} s | "
                f"{x.get('tipo', '')} | {x.get('importancia', '')} | {x.get('descripcion', '')} | "
                f"{x.get('encaja', '')} | {x.get('depende_de', '')}" for x in momentos]
    lineas_c = [f"[{hms(c['inicio'])}-{hms(c['fin'])}] {c.get('titulo', '')}: objetivo={c.get('objetivo', '')}; "
                f"resultado={c.get('resultado', '')}" for c in a["capitulos"]]
    prompt = PASADA2.format(contexto=_contexto(cfg), instrucciones=_instrucciones(cfg), total=hms(total),
                            regla_duracion=regla, resumenes="\n".join(a["resumenes"]),
                            capitulos="\n".join(lineas_c), momentos="\n".join(lineas_m))

    r, ids = {}, []
    for intento in range(3):
        print(f"  · eligiendo momentos (intento {intento + 1})")
        r = pedir_json(cfg, SISTEMA, prompt)
        ids = sorted({s["id"] for s in r.get("seleccion", []) if s.get("id") in por_id},
                     key=lambda i: por_id[i]["inicio"])
        dur = _duracion(ids, por_id) + extra * len(ids)
        print(f"    {len(ids)} momentos, ~{dur / 60:.1f} min")
        if dur <= smax:
            break
        prompt += (f"\n\nTu selección anterior fue: {', '.join(ids)}. Con márgenes dura {dur / 60:.1f} min y el "
                   f"máximo es {smax / 60:.1f} min. Quita lo que menos aporte a las instrucciones manteniendo la "
                   "historia y devuelve el JSON completo otra vez.")
    else:
        print("    la IA no ajustó la duración; quito automáticamente lo menos importante")
        ids = _ajuste_automatico(ids, momentos, smax - extra * len(ids))

    motivos = {s["id"]: s.get("motivo", "") for s in r.get("seleccion", [])}
    guardar_json(trabajo / "seleccion.json", {
        "firma": firma_pasada2(cfg), "titulo": r.get("titulo", ""), "arco": r.get("arco", ""),
        "clips": [{**por_id[i], "motivo": motivos.get(i, "")} for i in ids],
    })
