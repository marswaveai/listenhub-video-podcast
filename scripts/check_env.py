#!/usr/bin/env python3
"""Environment readiness check for ListenHub Video Podcast skill."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
    shutil.which("chromium-browser") or "",
]


def check_cmd(name: str) -> str | None:
    return shutil.which(name)


def has_videotoolbox() -> bool:
    if not check_cmd("ffmpeg"):
        return False
    try:
        out = subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"], text=True, stderr=subprocess.DEVNULL)
        return "h264_videotoolbox" in out
    except Exception:
        return False


def has_listenhub_key() -> tuple[bool, str]:
    if os.environ.get("LISTENHUB_API_KEY"):
        return True, "LISTENHUB_API_KEY env var"
    cfg = Path.home() / ".config/listenhub/openapi.json"
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            if data.get("apiKey") or data.get("token"):
                return True, str(cfg)
        except Exception:
            pass
    return False, "not set (optional: Route 2 host TTS or Route 3 BYO audio still works)"


def main() -> int:
    ok = True
    print("=== ListenHub Video Podcast Environment Check ===")
    print(f"Python:   {sys.version.split()[0]} ({sys.executable})")

    for mod in ("PIL", "numpy"):
        try:
            m = __import__(mod)
            print(f"{mod:9s} OK ({getattr(m, '__version__', 'installed')})")
        except ImportError:
            print(f"{mod:9s} MISSING -> pip install Pillow numpy")
            ok = False

    for bin_name in ("ffmpeg", "ffprobe"):
        path = check_cmd(bin_name)
        if path:
            print(f"{bin_name:9s} OK ({path})")
        else:
            print(f"{bin_name:9s} MISSING -> install FFmpeg")
            ok = False

    vt = has_videotoolbox()
    print(f"Encoder:  {'h264_videotoolbox (Apple Silicon/macOS hardware ~200fps)' if vt else 'libx264 (software fallback)'}")

    chrome = next((p for p in CHROME_CANDIDATES if p and os.path.exists(p)), None)
    if chrome:
        print(f"Chrome:   OK ({chrome})")
    else:
        print("Chrome:   MISSING -> install Google Chrome or Chromium")
        ok = False

    has_key, key_src = has_listenhub_key()
    print(f"API Key:  {'OK' if has_key else 'OPTIONAL'} ({key_src})")

    print("Status:   " + ("READY" if ok else "ACTION REQUIRED"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
