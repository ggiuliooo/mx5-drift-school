#!/usr/bin/env python3
"""
Incorpora tutti i file assets/models/*.glb (esportati da Blender 4.0.2)
in formato Base64 dentro index_realistic.html, così l'apertura diretta
via doppio click (file://) carica sempre 6/6 asset Blender senza server
locale e senza blocchi CORS.

Uso:
  python3 blender/embed_glb_in_html.py
"""

import os
import re
import glob
import json
import base64

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
MODELS_DIR = os.path.join(ROOT_DIR, "assets", "models")
HTML_PATH = os.path.join(ROOT_DIR, "index_realistic.html")

START_MARKER = "// === EMBEDDED-GLB-START ==="
END_MARKER = "// === EMBEDDED-GLB-END ==="


def main():
    glbs = sorted(glob.glob(os.path.join(MODELS_DIR, "*.glb")))
    if not glbs:
        raise SystemExit(f"Nessun file .glb trovato in {MODELS_DIR}")

    payload = {}
    raw_bytes = 0
    for path in glbs:
        name = os.path.basename(path)
        with open(path, "rb") as f:
            data = f.read()
        raw_bytes += len(data)
        payload[name] = base64.b64encode(data).decode("ascii")
        print(f"  + {name:24s} {len(data)/1024:6.1f} KB -> {len(payload[name])/1024:6.1f} KB b64")

    with open(HTML_PATH, "r", encoding="utf-8") as f:
        html = f.read()

    pattern = re.compile(re.escape(START_MARKER) + r"[\s\S]*?" + re.escape(END_MARKER))
    if not pattern.search(html):
        raise SystemExit("Marker EMBEDDED-GLB-START/END non trovati in index_realistic.html")

    replacement = (
        f"{START_MARKER}\n"
        f"const EMBEDDED_GLB_B64 = {json.dumps(payload, separators=(',', ':'))};\n"
        f"{END_MARKER}"
    )
    new_html = pattern.sub(lambda _: replacement, html, count=1)

    with open(HTML_PATH, "w", encoding="utf-8") as f:
        f.write(new_html)

    out_mb = os.path.getsize(HTML_PATH) / (1024 * 1024)
    print(f"[OK] Incorporati {len(payload)} .glb ({raw_bytes/1024:.1f} KB raw) in {HTML_PATH} -> {out_mb:.2f} MB totali.")


if __name__ == "__main__":
    main()
