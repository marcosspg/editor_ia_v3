"""Paso 9: convierte los momentos elegidos en la lista de cortes final.

1. Amplía cada momento para que nunca empiece ni acabe a mitad de una frase del jugador: si una jugada
   ocurre mientras habla, entra la frase entera.
2. Une los momentos que se solapan o quedan muy cerca.
3. Dentro de cada momento, quita los tiempos muertos: tramos en los que ni se habla ni pasa nada en el juego
   (caminar, navegar…). Nunca se corta dentro de una frase.

Genera cortes.json, un resumen legible y un EDL para DaVinci Resolve.
"""
import bisect
from pathlib import Path

from . import proyecto
from .util import cargar_json, hms, info_entrada

FIN_FRASE = (".", "?", "!", "…")
FRASE_MAX_S = 25.0  # una "frase" sin puntuación tan larga se parte por su pausa más larga


class Frases:
    """Frases del jugador (de la transcripción por palabras), con el punto de corte seguro a cada lado."""

    def __init__(self, transcripcion: list[dict], pausa_frase: float):
        palabras = sorted((w["ini"], w["fin"], w["p"]) for s in transcripcion for w in s["palabras"])
        grupos, actual = [], []
        for i, (ini, fin, p) in enumerate(palabras):
            if actual and (ini - actual[-1][1] >= pausa_frase or
                           (fin - actual[0][0] > FRASE_MAX_S and ini - actual[-1][1] >= 0.3)):
                grupos.append(actual)
                actual = []
            actual.append((ini, fin, p))
            if p.rstrip().endswith(FIN_FRASE):
                grupos.append(actual)
                actual = []
        if actual:
            grupos.append(actual)

        # (inicio, fin, corte_antes, corte_despues): los cortes caen en el silencio de alrededor
        self.frases = []
        for n, g in enumerate(grupos):
            ini, fin = g[0][0], g[-1][1]
            prev_fin = grupos[n - 1][-1][1] if n else ini - 1
            sig_ini = grupos[n + 1][0][0] if n + 1 < len(grupos) else fin + 1
            self.frases.append((ini, fin, max(ini - 0.3, (prev_fin + ini) / 2), min(fin + 0.4, (fin + sig_ini) / 2)))
        self.inicios = [f[0] for f in self.frases]
        self.textos = [" ".join(w[2] for w in g).strip() for g in grupos]

    def en(self, t: float):
        """La frase que se está diciendo en el instante t (o None)."""
        i = bisect.bisect_right(self.inicios, t) - 1
        if i >= 0 and self.frases[i][1] >= t:
            return self.frases[i]
        return None

    def entre(self, a: float, b: float) -> list[tuple]:
        i = max(0, bisect.bisect_right(self.inicios, a) - 1)
        res = []
        for f in self.frases[i:]:
            if f[0] > b:
                break
            if f[1] >= a:
                res.append(f)
        return res

    def ampliar(self, ini: float, fin: float) -> tuple[float, float]:
        """Mueve los extremos fuera de cualquier frase que corten."""
        f = self.en(ini)
        if f:
            ini = f[2]
        f = self.en(fin)
        if f:
            fin = f[3]
        return ini, fin


def _unir(intervalos: list[list[float]], hueco: float = 0.0) -> list[list[float]]:
    res = []
    for a, b in sorted(intervalos):
        if res and a - res[-1][1] <= hueco:
            res[-1][1] = max(res[-1][1], b)
        else:
            res.append([a, b])
    return res


