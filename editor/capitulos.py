"""Capítulos automáticos (los de YouTube): titula los tramos del vídeo cada vez que cambia el contexto.

No corta nada: solo marca dónde empieza cada capítulo y le pone título. Se hacen sobre:
- "montaje": el proyecto de edición (lo que se renderiza y se sube), en tiempo del montaje;
- "sesion": el vídeo completo de la sesión, sin cortes.

trabajo/capitulos.json guarda el INICIO de cada capítulo en tiempo ORIGINAL de la sesión (global). Así, si después
se retoca el montaje (recortar, quitar o añadir regiones), cada capítulo sigue empezando en el mismo contenido y sus
tiempos en el montaje se recalculan solos. El final de un capítulo es el inicio del siguiente (como en YouTube).
trabajo/capitulos.txt es el texto para pegar en la descripción de YouTube.

Uso:
    python -m editor.capitulos proyecto.toml [--base montaje|sesion]
"""
from __future__ import annotations

import argparse
import math
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from .util import a_segundos, cargar_json, fuentes, guardar_json, hms

DURACION_MINIMA_YT = 10.0  # YouTube no admite capítulos de menos de 10 s

SISTEMA = ("Eres un editor de YouTube gaming en español. Escribes los capítulos (marcas de tiempo con título) de la "
           "descripción de los vídeos: dividen el vídeo en sus partes importantes para que el espectador entienda de un "
           "vistazo qué pasa y salte a lo que le interesa. Respondes solo con JSON.")

EJEMPLO = """00:00 - Inicio y Spoiler del contenido del vídeo
00:29 - Comienzo y objetivo del día
01:01 - Construimos nuestro barco base
01:11 - Llegamos al Deep Sea a conseguir armas
02:08 - Conseguimos recursos y primer PvP
03:27 - Fallos del juego...
03:56 - Mi opinión de la última actualización
04:35 - Volvemos al Deep Sea a conseguir más armas
06:27 - Más fallos del juego...
07:12 - Batalla en El Cargo!!
10:38 - Me vienen a robar el petróleo!!
14:38 - Raideo a un barco super profit (no)
15:11 - Batallas finales en tierra
19:35 - "Decoramos" la base barco"""

PROMPT = """{contexto}{proyecto}Tienes la cronología de un vídeo de {duracion} ({que}). Cada línea es un tramo con su tiempo
EN EL VÍDEO; «original» es el tiempo en la grabación completa (si salta hacia atrás al principio, es un avance o
spoiler de lo que viene).
- ACCION=Ns: segundos con acción en el audio del juego (disparos, golpes, explosiones). Es fiable.
- OYE: sonidos del juego reconocidos por un clasificador (disparos, sirena, coche, alarma...) y sus segundos. Fiable.
- VE: lo que detecta un modelo de visión en la imagen (poco fiable: puede inventar, úsalo solo como apoyo).
- DICE: lo que comenta el jugador (transcripción automática, puede tener errores). Suele explicar qué intenta hacer.
- PANTALLA: texto que aparece en pantalla.
- «--- episodio (notas del editor) ---»: lo que una IA entendió al ver la partida entera (qué pasa y por qué). Es
  la mejor guía para saber dónde cambia el contexto.

CRONOLOGÍA:
{lineas}

TAREA: divide el vídeo en CAPÍTULOS como los de YouTube.
- Un capítulo nuevo cada vez que CAMBIA EL CONTEXTO: otro objetivo, otro lugar, otra actividad (llegar a un sitio,
  empezar un combate, volver a base, comerciar, construir), un giro (nos atacan, morimos, nos roban) o un parón
  del jugador para opinar o quejarse de un fallo del juego. NO pongas capítulos cada X minutos.
- A alto nivel: {cantidad}. Une lo que forma parte de lo mismo (un combate con sus saqueos, un viaje con su
  llegada). Nada de capítulos sin sentido cada pocos segundos: ninguno de menos de 10 s y casi todos de 30 s o más.
- El primero empieza en 00:00:00 (si el vídeo arranca con un avance, ese es el primer capítulo).
- El inicio de cada capítulo es el momento exacto en que empieza lo nuevo (mira los tiempos de la cronología).
- Títulos cortos (2-8 palabras), en español, con el estilo de un youtuber de gaming: primera persona del plural
  («Llegamos a…», «Conseguimos…»), y si encaja, algo de humor o emoción («!!», «...», «(no)»). Que digan QUÉ pasa,
  no vaguedades («Seguimos jugando»). No te inventes lo que no esté en la cronología.
{estilo}
EJEMPLO DE ESTILO (de otro vídeo, de Rust, 22 min: copia el tono y el nivel de detalle, no el contenido):
{ejemplo}

Responde SOLO con este JSON (tiempos HH:MM:SS en tiempo del vídeo, en orden):
{{"capitulos": [{{"inicio": "00:00:00", "titulo": "", "resumen": "una frase con lo que pasa en el capítulo"}}]}}"""


