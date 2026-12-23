"""Pasos «guion» y «seleccion»: la IA edita como lo haría una persona, a partir de la crónica (lo que ha entendido).

1. guion: con la crónica entera (episodios, hilos) y las INSTRUCCIONES del creador, decide qué historia cuenta el
   vídeo y la divide en SECUENCIAS (planteamiento, desarrollo, clímax, desenlace...), cada una con los episodios que
   la cuentan, lo que el espectador tiene que entender y cuánto debe durar. Es decidir la historia antes de cortar.
2. seleccion:
   a. Montaje fino: para cada secuencia, la IA ve el detalle de ese tramo (frases exactas del jugador con su tiempo,
      lo que se ve cada ~10 s, sonidos) y elige los cortes exactos que la cuentan: el contexto que hace falta, la
      acción y cómo acaba. Sabe qué se ha elegido antes, para que haya continuidad.
   b. Revisión: la IA repasa el corte entero en orden como un espectador (qué se ve, qué se dice, qué se salta en
      cada salto) y corrige lo que no se entienda, lo que sobre o lo que no siga las instrucciones. También ajusta
      la duración.
Salida: guion.json, seleccion.json (clips para el paso cortes).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .ajustar import Frases
from .cronica import linea_episodio
from .llm import pedir_json
from .util import a_segundos, cargar_json, guardar_json, hms, info_entrada

SISTEMA = ("Eres un editor de vídeo experto en YouTube gaming en español. Ya has visionado la partida y tienes tus "
           "notas. Editas como una persona: decides qué historia contar según lo que pide el creador y cada corte "
           "tiene sentido: el espectador entiende siempre qué se intenta, por qué importa y cómo avanza. Sin relleno. "
           "Sigues al pie de la letra las instrucciones del creador. Respondes solo con JSON.")

INSTRUCCIONES_POR_DEFECTO = ("Un resumen de la partida con progresión (planteamiento, desarrollo, momentos fuertes y "
                             "cierre) centrado en lo que pasa en el juego, sin relleno.")

GUION = """{contexto}INSTRUCCIONES DEL CREADOR PARA EL VÍDEO FINAL (lo más importante, síguelas al pie de la letra):
{instrucciones}

Tus notas de la sesión completa ({total}):
HILOS (historias):
{hilos}

EPISODIOS (id [inicio-fin] (duración) tipo interés hilo | título: qué pasa. Resultado. Claves):
{episodios}

TAREA: decide, como lo haría un editor, qué vídeo sale de esta sesión según las instrucciones.
1. "idea": la historia que cuenta el vídeo en 2-3 frases (de qué va, cómo empieza, cómo avanza, cómo acaba).
2. "secuencias": las partes del vídeo final EN ORDEN. Cada una cuenta un paso de la historia:
   - "funcion": planteamiento, contexto, desarrollo, giro, climax, desenlace o cierre.
   - "episodios": ids de los episodios de donde sale su material (normalmente 1-3, seguidos).
   - "que_contar": lo que el espectador tiene que ver y entender en esta secuencia (y por qué importa).
   - "imprescindible": lo que no puede faltar para que se entienda (la frase que lo explica, el momento clave, cómo
     acaba). Sin esto, la secuencia no tiene sentido.
   - "duracion_s": cuánto debe durar en el vídeo final.
Reglas:
- Lo que piden las instrucciones manda. Si piden un tipo de jugadas, el vídeo es eso, pero cada jugada tiene que
  entenderse: si hace falta saber de dónde viene (por qué se pelea, qué se defiende), incluye el contexto mínimo.
- Tiene que verse el PROGRESO: el espectador sabe en todo momento qué se intenta y ve cómo avanza o cómo acaba.
- Salvo que las instrucciones digan otra cosa: orden cronológico, lo que pasa en el juego manda sobre lo que se
  comenta, y nada de relleno (viajar, esperar, menús) salvo unos segundos si hacen falta para entender un salto.
