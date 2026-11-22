"""Análisis en directo: mientras juegas, guarda lo imprescindible sin IA y casi sin consumo.

Durante la partida (lo lanza la interfaz) un solo ffmpeg lee tres dispositivos de Windows (DirectShow):
  - el vídeo de la cámara virtual de OBS -> 1 fotograma cada N s (JPG pequeño)
  - el micro y el audio del juego         -> PCM mono 16 kHz (crudo: si algo se cuelga, no se pierde nada)
No se graba vídeo: lo graba OBS, en archivos de 30 min en su carpeta.

Todo va dentro de la carpeta del proyecto (proyecto.toml): la captura cruda en captura/ y el análisis al lado.
Así se puede capturar en el PC de grabación y preparar, analizar y renderizar en otro PC abriendo el proyecto.

Al terminar (python -m editor.directo preparar proyecto.toml; desde la interfaz, en este PC o en otro):
  1. Busca en la carpeta de OBS los archivos que cubren la captura (por la fecha y hora del nombre) y espera
     a que OBS los cierre.
  2. Sincroniza: estima el desfase con los relojes y lo afina correlando el audio capturado con el de los
     archivos de OBS (el micro y el juego, cada uno por su lado).
  3. Deja en la carpeta del proyecto micro.wav, juego.wav, fotogramas/ y fotogramas.json en el tiempo de los
     vídeos de OBS, apunta el proyecto a esos vídeos y analiza hasta el diario
     (transcripción, audio, descripción de fotogramas). Sin prompt: los cortes se hacen después, al pedirlos.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

SR = 16000            # muestras por segundo de los PCM capturados
BPS = SR * 2          # bytes por segundo (s16 mono)
EXT_VIDEO = {".mkv", ".mp4", ".mov", ".flv", ".ts", ".m4v"}


# ---------------------------------------------------------------- dispositivos
def dispositivos() -> dict:
    """Dispositivos DirectShow: {"video": [...], "audio": [...]} (nombres tal como los usa ffmpeg)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    res = {"video": [], "audio": []}
    tipo = None
    for linea in r.stderr.splitlines():
        if "Alternative name" in linea:
            continue
        if "DirectShow video devices" in linea:  # formato antiguo de ffmpeg
            tipo = "video"
        elif "DirectShow audio devices" in linea:
            tipo = "audio"
        m = re.search(r'"([^"]+)"(?:\s*\((video|audio)\))?', linea)
        if m and (m.group(2) or tipo) and m.group(1) not in res[m.group(2) or tipo]:
            res[m.group(2) or tipo].append(m.group(1))
    return res


def nivel_db(ruta: Path, segundos: float = 0.5) -> float | None:
    """Volumen (dBFS) del final de un PCM que se está escribiendo."""
    try:
        tam = ruta.stat().st_size
        n = int(segundos * BPS) & ~1
        if tam < n:
            return None
        with open(ruta, "rb") as f:
            f.seek(tam - n)
            x = np.frombuffer(f.read(n), dtype=np.int16).astype(np.float32) / 32768
        return round(float(20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-9)), 1)
    except OSError:
        return None