# ---------------------------------------------------------------- tiempo del montaje <-> tiempo original
def montaje_de_global(regiones: list[dict], g: float) -> float:
    """Tiempo original -> tiempo en el montaje. Si ese instante no entra en el montaje, el de la siguiente región."""
    acc, siguiente = 0.0, None
    for r in regiones:
        d = r["fin"] - r["inicio"]
        if r["inicio"] - 1e-3 <= g < r["fin"]:
            return acc + max(0.0, g - r["inicio"])
        if r["inicio"] >= g and (siguiente is None or r["inicio"] < siguiente[0]):
            siguiente = (r["inicio"], acc)
        acc += d
    return siguiente[1] if siguiente else acc


def global_de_montaje(regiones: list[dict], m: float) -> float:
    acc = 0.0
    for r in regiones:
        d = r["fin"] - r["inicio"]
        if m < acc + d:
            return r["inicio"] + max(0.0, m - acc)
        acc += d
    return regiones[-1]["fin"] if regiones else 0.0


# ---------------------------------------------------------------- cargar, guardar y texto de YouTube
def cargar(trabajo: Path) -> dict | None:
    ruta = trabajo / "capitulos.json"
    return cargar_json(ruta) if ruta.exists() else None


def _regiones(trabajo: Path) -> list[dict]:
    ruta = trabajo / "proyecto.json"
    return cargar_json(ruta).get("regiones", []) if ruta.exists() else []


def en_base(cfg: dict, datos: dict) -> tuple[list[dict], float]:
    """Los capítulos en el tiempo del vídeo al que se refieren: [{..., b0, b1}] en orden, y la duración total.
    El primero empieza siempre en 0 (YouTube lo exige)."""
    trabajo: Path = cfg["trabajo"]["ruta"]
    if datos.get("base") == "montaje":
        regiones = _regiones(trabajo)
        total = sum(r["fin"] - r["inicio"] for r in regiones)
        conv = lambda g: montaje_de_global(regiones, g)  # noqa: E731
    else:
        total = sum(f["dur"] for f in fuentes(cfg))
        conv = lambda g: g  # noqa: E731
    lista = sorted(({**c, "b0": conv(float(c["inicio"]))} for c in datos.get("capitulos", [])), key=lambda c: c["b0"])
    if lista:
        lista[0]["b0"] = 0.0
    for i, c in enumerate(lista):
        c["b1"] = lista[i + 1]["b0"] if i + 1 < len(lista) else total
    return lista, total


def marca(seg: float, total: float) -> str:
    """Formato de YouTube: MM:SS en vídeos de menos de una hora, H:MM:SS en los demás."""
    s = max(0, int(seg))
    if total >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60:02d}:{s % 60:02d}"


def texto_youtube(cfg: dict, datos: dict) -> str:
    lista, total = en_base(cfg, datos)
    return "\n".join(f"{marca(c['b0'], total)} - {c.get('titulo', '').strip() or 'Sin título'}" for c in lista)


def escribir_texto(cfg: dict) -> None:
    """Regenera capitulos.txt (p. ej. tras retocar el montaje: los tiempos del montaje cambian)."""
    datos = cargar(cfg["trabajo"]["ruta"])
    if datos:
        (cfg["trabajo"]["ruta"] / "capitulos.txt").write_text(texto_youtube(cfg, datos) + "\n", encoding="utf-8")


def guardar(cfg: dict, datos: dict, origen: str) -> dict:
    """origen: "ia" (generados) o "usuario" (editados en la interfaz)."""
    trabajo: Path = cfg["trabajo"]["ruta"]
    ruta = trabajo / "capitulos.json"
    if origen == "ia":
        anterior = cargar(trabajo)
        if anterior and anterior.get("editado"):  # no perder lo retocado a mano al regenerar
            shutil.copy2(ruta, trabajo / "capitulos_anterior.json")
    base = datos.get("base") if datos.get("base") in ("montaje", "sesion") else "sesion"
    caps = []
    for n, c in enumerate(datos.get("capitulos", []), 1):
        try:
            ini = float(c["inicio"])
        except (KeyError, TypeError, ValueError):
            continue
        caps.append({"id": str(c.get("id") or f"C{n:03d}"), "inicio": round(max(0.0, ini), 3),
                     "titulo": str(c.get("titulo", "")).strip(), "resumen": str(c.get("resumen", "")).strip()})
    datos = {
        "version": 1, "base": base,
        "editado": origen == "usuario" or bool(datos.get("editado")),
        "generado": datos.get("generado", ""),
        "guardado": time.strftime("%Y-%m-%d %H:%M:%S"),
        "capitulos": sorted(caps, key=lambda c: c["inicio"]),
    }
    guardar_json(ruta, datos)
    (trabajo / "capitulos.txt").write_text(texto_youtube(cfg, datos) + "\n", encoding="utf-8")
    return datos