- Mejor pocas secuencias bien contadas que muchas jugadas sueltas. No repitas jugadas iguales si no aportan algo.
- DURACIÓN: {regla_duracion}
3. "descartado": en 1-2 frases, qué dejas fuera y por qué.

Responde SOLO con este JSON:
{{"titulo": "título sugerido para el vídeo", "idea": "",
 "secuencias": [{{"funcion": "", "episodios": ["E001"], "que_contar": "", "imprescindible": "", "duracion_s": 60}}],
 "descartado": ""}}"""

FINO = """{contexto}INSTRUCCIONES DEL CREADOR: {instrucciones}

LA HISTORIA DEL VÍDEO: {idea}
GUION (secuencias del vídeo final, en orden):
{guion}

YA MONTADO (cortes elegidos en las secuencias anteriores):
{previos}

AHORA: secuencia {n} de {total_sec} ({funcion}). Debe durar unos {duracion} s.
Qué contar: {que_contar}
Imprescindible: {imprescindible}

Notas de los episodios de esta secuencia:
{episodios}

DETALLE del tramo {ini} - {fin} (cada línea empieza por su tiempo):
- DICE: frase exacta del jugador (empieza en ese instante).
- VE: lo que describe un modelo de visión en ese intervalo (poco fiable, solo de apoyo). OYE: sonidos del juego
  reconocidos (fiable). ACCION: segundos con disparos/golpes en el audio del juego (fiable).
{detalle}

TAREA: elige los cortes exactos (clips) de esta secuencia, como un editor:
- Que se entienda sola y en continuidad con lo ya montado: si hace falta, empieza con la frase o el instante que
  explica qué pasa; luego la acción; y que se vea cómo acaba.
- Cada clip empieza justo antes de lo que importa y acaba cuando se resuelve. Entre 4 y 120 s cada uno.
- Mejor pocos clips largos con sentido que muchos trozos. Salta lo que no aporta (viajes, esperas, repeticiones).
- La suma debe acercarse a {duracion} s (±25 %). Si de verdad no hay material, menos; nunca relleno.
- El programa amplía cada clip para no cortar frases del jugador y quita los silencios largos sin acción de dentro.
  "sin_recorte": true si el clip hay que verlo seguido aunque tenga silencios (una transacción, un trayecto que
  forma parte de la historia, una tensión que necesita su tiempo).
- Tiempos HH:MM:SS dentro del tramo.

Responde SOLO con este JSON:
{{"clips": [{{"inicio": "HH:MM:SS", "fin": "HH:MM:SS", "que_se_ve": "", "por_que": "", "sin_recorte": false}}]}}"""

REVISION = """{contexto}INSTRUCCIONES DEL CREADOR PARA EL VÍDEO FINAL: {instrucciones}

LA HISTORIA QUE QUERÍAS CONTAR: {idea}

Este es el CORTE ACTUAL ({dur_corte}), clip a clip en el orden en que se ve. Entre clips se indica qué se salta.
{corte}

Episodios de la sesión (para saber qué hay disponible y añadir contexto si hace falta):
{episodios}

TAREA: revísalo como lo vería un espectador que no conoce la partida.
- ¿Se entiende siempre qué pasa y por qué? ¿Algún salto deja al espectador perdido (falta el contexto o el final)?
- ¿Se ve el progreso? ¿Cumple lo que piden las instrucciones? ¿Sobra algo (repetido, flojo, relleno)?
- DURACIÓN: {regla_duracion}
Propón solo los cambios necesarios (si está bien, ninguno):
- {{"accion": "quitar", "clip": n}}
- {{"accion": "ajustar", "clip": n, "inicio": "HH:MM:SS", "fin": "HH:MM:SS"}} (alargar o recortar)
- {{"accion": "añadir", "inicio": "HH:MM:SS", "fin": "HH:MM:SS", "que_se_ve": "", "por_que": ""}} (se coloca en su
  orden cronológico)
Cada cambio con su "motivo".

