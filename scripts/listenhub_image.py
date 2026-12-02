#!/usr/bin/env python3
"""
ListenHub OpenAPI Image Generator (default: Seedream 5.5 `seedream-5-5`).

Uses the same LISTENHUB_API_KEY as listenhub_voice.py:
  - POST /v1/images/generation (sync)
  - POST /v1/images/generation/estimate-credits (estimate)
  - Supports local reference images (sent as inlineData base64) and public URLs (fileData)
    for character-sheet consistency across poses, inserts, and covers.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from listenhub_client import ListenHubError, api_request, download_file

DEFAULT_PROVIDER = "bytedance"
DEFAULT_MODEL = "seedream-5-5"


def encode_reference_image(spec: str) -> Dict[str, Any]:
    s = spec.strip()
    if s.startswith("http://") or s.startswith("https://") or s.startswith("gs://"):
        mime, _ = mimetypes.guess_type(s)
        return {
            "fileData": {
                "fileUri": s,
                "mimeType": mime or "image/png",
            }
        }
    p = Path(s)
    if not p.exists():
        raise FileNotFoundError(f"Reference image not found: {p}")
    mime, _ = mimetypes.guess_type(str(p))
    if not mime:
        mime = "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return {
        "inlineData": {
            "data": b64,
            "mimeType": mime,
        }
    }


def build_image_payload(
    *,
    prompt: str,
    provider: str = DEFAULT_PROVIDER,
    model: str = DEFAULT_MODEL,
    size: str = "2K",
    ratio: str = "16:9",
    quality: Optional[str] = None,
    references: Optional[List[str]] = None,
) -> Dict[str, Any]:
    if not prompt.strip():
        raise ValueError("Image prompt cannot be empty.")
    if not model.strip():
        raise ValueError("model is required (e.g. seedream-5-5).")
    if model == "seedream-5-5" and size == "4K":
        raise ValueError("seedream-5-5 supports 1K and 2K only (not 4K).")

    image_cfg: Dict[str, Any] = {"imageSize": size, "aspectRatio": ratio}
    if quality:
        image_cfg["quality"] = quality

    payload: Dict[str, Any] = {
        "provider": provider,
        "model": model,
        "prompt": prompt.strip(),
        "imageConfig": image_cfg,
    }
    if references:
        max_refs = 10 if model.startswith("seedream") else 14
        if len(references) > max_refs:
            raise ValueError(f"{model} accepts at most {max_refs} reference images.")
        payload["referenceImages"] = [encode_reference_image(r) for r in references]
    return payload


def cmd_estimate(args: argparse.Namespace) -> int:
    payload = build_image_payload(
        prompt=args.prompt or "estimate",
        provider=args.provider,
        model=args.model,
        size=args.size,
        ratio=args.ratio,
        quality=args.quality,
        references=args.ref,
    )
    resp = api_request("POST", "/v1/images/generation/estimate-credits", body=payload)
    print(json.dumps(resp.get("data", resp), ensure_ascii=False, indent=2))
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip() if args.prompt_file else (args.prompt or "")
    payload = build_image_payload(
        prompt=prompt,
        provider=args.provider,
        model=args.model,
        size=args.size,
        ratio=args.ratio,
        quality=args.quality,
        references=args.ref,
    )
    if args.dry_run:
        redacted = dict(payload)
        if "referenceImages" in redacted:
            redacted["referenceImages"] = [
                {"inlineData": {"mimeType": r["inlineData"]["mimeType"], "data": "<base64-omitted>"}}
                if "inlineData" in r
                else r
                for r in redacted["referenceImages"]
            ]
        print(json.dumps(redacted, ensure_ascii=False, indent=2))
        return 0

    resp = api_request("POST", "/v1/images/generation", body=payload, timeout=180)
    data = resp.get("data") or {}
    images = data.get("images") or []
    urls: List[str] = []
    for item in images:
        if isinstance(item, str):
            urls.append(item)
        elif isinstance(item, dict):
            u = item.get("url") or item.get("imageUrl")
            if u:
                urls.append(u)
    if not urls and data.get("imageUrl"):
        urls.append(data["imageUrl"])

    saved: List[str] = []
    if args.out and urls:
        out_p = Path(args.out)
        if len(urls) == 1:
            download_file(urls[0], out_p)
            saved.append(str(out_p))
        else:
            for i, u in enumerate(urls):
                p = out_p.with_stem(f"{out_p.stem}_{i:02d}")
                download_file(u, p)
                saved.append(str(p))

    print(json.dumps({"urls": urls, "saved": saved, "data": data}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="ListenHub OpenAPI Image Generator (default: seedream-5-5)")
    sub = p.add_subparsers(dest="cmd", required=True)

    for name, fn in (("generate", cmd_generate), ("estimate", cmd_estimate)):
        sp = sub.add_parser(name, help=f"{name.title()} image via ListenHub OpenAPI")
        sp.add_argument("--prompt", default=None)
        sp.add_argument("--prompt-file", default=None)
        sp.add_argument("--provider", default=DEFAULT_PROVIDER, help="bytedance | google | openai")
        sp.add_argument("--model", default=DEFAULT_MODEL, help="e.g. seedream-5-5, gemini-nano-banana-2.1, gpt-image-2")
        sp.add_argument("--size", default="2K", choices=["1K", "2K", "4K"])
        sp.add_argument("--ratio", default="16:9", choices=["16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "2:3", "3:2"])
        sp.add_argument("--quality", default=None, choices=["low", "medium", "high"])
        sp.add_argument("--ref", action="append", default=None, help="Reference image local path or public URL")
        if name == "generate":
            sp.add_argument("--out", default=None, help="Local path to save generated image")
            sp.add_argument("--dry-run", action="store_true")
        sp.set_defaults(func=fn)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ListenHubError, ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