# ---------------------------------------------------------------- generar con la IA
def _cantidad(cfg: dict, total: float) -> str:
    pedida = int(cfg.get("capitulos", {}).get("cantidad", 0) or 0)
    if pedida > 0:
        return f"unos {pedida} capítulos en total"
    minutos = max(total / 60, 1)
    a = max(3, round(2.2 * math.sqrt(minutos)))
    b = max(a + 2, min(45, round(3.2 * math.sqrt(minutos))))
    return f"entre {min(a, b)} y {b} capítulos en total para este vídeo"


def _episodios(trabajo: Path) -> list[dict]:
    """Episodios de la crónica (lo que la IA entendió de la partida), si se ha hecho."""
    return cargar_json(trabajo / "cronica.json")["episodios"] if (trabajo / "cronica.json").exists() else []


def _nota_episodio(eps: list[dict], t: float, ultimo: list) -> str:
    """Encabezado con el episodio de la crónica la primera vez que se entra en él."""
    e = next((x for x in eps if x["inicio"] <= t < x["fin"]), None)
    if not e or (ultimo and ultimo[0] == e["id"]):
        return ""
    ultimo[:] = [e["id"]]
    return f"episodio (notas del editor): {e['titulo']}: {e['que_pasa']}"


def _tramos_sesion(trabajo: Path) -> list[dict]:
    res, eps, ultimo = [], _episodios(trabajo), []
    for b in cargar_json(trabajo / "diario.json"):
        res.append({"m0": b["ini"], "m1": b["fin"], "orig": b["ini"], "cab": _nota_episodio(eps, b["ini"], ultimo),
                    "sit": b.get("situacion", ""),
                    "accion": b.get("accion", 0), "oye": dict(b.get("sonidos", {})), "ve": list(b.get("visto", [])),
                    "pantalla": list(b.get("texto_pantalla", [])), "dice": b.get("dicho", "")})
    return res


def _tramos_montaje(cfg: dict, regiones: list[dict]) -> list[dict]:
    """El montaje en tramos (cada región partida por los bloques del diario), en tiempo del montaje."""
    trabajo: Path = cfg["trabajo"]["ruta"]
    diario = cargar_json(trabajo / "diario.json") if (trabajo / "diario.json").exists() else []
    palabras = []
    if (trabajo / "transcripcion.json").exists():
        palabras = sorted((w["ini"], w["p"]) for s in cargar_json(trabajo / "transcripcion.json") for w in s["palabras"])
    audio = cargar_json(trabajo / "audio.json") if (trabajo / "audio.json").exists() else {}
    exceso = audio.get("juego_exceso_db", [])
    umbral = float(cfg["ajuste"].get("umbral_accion_db", 20))
    sonidos = cargar_json(trabajo / "sonidos.json")["categorias"] if (trabajo / "sonidos.json").exists() else {}
    umbral_son = float(cfg.get("sonidos", {}).get("umbral", 0.3)) * 100
    res, acc, grupo, fin_prev = [], 0.0, object(), None
    eps, ultimo = _episodios(trabajo), []
    for r in regiones:
        a0, a1 = float(r["inicio"]), float(r["fin"])
        cab = []
        if fin_prev is not None and abs(a0 - fin_prev) > 60:
            salto = a0 - fin_prev
            cab.append(f"(salto en la grabación: {'+' if salto > 0 else '-'}{hms(abs(salto))})")
        if r.get("grupo") != grupo and r.get("descripcion"):
            cab.append(f"escena según el montador: {r['descripcion']}")
        grupo, fin_prev = r.get("grupo"), a1
        cortes = sorted({a0, a1, *(b["ini"] for b in diario if a0 < b["ini"] < a1)})
        for a, b in zip(cortes, cortes[1:]):
            if b - a < 0.5:
                continue
            d = next((x for x in diario if x["ini"] <= a < x["fin"]), {})
            if nota := _nota_episodio(eps, a, ultimo):
                cab.append(nota)
            res.append({
                "m0": acc + a - a0, "m1": acc + b - a0, "orig": a, "cab": " · ".join(cab),
                "sit": d.get("situacion", ""), "accion": sum(e >= umbral for e in exceso[int(a):int(b)]),
                "oye": {c: n for c, v in sonidos.items() if (n := sum(x >= umbral_son for x in v[int(a):int(b)]))},
                "ve": list(d.get("visto", [])), "pantalla": list(d.get("texto_pantalla", [])),
                "dice": " ".join(p for t, p in palabras if a <= t < b),
            })
            cab = []
        acc += a1 - a0
    return res