# ---------------------------------------------------------------- captura
class Captura:
    """Un ffmpeg con las tres entradas. Se detiene con «q» por stdin para que cierre bien."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.carpeta: Path | None = None   # carpeta del proyecto (la captura va en su subcarpeta captura/)
        self.sesion: dict = {}
        self._cerrojo = threading.Lock()

    def activa(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @staticmethod
    def comprobar(video: str, micro: str, juego: str) -> None:
        if not (video and micro and juego):
            raise RuntimeError("Elige los tres dispositivos: vídeo, micro y audio del juego")
        if micro == juego:
            raise RuntimeError("El micro y el audio del juego tienen que ser dispositivos distintos")

    def iniciar(self, carpeta: Path, video: str, micro: str, juego: str, intervalo: float, ancho: int) -> Path:
        """carpeta = la del proyecto nuevo; la captura va en carpeta/captura."""
        if self.activa():
            raise RuntimeError("Ya hay una captura en marcha")
        self.comprobar(video, micro, juego)
        cap = carpeta / "captura"
        cap.mkdir(parents=True)
        cmd = ["ffmpeg", "-hide_banner", "-nostats", "-y",
               "-f", "dshow", "-rtbufsize", "256M", "-i", f"video={video}",
               "-f", "dshow", "-audio_buffer_size", "50", "-i", f"audio={micro}",
               "-f", "dshow", "-audio_buffer_size", "50", "-i", f"audio={juego}",
               "-map", "0:v", "-vf", f"fps=1/{intervalo:g},scale={int(ancho)}:-2", "-q:v", "3",
               str(cap / "f_%06d.jpg"),
               "-map", "1:a", "-ac", "1", "-ar", str(SR), "-flush_packets", "1", "-f", "s16le", str(cap / "micro.pcm"),
               "-map", "2:a", "-ac", "1", "-ar", str(SR), "-flush_packets", "1", "-f", "s16le", str(cap / "juego.pcm")]
        self.sesion = {"estado": "capturando", "creada": time.time(), "inicio": None,
                       "dispositivos": {"video": video, "micro": micro, "juego": juego},
                       "intervalo_s": float(intervalo), "ancho": int(ancho)}
        self.carpeta = carpeta
        self._guardar()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=open(cap / "ffmpeg.log", "w", encoding="utf-8", errors="replace"),
                                     creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        threading.Thread(target=self._marcar_inicio, daemon=True).start()
        return carpeta

    def _marcar_inicio(self) -> None:
        """Hora real de la primera muestra del micro (los dispositivos tardan 1-3 s en arrancar)."""
        pcm = self.carpeta / "captura" / "micro.pcm"
        while self.activa():
            try:
                tam = pcm.stat().st_size
            except OSError:
                tam = 0
            if tam > 0:
                with self._cerrojo:
                    self.sesion["inicio"] = time.time() - tam / BPS
                    self._guardar()
                return
            time.sleep(0.05)

    def finalizar(self) -> Path | None:
        if not self.proc:
            return None
        if self.activa():
            try:
                self.proc.stdin.write(b"q")
                self.proc.stdin.flush()
                self.proc.wait(15)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait()
        cap = self.carpeta / "captura"
        with self._cerrojo:
            self.sesion.update(estado="terminada", fin=time.time(), codigo=self.proc.returncode,
                               desfase_juego=_desfase_entradas(cap / "ffmpeg.log"))
            self._guardar()
        carpeta, self.proc = self.carpeta, None
        return carpeta

    def estado(self) -> dict:
        if not self.carpeta:
            return {"activa": False}
        cap = self.carpeta / "captura"
        mic, jue = cap / "micro.pcm", cap / "juego.pcm"
        seg = mic.stat().st_size / BPS if mic.exists() else 0
        seg_j = jue.stat().st_size / BPS if jue.exists() else 0
        fotos = sorted(cap.glob("f_*.jpg"))
        avisos = []
        activa = self.activa()
        if self.proc and not activa and self.sesion.get("estado") == "capturando":
            avisos.append("ffmpeg se ha parado solo: " + _cola_log(cap / "ffmpeg.log"))
        elif activa and time.time() - self.sesion["creada"] > 8:
            if seg < 1:
                avisos.append("No llega audio del micro")
            if abs(seg - seg_j) > 3:
                avisos.append(f"El micro y el juego van desacompasados ({seg - seg_j:+.1f} s)")
            if not fotos and time.time() - self.sesion["creada"] > 8 + self.sesion["intervalo_s"]:
                avisos.append("No llegan fotogramas: ¿está iniciada la cámara virtual de OBS?")
        return {
            "activa": activa, "carpeta": self.carpeta.name, "estado": self.sesion.get("estado"),
            "segundos": round(seg, 1), "fotogramas": len(fotos), "ultimo": fotos[-1].name if fotos else None,
            "niveles": {"micro": nivel_db(mic) if activa else None, "juego": nivel_db(jue) if activa else None},
            "avisos": avisos, "dispositivos": self.sesion.get("dispositivos"),
        }

    def _guardar(self) -> None:
        _guardar_sesion(self.carpeta / "captura", self.sesion)


def _guardar_sesion(cap: Path, datos: dict) -> None:
    ruta = cap / "sesion.json"
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ruta)


def cargar_sesion(cap: Path) -> dict:
    return json.loads((cap / "sesion.json").read_text(encoding="utf-8"))


def resumen_captura(cap: Path) -> dict | None:
    """Estado de la captura de un proyecto (para la interfaz), o None si no hay."""
    if not (cap / "sesion.json").exists():
        return None
    try:
        s = cargar_sesion(cap)
    except (OSError, ValueError):
        return None
    mic = cap / "micro.pcm"
    return {"estado": s.get("estado"), "inicio": s.get("inicio") or s.get("creada"),
            "duracion": round(mic.stat().st_size / BPS, 1) if mic.exists() else 0,
            "fotogramas": len(list(cap.glob("f_*.jpg"))), "dispositivos": s.get("dispositivos"),
            "videos": [Path(v).name for v in s.get("obs", {}).get("videos", [])],
            "sincronizado": s.get("obs", {}).get("sincronizado_por")}


def _cola_log(ruta: Path) -> str:
    try:
        lineas = [x for x in ruta.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
        return " / ".join(lineas[-3:])[-400:]
    except OSError:
        return ""


def _desfase_entradas(log: Path) -> float:
    """Segundos que el audio del juego empezó después que el micro (mismo reloj de DirectShow)."""
    try:
        inicios = [float(x) for x in re.findall(r"start: (-?[\d.]+)", log.read_text(encoding="utf-8", errors="replace"))]
        return round(inicios[2] - inicios[1], 3) if len(inicios) >= 3 else 0.0
    except (OSError, ValueError):
        return 0.0


# ---------------------------------------------------------------- preparar (tras la partida)
def _hora_de_nombre(nombre: str, formato: str) -> float | None:
    """Hora de inicio (epoch) a partir del nombre de OBS, p. ej. «2026-11-20 17-50-57.mp4»."""
    patron = re.escape(formato)
    for cod, rx in (("%Y", r"\d{4}"), ("%m", r"\d{2}"), ("%d", r"\d{2}"), ("%H", r"\d{2}"), ("%M", r"\d{2}"), ("%S", r"\d{2}")):
        patron = patron.replace(re.escape(cod), f"({rx})", 1)
    m = re.search(patron, nombre)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(0), formato).timestamp()
    except ValueError:
        return None


def buscar_videos_obs(carpeta_obs: Path, formato: str, ini: float, fin: float, espera_max: float) -> list[tuple[Path, float]]:
    """Archivos de OBS que se solapan con [ini, fin], ya cerrados por OBS. Espera si todavía los está escribiendo."""
    from .util import info_video
    limite = time.time() + espera_max
    aviso_dado = False
    while True:
        candidatos = []
        for p in carpeta_obs.iterdir() if carpeta_obs.is_dir() else []:
            if p.suffix.lower() not in EXT_VIDEO:
                continue
            h = _hora_de_nombre(p.stem, formato)
            if h is not None and ini - 4 * 3600 < h < fin + 5:
                candidatos.append((h, p))
        candidatos.sort()
        # el último archivo que empieza antes de la captura y todos los que empiezan durante ella
        antes = [c for c in candidatos if c[0] <= ini]
        elegidos = (antes[-1:] if antes else []) + [c for c in candidatos if ini < c[0] < fin]
        pendiente = None
        if not elegidos:
            pendiente = "todavía no hay ningún archivo de OBS de esta partida"
        else:
            ultimo = elegidos[-1][1]
            if time.time() - ultimo.stat().st_mtime < 15:
                pendiente = f"OBS sigue escribiendo {ultimo.name}"
            else:
                try:
                    durs = [info_video(str(p))["duracion"] for _, p in elegidos]
                except Exception:  # noqa: BLE001  (un MP4 a medio escribir no se puede leer)
                    pendiente = f"todavía no se puede leer {ultimo.name} (¿OBS sigue grabando?)"
                else:
                    if elegidos[-1][0] + durs[-1] < fin - 30:
                        pendiente = "los archivos de OBS terminan antes que la captura (¿OBS sigue grabando?)"
                    res = [(p, h) for (h, p) in elegidos]
                    # descarta el primero si termina antes de que empiece la captura
                    if res and res[0][1] + durs[0] < ini:
                        res = res[1:]
                    if not pendiente and res:
                        return res
        if time.time() > limite:
            raise SystemExit(f"No encuentro los vídeos de OBS de esta partida en {carpeta_obs}: {pendiente}. "
                             "Comprueba la carpeta y el formato del nombre en la pestaña Directo y pulsa «Preparar» otra vez.")
        if not aviso_dado or int(time.time()) % 60 < 5:
            print(f"  · esperando: {pendiente}. Para OBS (detén la grabación) cuando termines.", flush=True)
            aviso_dado = True
        time.sleep(5)


def _audio_obs(fs: list[dict], pista: int, g0: float, g1: float, sr: int) -> np.ndarray:
    """Audio mono de una pista de los vídeos de OBS entre los tiempos globales g0 y g1."""
    from .util import tramos
    partes = []
    for f, a, b, _ in tramos(fs, max(0.0, g0), g1):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", f["ruta"],
                            "-map", f"0:a:{pista}", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], capture_output=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode(errors="replace")[-300:])
        partes.append(np.frombuffer(r.stdout, dtype=np.int16))
    if g0 < 0:
        partes.insert(0, np.zeros(int(-g0 * sr), dtype=np.int16))
    return np.concatenate(partes).astype(np.float32) if partes else np.zeros(0, np.float32)


def _ventana_con_sonido(x: np.ndarray, sr: int, largo: float, hasta: float) -> float:
    """Inicio (s) de la ventana de `largo` s con más sonido dentro de los primeros `hasta` s."""
    paso = int(5 * sr)
    n = min(len(x), int(hasta * sr)) // paso
    if n * paso < largo * sr:
        return 0.0
    energia = np.array([np.mean(np.abs(x[i * paso:(i + 1) * paso])) for i in range(n)])
    k = int(largo * sr) // paso
    sumas = np.convolve(energia, np.ones(k), "valid")
    return float(np.argmax(sumas) * paso / sr)


def sincronizar(pcm: Path, fs: list[dict], pista: int, estimado: float) -> tuple[float, float] | None:
    """Afina el desfase (tiempo global de OBS en que empieza la captura) correlando audio.
    Devuelve (desfase, calidad 0-1) o None si no se puede."""
    sr = 8000
    cap = np.memmap(pcm, dtype=np.int16, mode="r")[: int(1950 * SR)]  # solo hace falta el principio
    cap = cap[: len(cap) // 2 * 2].reshape(-1, 2).astype(np.float32).mean(axis=1)  # 16 -> 8 kHz
    if len(cap) < 20 * sr:
        return None
    largo = min(120.0, len(cap) / sr - 1)
    a = _ventana_con_sonido(cap, sr, largo, 1800)
    x = cap[int(a * sr): int((a + largo) * sr)]
    margen = 45.0  # cuánto puede fallar la estimación por los relojes
    g0 = estimado + a - margen
    try:
        y = _audio_obs(fs, pista, g0, estimado + a + largo + margen, sr)
    except RuntimeError as e:
        print(f"  · no se pudo leer la pista {pista} de OBS: {e}")
        return None
    if len(y) < len(x) + sr or np.std(x) < 1:
        return None
    x = x - x.mean()
    y = y - y.mean()
    n = 1 << int(np.ceil(np.log2(len(x) + len(y))))
    corr = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x, n)), n)[: len(y) - len(x) + 1]
    lag = int(np.argmax(corr))
    seg = y[lag: lag + len(x)]
    calidad = float(corr[lag] / (np.linalg.norm(x) * np.linalg.norm(seg) + 1e-9))
    return g0 + lag / sr - a, calidad


def _escribir_wav(destino: Path, pcm: Path, desfase: float, total: float) -> None:
    """Coloca el PCM capturado en el tiempo de OBS: silencio delante si empezó después, recorte si antes."""
    datos = np.memmap(pcm, dtype=np.int16, mode="r") if pcm.stat().st_size else np.zeros(0, np.int16)
    n_total = int(round(total * SR))
    ini = int(round(desfase * SR))
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        escritas = 0
        if ini > 0:
            ceros = min(ini, n_total)
            w.writeframes(np.zeros(ceros, np.int16).tobytes())
            escritas = ceros
            desde = 0
        else:
            desde = -ini
        trozo = SR * 600
        while escritas < n_total and desde < len(datos):
            parte = np.asarray(datos[desde: desde + min(trozo, n_total - escritas)])
            w.writeframes(parte.tobytes())
            escritas += len(parte)
            desde += len(parte)
        if escritas < n_total:
            w.writeframes(np.zeros(n_total - escritas, np.int16).tobytes())


def preparar(config: Path, espera_max: float = 1800) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from editar import firma_entrada
    from interfaz import escribir_toml
    from .fotogramas import medir_fotogramas
    from .util import cargar_config, fuentes, guardar_json, hms

    config = config.resolve()
    cfg = cargar_config(config, sin_videos=True)
    carpeta = cfg["trabajo"]["ruta"]
    cap = Path(str(cfg.get("proyecto", {}).get("captura") or "captura"))
    cap = cap if cap.is_absolute() else (config.parent / cap).resolve()
    if not (cap / "sesion.json").exists():
        raise SystemExit(f"Este proyecto no tiene captura en directo ({cap}).")
    ses = cargar_sesion(cap)
    d = cfg.get("directo", {})
    dur_cap = (cap / "micro.pcm").stat().st_size / BPS
    ini_cap = ses.get("inicio") or ses["creada"]
    fin_cap = ini_cap + dur_cap
    print(f"Captura: {datetime.fromtimestamp(ini_cap):%Y-%m-%d %H:%M:%S}, {hms(dur_cap)}, "
          f"{len(list(cap.glob('f_*.jpg')))} fotogramas")
    if dur_cap < 10:
        raise SystemExit("La captura no tiene audio (dura menos de 10 s). Revisa los dispositivos.")

    # 1. Vídeos de OBS
    carpeta_obs = Path(str(d.get("carpeta_obs", "")).strip() or ".")
    if not carpeta_obs.is_absolute():
        carpeta_obs = (config.parent / carpeta_obs).resolve()
    formato = d.get("formato_nombre", "%Y-%m-%d %H-%M-%S")
    print(f"[1/4] Buscando los vídeos de OBS en {carpeta_obs}...")
    videos = buscar_videos_obs(carpeta_obs, formato, ini_cap, fin_cap, espera_max)
    for p, h in videos:
        print(f"  · {p.name} (empieza {datetime.fromtimestamp(h):%H:%M:%S})")

    # El proyecto pasa a apuntar a los vídeos de OBS de la partida
    lista = [_ruta_rel(Path(p), config.parent) for p, _ in videos]
    escribir_toml(config, {"entrada": {"video": lista[0], "videos": lista if len(lista) > 1 else None}})
    cfg = cargar_config(config)
    fs = fuentes(cfg)
    total = sum(f["dur"] for f in fs)

    # 2. Sincronización
    print("[2/4] Sincronizando la captura con los vídeos de OBS...")
    estimado = ini_cap - videos[0][1]
    print(f"  · por la hora: la captura empieza en {estimado:+.1f} s del primer vídeo")
    desfases, por = {}, "reloj"
    for clave in ("micro", "juego"):
        fuente = cfg["entrada"][clave]
        if not fuente.startswith("pista:"):
            continue
        est = estimado + (ses.get("desfase_juego", 0.0) if clave == "juego" else 0.0)
        r = sincronizar(cap / f"{clave}.pcm", fs, int(fuente.split(":")[1]), est)
        if r and r[1] >= 0.25:
            desfases[clave], por = r[0], "audio"
            print(f"  · {clave}: {r[0]:+.2f} s (por el audio, coincidencia {r[1]:.0%})")
        else:
            print(f"  · {clave}: no se pudo afinar por el audio" + (f" (coincidencia {r[1]:.0%})" if r else ""))
    if "micro" not in desfases:
        desfases["micro"] = desfases["juego"] - ses.get("desfase_juego", 0.0) if "juego" in desfases else estimado
    if "juego" not in desfases:
        desfases["juego"] = desfases["micro"] + ses.get("desfase_juego", 0.0)

    # Si se prepara otra vez y cambia la sincronización o los vídeos, lo analizado con los tiempos viejos ya no vale
    # (las descripciones de los fotogramas sí: son las mismas imágenes)
    previo = ses.get("obs") or {}
    if previo and ([Path(v).name for v in previo.get("videos", [])] != [p.name for p, _ in videos] or
                   any(abs(previo.get("desfases", {}).get(k, 1e9) - v) > 0.02 for k, v in desfases.items())):
        from editar import borrar_desde
        print("  · la sincronización ha cambiado: se repite el análisis desde la transcripción")
        borrar_desde(carpeta, "transcribir")

    # 3. Archivos del análisis en el tiempo de OBS
    print("[3/4] Colocando audio y fotogramas en el tiempo de los vídeos...")
    for clave in ("micro", "juego"):
        _escribir_wav(carpeta / f"{clave}.wav", cap / f"{clave}.pcm", desfases[clave], total)
    destino = carpeta / "fotogramas"
    if destino.exists():
        shutil.rmtree(destino)
    destino.mkdir()
    intervalo = float(ses["intervalo_s"])
    tiempos = {}
    for k, f in enumerate(sorted(cap.glob("f_*.jpg"))):
        t = desfases["micro"] + k * intervalo  # la cámara virtual arranca a la vez que el micro (±1 s)
        if 0 <= t < total:
            nombre = f"f_{len(tiempos) + 1:06d}.jpg"
            shutil.copy2(f, destino / nombre)
            tiempos[nombre] = round(t, 2)
    guardar_json(carpeta / "fotogramas.json", medir_fotogramas(destino, tiempos, cfg["fotogramas"].get("facecam") or None))
    print(f"  · {len(tiempos)} fotogramas, audio de {hms(total)}")
    (carpeta / "entrada.json").write_text(json.dumps({"firma": firma_entrada(cfg), "videos": cfg["entrada"]["videos"]},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
    ses.update(estado="preparada", obs={"videos": [str(p) for p, _ in videos], "desfases": desfases,
                                        "estimado": estimado, "sincronizado_por": por})
    _guardar_sesion(cap, ses)

    # 4. Análisis sin prompt (hasta el diario)
    print("[4/4] Analizando (transcripción, audio, descripción de fotogramas y diario)...", flush=True)
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "editar.py"), str(config),
                        "--hasta", "diario"])
    if r.returncode != 0:
        raise SystemExit(r.returncode)
    print("\nSesión lista. Escribe en la pestaña Prompt lo que quieres sacar y pulsa ▶ Analizar.")


def _ruta_rel(p: Path, base: Path) -> str:
    try:
        return p.resolve().relative_to(base).as_posix()
    except ValueError:
        return str(p)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Prepara una sesión capturada en directo")
    ap.add_argument("accion", choices=["preparar", "dispositivos"])
    ap.add_argument("config", nargs="?", help="proyecto.toml del proyecto")
    ap.add_argument("--espera", type=float, default=1800, help="segundos máximos esperando a que OBS cierre los vídeos")
    a = ap.parse_args()
    if a.accion == "dispositivos":
        print(json.dumps(dispositivos(), ensure_ascii=False, indent=1))
    else:
        preparar(Path(a.config), a.espera)
