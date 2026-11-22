"""Llamadas a modelos: Ollama (local, texto y visión), la API de Claude y Claude Code (suscripción). Sin dependencias extra."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .util import extraer_json


def _post(url: str, cuerpo: dict, cabeceras: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(url, data=json.dumps(cuerpo).encode("utf-8"),
                                 headers={"Content-Type": "application/json", **cabeceras})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def ollama_chat(url: str, modelo: str, sistema: str, usuario: str,
                imagenes: list[bytes] | None = None, num_ctx: int = 8192) -> str:
    msg = {"role": "user", "content": usuario}
    if imagenes:
        msg["images"] = [base64.b64encode(b).decode() for b in imagenes]
    cuerpo = {"model": modelo, "stream": False, "format": "json",
              "messages": [{"role": "system", "content": sistema}, msg],
              "options": {"temperature": 0.2, "num_ctx": num_ctx}}
    return _post(url.rstrip("/") + "/api/chat", cuerpo, {})["message"]["content"]


def claude_chat(modelo: str, sistema: str, usuario: str, max_tokens: int = 8000) -> str:
    clave = os.environ.get("ANTHROPIC_API_KEY")
    if not clave:
        raise SystemExit("Falta la variable de entorno ANTHROPIC_API_KEY (tu clave de la API de Claude).")
    cuerpo = {"model": modelo, "max_tokens": max_tokens, "system": sistema,
              "messages": [{"role": "user", "content": usuario}]}
    cab = {"x-api-key": clave, "anthropic-version": "2023-06-01"}
    for intento in range(5):
        try:
            r = _post("https://api.anthropic.com/v1/messages", cuerpo, cab)
            uso = r.get("usage", {})
            print(f"    (tokens: entrada {uso.get('input_tokens')}, salida {uso.get('output_tokens')})")
            return "".join(b.get("text", "") for b in r["content"] if b.get("type") == "text")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 529) and intento < 4:
                espera = 10 * (intento + 1)
                print(f"    API ocupada ({e.code}), reintento en {espera} s...")
                time.sleep(espera)
                continue
            raise RuntimeError(f"Error de la API de Claude {e.code}: {e.read().decode()[:500]}")
    raise RuntimeError("La API de Claude no respondió")


def claude_code_chat(modelo: str, sistema: str, usuario: str, timeout: int = 1800) -> str:
    """Usa la CLI de Claude Code (`claude -p`) en modo sin interfaz: gasta tu suscripción, no créditos de API."""
    ejecutable = shutil.which("claude")
    if not ejecutable:
        raise SystemExit("No encuentro la CLI de Claude Code ('claude'). Instálala y ejecuta 'claude' una vez para iniciar sesión.")
    # Sin ANTHROPIC_API_KEY en el entorno: si estuviera, Claude Code la usaría y se cobraría a la API.
    entorno = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    with tempfile.TemporaryDirectory(prefix="editor_claude_") as tmp:
        # Carpeta vacía como directorio de trabajo: así no carga el CLAUDE.md ni la config del proyecto.
        sis = Path(tmp) / "sistema.txt"
        sis.write_text(sistema, encoding="utf-8")
        cmd = [ejecutable, "-p", "--output-format", "json", "--model", modelo,
               "--system-prompt-file", str(sis), "--tools", "", "--no-session-persistence",
               "--strict-mcp-config", "--disable-slash-commands"]
        for intento in range(3):
            r = subprocess.run(cmd, input=usuario, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=tmp, env=entorno, timeout=timeout)
            try:
                d = json.loads(r.stdout)
            except json.JSONDecodeError:
                d = {"is_error": True, "result": (r.stderr or r.stdout)[-800:]}
            if r.returncode == 0 and not d.get("is_error"):
                uso = d.get("usage", {})
                entrada = sum(uso.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                print(f"    (Claude Code: entrada {entrada} tokens, salida {uso.get('output_tokens')})")
                return d.get("result", "")
            error = str(d.get("result") or d.get("subtype") or r.stderr)[:800]
            if any(s in error.lower() for s in ("login", "authenticat", "not logged", "/login")):
                raise SystemExit(f"Claude Code no tiene sesión iniciada. Ejecuta 'claude' en una terminal y usa /login.\n{error}")
            if any(s in error.lower() for s in ("usage limit", "limit reached", "rate limit")):
                raise SystemExit(f"Has llegado al límite de uso de tu suscripción. Prueba más tarde.\n{error}")
            if intento < 2:
                print(f"    Claude Code falló ({error[:200]}), reintento en {15 * (intento + 1)} s...")
                time.sleep(15 * (intento + 1))
    raise RuntimeError(f"Claude Code no respondió: {error}")


def pedir_json(cfg: dict, sistema: str, usuario: str, reintentos: int = 2) -> dict:
    """Pide al modelo de montaje (Claude API, Claude Code u Ollama) una respuesta JSON, reintentando si viene mal."""
    m = cfg["montaje"]
    ultimo_error = None
    for _ in range(reintentos + 1):
        if m["proveedor"] == "claude":
            texto = claude_chat(m["modelo_claude"], sistema, usuario)
        elif m["proveedor"] == "claude_code":
            texto = claude_code_chat(m["modelo_claude"], sistema, usuario)
        else:
            texto = ollama_chat(cfg["vision"]["url"], m["modelo_ollama"], sistema, usuario,
                                num_ctx=int(m.get("contexto_ollama", 32768)))
        try:
            return extraer_json(texto)
        except (ValueError, json.JSONDecodeError) as e:
            ultimo_error = e
            usuario += "\n\nIMPORTANTE: tu respuesta anterior no era JSON válido. Responde SOLO con el JSON."
    raise RuntimeError(f"El modelo no devolvió JSON válido: {ultimo_error}")