def _fusionar(tramos: list[dict], k: int) -> list[dict]:
    if k <= 1:
        return tramos
    res = []
    for i in range(0, len(tramos), k):
        g = tramos[i:i + k]
        ve = []
        for t in g:
            ve += [v for v in t["ve"] if v not in ve]
        oye = Counter()
        for t in g:
            oye.update(t.get("oye", {}))
        res.append({"m0": g[0]["m0"], "m1": g[-1]["m1"], "orig": g[0]["orig"], "oye": dict(oye),
                    "cab": " · ".join(t["cab"] for t in g if t.get("cab")),
                    "sit": Counter(t["sit"] for t in g).most_common(1)[0][0], "accion": sum(t["accion"] for t in g),
                    "ve": ve, "pantalla": sorted({p for t in g for p in t["pantalla"]}),
                    "dice": " ".join(t["dice"] for t in g if t["dice"])})
    return res


def _corta(texto: str, n: int) -> str:
    return texto if len(texto) <= n else texto[:n].rsplit(" ", 1)[0] + "…"


def _lineas(tramos: list[dict], k: int) -> str:
    ve_max, dice_max = 220 * min(k, 2), 380 * min(k, 3)
    out = []
    for t in tramos:
        if t.get("cab"):
            out.append(f"--- {t['cab']} ---")
        partes = [f"[{hms(t['m0'])}-{hms(t['m1'])}] (original {hms(t['orig'])}) {t['sit']} ACCION={t['accion']}s"]
        if t.get("oye"):
            partes.append("OYE: " + ", ".join(f"{c} {n}s" for c, n in sorted(t["oye"].items(), key=lambda x: -x[1])))
        if t["ve"]:
            partes.append("VE: " + _corta(" / ".join(t["ve"]), ve_max))
        if t["pantalla"]:
            partes.append("PANTALLA: " + _corta(" / ".join(t["pantalla"]), 120))
        if t["dice"]:
            partes.append(f'DICE: "{_corta(t["dice"], dice_max)}"')
        out.append(" | ".join(partes))
    return "\n".join(out)


def _limite_caracteres(cfg: dict) -> int:
    m = cfg["montaje"]
    if m.get("proveedor") == "ollama":
        return max(8000, int(int(m.get("contexto_ollama", 32768)) * 2.2) - 6000)  # ~3 caracteres por token, con margen
    return int(cfg.get("capitulos", {}).get("max_caracteres", 300000))


def _ajustar_inicios(tiempos: list[float], total: float) -> list[int]:
    """Índices de los capítulos que se quedan: el primero en 0, ninguno de menos de 10 s."""
    quedan = []
    for i, t in enumerate(tiempos):
        if not quedan:
            quedan.append(i)
            continue
        if t - tiempos[quedan[-1]] < DURACION_MINIMA_YT or total - t < DURACION_MINIMA_YT:
            continue
        quedan.append(i)
    return quedan