Responde SOLO con este JSON:
{{"valoracion": "2-3 frases sobre el corte", "cambios": [{{"accion": "", "clip": 1, "motivo": ""}}]}}"""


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


def _regla_duracion(smin: float, smax: float, pedida: bool) -> str:
    if pedida:
        return (f"las instrucciones piden unos {smin / 0.9 / 60:.0f} minutos: el vídeo debe durar entre {int(smin)} y "
                f"{int(smax)} s. Si de verdad no hay material que encaje, puede quedar algo más corto, nunca con relleno.")
    return (f"como MÁXIMO {int(smax)} s. Si hay material bueno de sobra, acércate a {int(smin)} s; si no, puede quedar "
            "más corto: NUNCA rellenes con momentos flojos.")


def _firma(*partes) -> str:
    return hashlib.sha1(json.dumps(partes, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def firma_guion(cfg: dict) -> str:
    """Si cambian las instrucciones, el contexto o la duración, hay que repetir el guion (la crónica no)."""
    m = cfg["montaje"]
    return _firma(m.get("instrucciones", "").strip(), m.get("contexto_juego", "").strip(),
                  m.get("duracion_min"), m.get("duracion_max"), m.get("proporcion_max"))


# ------------------------------------------------------------------ guion
def guion(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    cr = cargar_json(trabajo / "cronica.json")
    episodios = cr["episodios"]
    total = info_entrada(cfg)["duracion"]
    smin, smax, pedida = limites_duracion(cfg, total)
    print(f"  · instrucciones: {_instrucciones(cfg)}")
    print(f"  · duración: hasta {smax / 60:.1f} min" + (" (pedida en las instrucciones)" if pedida else ""))
    prompt = GUION.format(contexto=_contexto(cfg), instrucciones=_instrucciones(cfg), total=hms(total),
                          hilos="\n".join(f"- {h['nombre']}: {h['resumen']}" for h in cr.get("hilos", [])) or "-",
                          episodios="\n".join(linea_episodio(e) for e in episodios),
                          regla_duracion=_regla_duracion(smin, smax, pedida))
    r = pedir_json(cfg, SISTEMA, prompt)
    ids = {e["id"] for e in episodios}
    secuencias = []
    for s in r.get("secuencias", []):
        eps = [i for i in s.get("episodios", []) if i in ids]
        if not eps:
            continue
        try:
            dur = max(5.0, float(s.get("duracion_s", 60)))
        except (TypeError, ValueError):
            dur = 60.0
        secuencias.append({"funcion": str(s.get("funcion", "")), "episodios": eps,
                           "que_contar": str(s.get("que_contar", "")), "imprescindible": str(s.get("imprescindible", "")),
                           "duracion_s": dur})
    if not secuencias:
        raise SystemExit("La IA no devolvió ninguna secuencia válida en el guion. Vuelve a intentarlo.")
    guardar_json(trabajo / "guion.json", {"firma": firma_guion(cfg), "instrucciones": _instrucciones(cfg),
                                          "titulo": r.get("titulo", ""), "idea": r.get("idea", ""),
                                          "secuencias": secuencias, "descartado": r.get("descartado", "")})
    print(f"  · idea: {r.get('idea', '')}")
    for n, s in enumerate(secuencias, 1):
        print(f"    {n}. [{s['funcion']}] {', '.join(s['episodios'])} ~{int(s['duracion_s'])} s: {s['que_contar']}")


# ------------------------------------------------------------------ material de detalle
class Material:
    """Lo que se sabe de cada instante: frases exactas, descripciones por secuencia, sonidos y acción."""

    def __init__(self, cfg: dict):
        trabajo: Path = cfg["trabajo"]["ruta"]
        self.frases = Frases(cargar_json(trabajo / "transcripcion.json"), float(cfg["ajuste"].get("pausa_frase_s", 1.0)))
        self.descs = []
        if (trabajo / "descripciones.jsonl").exists():
            vistos = {}
            for linea in (trabajo / "descripciones.jsonl").read_text(encoding="utf-8").splitlines():
                if linea.strip():
                    d = json.loads(linea)
                    if "id" in d and "error" not in d:
                        vistos[d["id"]] = d
            self.descs = sorted(vistos.values(), key=lambda d: d["t"])
        self.sonidos = (cargar_json(trabajo / "sonidos.json")["categorias"]
                        if (trabajo / "sonidos.json").exists() else {})
        self.umbral_son = float(cfg.get("sonidos", {}).get("umbral", 0.3)) * 100
        self.exceso = cargar_json(trabajo / "audio.json").get("juego_exceso_db", [])
        self.umbral_acc = float(cfg["ajuste"].get("umbral_accion_db", 20))

    def _audio(self, a: float, b: float) -> str:
        partes = []
        oye = {c: n for c, v in self.sonidos.items() if (n := sum(x >= self.umbral_son for x in v[int(a):int(b)]))}
        if oye:
            partes.append("OYE: " + ", ".join(f"{c} {n}s" for c, n in sorted(oye.items(), key=lambda x: -x[1])))
        acc = sum(e >= self.umbral_acc for e in self.exceso[int(a):int(b)])
        if acc:
            partes.append(f"ACCION {acc}s")
        return " | ".join(partes)

    def detalle(self, a: float, b: float, max_frase: int = 240) -> str:
        filas = []
        descs = [d for d in self.descs if a <= d["t"] < b]
        if descs:
            for d in descs:
                txt = " | ".join(x for x in (f"VE: {d.get('descripcion', '')}" if d.get("descripcion") else "",
                                             self._audio(d["t"], d.get("t_fin", d["t"] + 10))) if x)
                if txt:
                    filas.append((d["t"], 0, f"{hms(d['t'])}-{hms(d.get('t_fin', d['t']))} {txt}"))
        else:
            t = a
            while t < b:
                txt = self._audio(t, min(t + 10, b))
                if txt:
                    filas.append((t, 0, f"{hms(t)}-{hms(min(t + 10, b))} {txt}"))
                t += 10
        for f, texto in zip(self.frases.frases, self.frases.textos):
            if a <= f[0] < b and texto:
                corto = texto if len(texto) <= max_frase else texto[:max_frase].rsplit(" ", 1)[0] + "…"
                filas.append((f[0], 1, f"{hms(f[0])} DICE: «{corto}»"))
        return "\n".join(x[2] for x in sorted(filas)) or "(sin datos en este tramo)"

    def dicho(self, a: float, b: float, maximo: int = 300) -> str:
        txt = " ".join(t for f, t in zip(self.frases.frases, self.frases.textos) if f[1] > a and f[0] < b)
        return txt if len(txt) <= maximo else txt[:maximo].rsplit(" ", 1)[0] + "…"


# ------------------------------------------------------------------ selección (montaje fino + revisión)
def _clips_validos(lista: list[dict], a: float, b: float, extra: dict | None = None) -> list[dict]:
    res = []
    for c in lista:
        try:
            ini, fin = a_segundos(c["inicio"]), a_segundos(c["fin"])
        except (KeyError, ValueError, TypeError):
            continue
        ini, fin = max(ini, a), min(fin, b)
        if fin - ini >= 2:
            res.append({"inicio": ini, "fin": fin, "que_se_ve": str(c.get("que_se_ve", "")),
                        "por_que": str(c.get("por_que", "")), "sin_recorte": bool(c.get("sin_recorte")), **(extra or {})})
    return res


def _solapes(clips: list[dict]) -> list[dict]:
    """Ordena por tiempo y quita solapes (el vídeo sigue la cronología)."""
    res = []
    for c in sorted(clips, key=lambda c: c["inicio"]):
        if res and c["inicio"] < res[-1]["fin"]:
            if c["fin"] <= res[-1]["fin"]:
                continue
            c = {**c, "inicio": res[-1]["fin"]}
            if c["fin"] - c["inicio"] < 2:
                continue
        res.append(c)
    return res


def _duracion(clips: list[dict]) -> float:
    return sum(c["fin"] - c["inicio"] for c in clips)


def _texto_corte(clips: list[dict], episodios: list[dict], mat: Material) -> str:
    out = []
    for n, c in enumerate(clips, 1):
        if n > 1:
            salto = c["inicio"] - clips[n - 2]["fin"]
            if salto > 5:
                medio = [e["titulo"] for e in episodios if e["fin"] > clips[n - 2]["fin"] and e["inicio"] < c["inicio"]]
                out.append(f"   ... salto de {hms(salto)} (se omite: {'; '.join(medio[:4]) or '-'})")
        out.append(f"{n}. [{hms(c['inicio'])}-{hms(c['fin'])}] ({int(c['fin'] - c['inicio'])} s) "
                   f"secuencia {c.get('secuencia', '?')} ({c.get('funcion', '')}): {c['que_se_ve']}"
                   + (f" | DICE: «{d}»" if (d := mat.dicho(c["inicio"], c["fin"])) else ""))
    return "\n".join(out)


def _aplicar(clips: list[dict], cambios: list, duracion: float) -> tuple[list[dict], list[str]]:
    hechos, quitar, nuevos = [], set(), []
    clips = [dict(c) for c in clips]
    for cb in cambios if isinstance(cambios, list) else []:
        acc = str(cb.get("accion", "")).lower()
        motivo = str(cb.get("motivo", ""))
        try:
            if acc == "quitar":
                n = int(cb["clip"]) - 1
                if 0 <= n < len(clips):
                    quitar.add(n)
                    hechos.append(f"quitar clip {n + 1}: {motivo}")
            elif acc == "ajustar":
                n = int(cb["clip"]) - 1
                ini, fin = max(0.0, a_segundos(cb["inicio"])), min(duracion, a_segundos(cb["fin"]))
                if 0 <= n < len(clips) and fin - ini >= 2:
                    clips[n].update(inicio=ini, fin=fin)
                    hechos.append(f"ajustar clip {n + 1} a {hms(ini)}-{hms(fin)}: {motivo}")
            elif acc in ("añadir", "anadir", "agregar"):
                ini, fin = max(0.0, a_segundos(cb["inicio"])), min(duracion, a_segundos(cb["fin"]))
                if fin - ini >= 2:
                    nuevos.append({"inicio": ini, "fin": fin, "que_se_ve": str(cb.get("que_se_ve", "")),
                                   "por_que": str(cb.get("por_que", motivo)), "sin_recorte": False,
                                   "secuencia": "revisión", "funcion": "añadido en la revisión"})
                    hechos.append(f"añadir {hms(ini)}-{hms(fin)}: {motivo}")
        except (KeyError, ValueError, TypeError):
            continue
    res = [c for i, c in enumerate(clips) if i not in quitar] + nuevos
    return _solapes(res), hechos


def seleccion(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    g = cargar_json(trabajo / "guion.json")
    cr = cargar_json(trabajo / "cronica.json")
    episodios = cr["episodios"]
    por_id = {e["id"]: e for e in episodios}
    total = info_entrada(cfg)["duracion"]
    smin, smax, pedida = limites_duracion(cfg, total)
    regla = _regla_duracion(smin, smax, pedida)
    mat = Material(cfg)
    carpeta = trabajo / "seleccion"
    carpeta.mkdir(exist_ok=True)
    instrucciones = _instrucciones(cfg)
    secs = g["secuencias"]
    texto_guion = "\n".join(f"{n}. [{s['funcion']}] ({', '.join(s['episodios'])}, ~{int(s['duracion_s'])} s) "
                            f"{s['que_contar']}" for n, s in enumerate(secs, 1))

    # a. Montaje fino, secuencia a secuencia (reanudable)
    clips: list[dict] = []
    for n, s in enumerate(secs, 1):
        eps = [por_id[i] for i in s["episodios"]]
        a = max(0.0, min(e["inicio"] for e in eps) - 20)
        b = min(total, max(e["fin"] for e in eps) + 20)
        destino = carpeta / f"secuencia_{n:02d}.json"
        clave = _firma(g.get("firma"), s, [(c["inicio"], c["fin"]) for c in clips])
        r = cargar_json(destino) if destino.exists() else None
        if not r or r.get("clave") != clave:
            print(f"  · secuencia {n}/{len(secs)} [{s['funcion']}] {hms(a)}-{hms(b)}: {s['que_contar'][:90]}")
            previos = "\n".join(f"- [{hms(c['inicio'])}-{hms(c['fin'])}] sec. {c['secuencia']}: {c['que_se_ve']}"
                                for c in clips[-12:]) or "(nada todavía: esta es la primera secuencia)"
            prompt = FINO.format(contexto=_contexto(cfg), instrucciones=instrucciones, idea=g.get("idea", ""),
                                 guion=texto_guion, previos=previos, n=n, total_sec=len(secs), funcion=s["funcion"],
                                 duracion=int(s["duracion_s"]), que_contar=s["que_contar"],
                                 imprescindible=s["imprescindible"] or "-",
                                 episodios="\n".join(linea_episodio(e) for e in eps),
                                 ini=hms(a), fin=hms(b), detalle=mat.detalle(a, b))
            r = pedir_json(cfg, SISTEMA, prompt)
            r["clave"] = clave
            guardar_json(destino, r)
        nuevos = _clips_validos(r.get("clips", []), a, b, {"secuencia": n, "funcion": s["funcion"]})
        print(f"    {len(nuevos)} clips, {int(_duracion(nuevos))} s (pedidos ~{int(s['duracion_s'])} s)")
        clips = _solapes(clips + nuevos)
    if not clips:
        raise SystemExit("La IA no eligió ningún clip válido. Revisa guion.json y vuelve a intentarlo.")

    # b. Revisión como espectador (y ajuste de duración)
    revisiones = []
    for vuelta in range(3):
        dur = _duracion(clips)
        en_rango = (smin * 0.85 <= dur if pedida else True) and dur <= smax
        if vuelta > 0 and en_rango:
            break
        print(f"  · revisión {vuelta + 1}: corte de {hms(dur)} en {len(clips)} clips")
        prompt = REVISION.format(contexto=_contexto(cfg), instrucciones=instrucciones, idea=g.get("idea", ""),
                                 dur_corte=hms(dur), corte=_texto_corte(clips, episodios, mat),
                                 episodios="\n".join(linea_episodio(e, detalle=False) for e in episodios),
                                 regla_duracion=regla + (f" AHORA DURA {int(dur)} s: " +
                                                         ("te pasas, quita o recorta lo que menos aporte." if dur > smax
                                                          else "se queda corto: añade solo si hay material que encaje de verdad, sin relleno."
                                                          if not en_rango else "está bien.")))
        r = pedir_json(cfg, SISTEMA, prompt)
        clips, hechos = _aplicar(clips, r.get("cambios", []), total)
        revisiones.append({"valoracion": r.get("valoracion", ""), "cambios": hechos})
        print(f"    {r.get('valoracion', '')}")
        for h in hechos:
            print(f"    - {h}")
        if not hechos:  # la IA lo da por bueno (si se queda corto es que no hay más material que encaje)
            break
    dur = _duracion(clips)
    if dur > smax * 1.05:
        print(f"  · AVISO: el corte dura {hms(dur)} y el máximo es {hms(smax)}. Recórtalo en la interfaz.")

    guardar_json(trabajo / "seleccion.json", {
        "firma": g.get("firma"), "titulo": g.get("titulo", ""), "arco": g.get("idea", ""),
        "clips": [{"id": f"C{n:03d}", "inicio": round(c["inicio"], 2), "fin": round(c["fin"], 2),
                   "descripcion": c["que_se_ve"], "motivo": f"{c.get('funcion', '')}: {c['por_que']}".strip(": "),
                   "sin_recorte": c["sin_recorte"], "secuencia": c.get("secuencia")}
                  for n, c in enumerate(clips, 1)],
        "revisiones": revisiones,
    })
    print(f"  · {len(clips)} clips, {hms(dur)} (antes de ajustar frases y quitar silencios)")