def quitar_tiempos_muertos(a: float, b: float, frases: Frases, accion: list[float], aj: dict) -> list[list[float]]:
    """Trozos de [a, b] que se quedan: donde se habla o hay acción, sin tramos muertos largos."""
    umbral = float(aj["umbral_accion_db"])
    muerto = float(aj["tiempo_muerto_s"])
    colchon = float(aj["colchon_s"])
    vivos = [[f[2], f[3]] for f in frases.entre(a, b)]
    for s in range(int(a), int(b) + 1):
        if s < len(accion) and accion[s] >= umbral:
            vivos.append([s - 1.5, s + 2.5])  # el impulso cae dentro del segundo s: algo antes y después
    vivos = [[max(x, a), min(y, b)] for x, y in _unir(vivos) if y > a and x < b]
    if not vivos:
        return []

    trozos = []
    ini = a if vivos[0][0] - a <= muerto else vivos[0][0] - colchon
    for (_, fin_vivo), (sig, _) in zip(vivos, vivos[1:]):
        if sig - fin_vivo > muerto:
            trozos.append([ini, fin_vivo + colchon])
            ini = sig - colchon
    fin = b if b - vivos[-1][1] <= muerto else vivos[-1][1] + colchon
    trozos.append([ini, fin])
    return [[round(x, 2), round(y, 2)] for x, y in trozos if y - x >= 1.0]


def ajustar_cortes(cfg: dict) -> None:
    trabajo: Path = cfg["trabajo"]["ruta"]
    aj = {"umbral_accion_db": 20, "tiempo_muerto_s": 4.0, "colchon_s": 0.75, "pausa_frase_s": 1.0, **cfg["ajuste"]}
    duracion = info_entrada(cfg)["duracion"]
    sel = cargar_json(trabajo / "seleccion.json")
    frases = Frases(cargar_json(trabajo / "transcripcion.json"), float(aj["pausa_frase_s"]))
    audio = cargar_json(trabajo / "audio.json")
    if "juego_exceso_db" not in audio:
        raise SystemExit("audio.json es de una versión anterior. Repite desde el paso de audio: --desde audio")
    accion = audio["juego_exceso_db"]

    # 1. Márgenes y frases completas
    momentos = []
    for c in sel["clips"]:
        ini, fin = frases.ampliar(max(0.0, c["inicio"] - aj["margen_antes_s"]),
                                  min(duracion, c["fin"] + aj["margen_despues_s"]))
        momentos.append({"inicio": max(0.0, ini), "fin": min(duracion, fin), "ids": [c["id"]],
                         "descripcion": c.get("descripcion", ""), "motivo": c.get("motivo", ""),
                         "sin_recorte": bool(c.get("sin_recorte"))})

    # 2. Unir los que se tocan
    momentos.sort(key=lambda c: c["inicio"])
    unidos = []
    for c in momentos:
        if unidos and c["inicio"] - unidos[-1]["fin"] <= aj["unir_si_hueco_s"]:
            u = unidos[-1]
            u["fin"] = max(u["fin"], c["fin"])
            u["ids"] += c["ids"]
            u["descripcion"] += " + " + c["descripcion"]
            u["motivo"] += " + " + c["motivo"]
            u["sin_recorte"] = u["sin_recorte"] or c["sin_recorte"]
        else:
            unidos.append(c)

    # 3. Quitar tiempos muertos dentro de cada momento (salvo los que la IA pide ver enteros)
    regiones = []
    for n, m in enumerate(unidos, 1):
        if m["sin_recorte"]:
            trozos = [[round(m["inicio"], 2), round(m["fin"], 2)]]
        else:
            trozos = quitar_tiempos_muertos(m["inicio"], m["fin"], frases, accion, aj)
        for x, y in trozos:
            regiones.append({"id": f"R{len(regiones) + 1:04d}", "inicio": x, "fin": y, "grupo": n, "ids": m["ids"],
                             "descripcion": m["descripcion"], "motivo": m["motivo"]})

    p = proyecto.guardar(cfg, {"titulo": sel.get("titulo", ""), "arco": sel.get("arco", ""),
                               "instrucciones": cfg["montaje"].get("instrucciones", ""),
                               "regiones": regiones}, origen="ia")
    total = sum(r["fin"] - r["inicio"] for r in p["regiones"])
    original = sum(m["fin"] - m["inicio"] for m in unidos)
    print(f"  · {len(unidos)} momentos en {len(p['regiones'])} regiones, duración {hms(total)} "
          f"(quitados {hms(max(0.0, original - total))} de tiempos muertos)")
    print("  · proyecto listo: revísalo y retócalo en la interfaz (python interfaz.py) y renderiza desde allí")