def generar(cfg: dict, base: str) -> dict:
    from .llm import pedir_json
    from .ajustar import Frases

    trabajo: Path = cfg["trabajo"]["ruta"]
    regiones = _regiones(trabajo) if base == "montaje" else []
    if base == "montaje" and not regiones:
        raise SystemExit("No hay proyecto de edición (o no tiene regiones): genera los capítulos del vídeo completo "
                         "(base «sesion») o crea antes el montaje.")
    if base == "montaje":
        tramos = _tramos_montaje(cfg, regiones)
        total = sum(r["fin"] - r["inicio"] for r in regiones)
        que = "el montaje editado de una sesión de juego, que es lo que se publica"
    else:
        tramos = _tramos_sesion(trabajo)
        total = sum(f["dur"] for f in fuentes(cfg))
        que = "la grabación completa de una sesión de juego, sin cortes"
    if not tramos:
        raise SystemExit("No hay análisis de la partida (diario) con el que hacer los capítulos.")

    c = cfg["montaje"].get("contexto_juego", "").strip()
    contexto = f"CONTEXTO DEL JUEGO Y DE LA SESIÓN: {c}\n\n" if c else ""
    proyecto = ""
    if base == "montaje" and (trabajo / "proyecto.json").exists():
        p = cargar_json(trabajo / "proyecto.json")
        if p.get("titulo") or p.get("arco"):
            proyecto = f"EL MONTAJE: «{p.get('titulo', '')}». {p.get('arco', '')}\n\n"
    estilo = str(cfg.get("capitulos", {}).get("instrucciones", "")).strip()
    estilo = f"- INSTRUCCIONES DEL CREADOR PARA LOS CAPÍTULOS (mandan sobre lo anterior): {estilo}\n" if estilo else ""

    limite, k = _limite_caracteres(cfg), 1
    lineas = _lineas(tramos, 1)
    while len(lineas) > limite and k < 64:  # demasiado largo para el modelo: tramos más gordos
        k *= 2
        lineas = _lineas(_fusionar(tramos, k), k)
    print(f"  · {len(tramos)} tramos{f' (agrupados de {k} en {k})' if k > 1 else ''} · vídeo de {hms(total)} · "
          f"{_cantidad(cfg, total)}")
    prompt = PROMPT.format(contexto=contexto, proyecto=proyecto, duracion=hms(total), que=que, lineas=lineas,
                           cantidad=_cantidad(cfg, total), estilo=estilo, ejemplo=EJEMPLO)
    r = pedir_json(cfg, SISTEMA, prompt)

    caps = []
    for x in r.get("capitulos", []):
        try:
            t = a_segundos(x["inicio"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= t < total and str(x.get("titulo", "")).strip():
            caps.append((t, str(x["titulo"]).strip(), str(x.get("resumen", "")).strip()))
    caps.sort(key=lambda x: x[0])
    if not caps:
        raise RuntimeError("La IA no devolvió ningún capítulo válido")

    # Inicios: en un montaje, a la región que empieza cerca (los cambios de contexto suelen caer en los cortes);
    # si no, que no empiece a mitad de una frase del jugador.
    frases = None
    if (trabajo / "transcripcion.json").exists():
        frases = Frases(cargar_json(trabajo / "transcripcion.json"), float(cfg["ajuste"].get("pausa_frase_s", 1.0)))
    inicios_reg, acc = [], 0.0
    for reg in regiones:
        inicios_reg.append(acc)
        acc += reg["fin"] - reg["inicio"]
    tiempos = []
    for t, _, _ in caps:
        cerca = min(inicios_reg, key=lambda s: abs(s - t), default=None)
        if cerca is not None and abs(cerca - t) <= 5:
            t = cerca
        elif frases:
            g = global_de_montaje(regiones, t) if regiones else t
            f = frases.en(g)
            if f:
                nuevo = t - (g - f[2])
                if not regiones or abs(montaje_de_global(regiones, f[2]) - nuevo) < 0.01:  # sin salirse de la región
                    t = max(0.0, nuevo)
        tiempos.append(t)
    tiempos[0] = 0.0
    quedan = _ajustar_inicios(tiempos, total)
    lista = []
    for n, i in enumerate(quedan, 1):
        t = tiempos[i]
        g = global_de_montaje(regiones, t) if regiones else t
        lista.append({"id": f"C{n:03d}", "inicio": g, "titulo": caps[i][1], "resumen": caps[i][2]})
    datos = guardar(cfg, {"base": base, "capitulos": lista, "generado": time.strftime("%Y-%m-%d %H:%M:%S")}, "ia")
    print(f"  · {len(lista)} capítulos:")
    for linea in texto_youtube(cfg, datos).splitlines():
        print(f"    {linea}")
    return datos


def main() -> None:
    from .util import cargar_config, comprobar_ffmpeg
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--base", choices=["montaje", "sesion"], help="por defecto, el montaje si existe")
    args = ap.parse_args()
    comprobar_ffmpeg()
    cfg = cargar_config(args.config)
    trabajo: Path = cfg["trabajo"]["ruta"]
    base = args.base or ("montaje" if _regiones(trabajo) else "sesion")
    if not (trabajo / "diario.json").exists():
        print("Todavía no hay análisis de la partida: se analiza primero (sin crear cortes).")
        raiz = Path(__file__).resolve().parent.parent
        r = subprocess.run([sys.executable, str(raiz / "editar.py"), args.config, "--hasta", "diario"], cwd=str(raiz))
        if r.returncode != 0:
            sys.exit(r.returncode)
    print(f"Capítulos del {'montaje' if base == 'montaje' else 'vídeo completo de la sesión'}...")
    t0 = time.time()
    generar(cfg, base)
    print(f"Listo en {time.time() - t0:.0f} s. Texto para YouTube en {trabajo / 'capitulos.txt'}")


if __name__ == "__main__":
    main()
