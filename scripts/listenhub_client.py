#!/usr/bin/env python3
"""
Zero-dependency ListenHub OpenAPI HTTP client and credential loader.

Credential lookup order (never hardcoded):
  1. LISTENHUB_API_KEY environment variable
  2. ~/.config/listenhub/openapi.json (compatible with `listenhub openapi config set-key`)

Get your own API key from your ListenHub account settings (API Keys page).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

DEFAULT_BASE_URL = "https://api.marswave.ai/openapi"
OPENAPI_CONFIG_PATH = Path.home() / ".config" / "listenhub" / "openapi.json"

VOICE_ERROR_HINTS: Dict[int, str] = {
    33001: "Task not found or not owned by this API key.",
    33002: "Speaker ID not found for a `speaker` voice entry.",
    33003: "ListenHub Voice generation service temporarily unavailable.",
    33004: "Invalid parameters (e.g. `voices` and `image` sent together, or voice entry mixing `id` and `url`).",
    33005: "Too many voices (SeedAudio 1.5 max 6; 1.0 max 3).",
    33006: "Not enough ListenHub credits.",
    33007: "Rate limited (5 requests/min per user on /generate).",
    33008: "Generation timed out upstream.",
    33009: "Per-user concurrency limit reached.",
    33015: "SeedAudio 1.5 reference audio supports WAV/MP3 only (replace file or select listenhub-voice-1.0).",
    33016: "Prompt is missing exact spoken dialogue lines. Add the words to be spoken.",
    33017: "Add more readable spoken text and reduce symbols or emojis.",
    33018: "Each reference audio must be 2-30s, combined <= 180s.",
    33019: "Use either a reference image or reference audio, not both.",
    33020: "Reference audio is too large (max 15 MiB per clip).",
    33021: "Could not read reference media. Re-upload or verify the public URL.",
    33022: "Reference image must be JPEG, PNG, or WebP.",
    33023: "Reference image must be <= 10 MiB.",
    33024: "Reference image width and height must each be 300-6000 px.",
    33025: "Reference image aspect ratio must be between 0.4 and 2.5.",
    33026: "Generated files have expired. Please generate again.",
}


class ListenHubError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        code: Optional[int] = None,
        payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.payload = payload


def get_base_url() -> str:
    return os.environ.get("LISTENHUB_API_BASE", DEFAULT_BASE_URL).rstrip("/")


def resolve_api_key() -> Tuple[Optional[str], Optional[str]]:
    """Return (api_key, source) where source is 'env', 'config', or None."""
    env_key = os.environ.get("LISTENHUB_API_KEY", "").strip()
    if env_key:
        return env_key, "env"

    if OPENAPI_CONFIG_PATH.exists():
        try:
            data = json.loads(OPENAPI_CONFIG_PATH.read_text(encoding="utf-8"))
            for field in ("apiKey", "api_key", "key", "token"):
                val = str(data.get(field) or "").strip()
                if val:
                    return val, str(OPENAPI_CONFIG_PATH)
        except Exception:
            pass
    return None, None


def mask_key(key: Optional[str]) -> str:
    if not key:
        return "<unset>"
    if len(key) <= 10:
        return "***"
    return f"{key[:6]}...{key[-4:]}"


def require_api_key() -> str:
    key, _ = resolve_api_key()
    if not key:
        raise ListenHubError(
            "LISTENHUB_API_KEY is not configured.\n"
            "Get your personal API key from your ListenHub account (API Keys settings), then either:\n"
            "  export LISTENHUB_API_KEY=\"lh_sk_your_key_here\"\n"
            "or run:\n"
            "  listenhub openapi config set-key"
        )
    return key


def api_request(
    method: str,
    path: str,
    *,
    body: Optional[Dict[str, Any]] = None,
    query: Optional[Dict[str, Any]] = None,
    timeout: int = 120,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Perform an authenticated JSON request against ListenHub OpenAPI."""
    token = api_key or require_api_key()
    url = f"{get_base_url()}{path}"
    if query:
        filtered = {k: v for k, v in query.items() if v is not None and v != ""}
        if filtered:
            url = f"{url}?{urllib.parse.urlencode(filtered)}"

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "listenhub-audio-drama-skill/1.0",
    }
    data_bytes = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        parsed = None
        code = None
        msg = raw[:500]
        try:
            parsed = json.loads(raw)
            code = parsed.get("code")
            msg = parsed.get("message") or msg
        except Exception:
            pass
        hint = VOICE_ERROR_HINTS.get(code, "") if isinstance(code, int) else ""
        full_msg = f"HTTP {e.code} on {method} {path}: code={code} {msg}"
        if hint:
            full_msg += f" ({hint})"
        raise ListenHubError(full_msg, status=e.code, code=code, payload=parsed) from e
    except urllib.error.URLError as e:
        raise ListenHubError(f"Network error calling {method} {path}: {e.reason}") from e

    code = parsed.get("code")
    if isinstance(code, int) and code != 0:
        msg = parsed.get("message") or "ListenHub API returned non-zero code"
        hint = VOICE_ERROR_HINTS.get(code, "")
        full_msg = f"ListenHub API error on {method} {path}: code={code} {msg}"
        if hint:
            full_msg += f" ({hint})"
        raise ListenHubError(full_msg, code=code, payload=parsed)

    return parsed


def download_file(url: str, dest: Path, timeout: int = 180) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "listenhub-audio-drama-skill/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)
    return dest


def put_file(url: str, src: Path, headers: Optional[Dict[str, str]] = None, timeout: int = 180) -> None:
    req_headers = dict(headers or {})
    if "Content-Type" not in {k.title(): v for k, v in req_headers.items()}:
        req_headers["Content-Type"] = "application/octet-stream"
    data = src.read_bytes()
    req = urllib.request.Request(url, data=data, headers=req_headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")[:300]
        raise ListenHubError(f"Upload PUT failed (HTTP {e.code}): {raw}", status=e.code) from e
