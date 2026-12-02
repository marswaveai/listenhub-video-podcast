#!/usr/bin/env python3
"""
ListenHub SeedAudio 1.5 (`listenhub-voice-1.5`) & Cloud ASR CLI.

Priority audio engine for listenhub-audio-drama:
  - End-to-end single-pass audio drama (multi-voice dialogue + acting + SFX + BGM)
    via POST /v1/listenhub-voice/generate (default model: listenhub-voice-1.5, up to 360s)
  - Video re-scoring (`reference_video`), 30-language video dubbing (`dubbing`),
    and stem separation (`separate`)
  - Free output recovery via POST /v1/listenhub-voice/tasks/{taskId}/retry when retryableOutput=true
  - Cloud word-level transcription via /v1/audio-transcriptions/* for exact subtitle alignment
    even without local whisper-cli.

Auth: set LISTENHUB_API_KEY in your environment (obtain from your ListenHub account API Keys page).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from listenhub_client import ListenHubError, api_request, download_file, put_file

DEFAULT_VOICE_MODEL = "listenhub-voice-1.5"
MAX_TEXT_CHARS = 1400


def _read_text(text: Optional[str], text_file: Optional[str]) -> str:
    if text_file:
        return Path(text_file).read_text(encoding="utf-8").strip()
    return (text or "").strip()


def parse_voice_specs(specs: Optional[List[str]], model: str = DEFAULT_VOICE_MODEL) -> List[Dict[str, str]]:
    """Parse `--voice speaker:<id>` or `--voice reference:<url>` specs."""
    if not specs:
        return []
    limit = 6 if model == "listenhub-voice-1.5" else 3
    if len(specs) > limit:
        raise ValueError(f"{model} supports at most {limit} voices, got {len(specs)}.")
    voices: List[Dict[str, str]] = []
    for raw in specs:
        s = raw.strip()
        if s.startswith("speaker:"):
            vid = s[len("speaker:"):].strip()
            if not vid:
                raise ValueError("Empty speaker id in --voice speaker:<id>.")
            voices.append({"type": "speaker", "id": vid})
        elif s.startswith("reference:"):
            url = s[len("reference:"):].strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                raise ValueError(f"Reference voice must be a public http(s) URL: {url}")
            voices.append({"type": "reference", "url": url})
        else:
            raise ValueError(
                f"Invalid --voice spec {raw!r}. Expected 'speaker:<voiceId>' or 'reference:<https-url>'."
            )
    return voices


def build_image_ref(image_spec: str) -> Dict[str, str]:
    s = image_spec.strip()
    if s.startswith("http://") or s.startswith("https://"):
        return {"url": s}
    p = Path(s)
    if not p.exists():
        raise FileNotFoundError(f"Reference image not found: {p}")
    mime, _ = mimetypes.guess_type(str(p))
    if mime not in ("image/jpeg", "image/png", "image/webp"):
        raise ValueError(f"Reference image must be JPEG/PNG/WebP, got {mime or p.suffix}")
    raw = p.read_bytes()
    if len(raw) > 10 * 1024 * 1024:
        raise ValueError("Reference image exceeds 10 MiB limit.")
    b64 = base64.b64encode(raw).decode("ascii")
    return {"data": f"data:{mime};base64,{b64}"}


def build_generate_payload(
    *,
    model: str = DEFAULT_VOICE_MODEL,
    mode: str = "create",
    text: Optional[str] = None,
    voices: Optional[List[Dict[str, str]]] = None,
    image: Optional[Dict[str, str]] = None,
    video_url: Optional[str] = None,
    source_audio_url: Optional[str] = None,
    dubbing: Optional[Dict[str, Any]] = None,
    include: Optional[List[str]] = None,
    audio_format: str = "mp3",
    sample_rate: Optional[int] = None,
    speech_rate: Optional[float] = None,
    loudness_rate: Optional[float] = None,
    pitch_rate: Optional[float] = None,
    duration_hint: Optional[float] = None,
    watermark: Optional[bool] = None,
) -> Dict[str, Any]:
    """Construct and validate a ListenHubVoiceGenerateRequest JSON payload."""
    if mode not in ("create", "reference_video", "dubbing", "separate"):
        raise ValueError(f"Unsupported mode: {mode}")
    if mode != "create" and model != "listenhub-voice-1.5":
        raise ValueError(f"mode={mode!r} requires model='listenhub-voice-1.5'.")

    payload: Dict[str, Any] = {"model": model, "mode": mode}

    if mode == "dubbing":
        if text or voices or image:
            raise ValueError("mode='dubbing' forbids text, voices, and image.")
        if not video_url:
            raise ValueError("mode='dubbing' requires --video-url.")
        if not dubbing or not dubbing.get("targetLanguage"):
            raise ValueError("mode='dubbing' requires dubbing.targetLanguage.")
        payload["video"] = {"url": video_url}
        payload["dubbing"] = dubbing
    else:
        if not text:
            raise ValueError(f"mode={mode!r} requires non-empty text.")
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(
                f"Prompt length is {len(text)} chars, exceeding the {MAX_TEXT_CHARS}-char API limit. "
                "Split into two parts or tighten descriptions."
            )
        payload["text"] = text

    if mode == "create":
        if voices and image:
            raise ValueError("voices and image are mutually exclusive.")
        if voices:
            payload["voices"] = voices
        if image:
            payload["image"] = image
    elif mode == "reference_video":
        if not video_url:
            raise ValueError("mode='reference_video' requires --video-url.")
        if image:
            raise ValueError("mode='reference_video' does not allow image.")
        payload["video"] = {"url": video_url}
        if voices:
            payload["voices"] = voices
    elif mode == "separate":
        if not source_audio_url:
            raise ValueError("mode='separate' requires --source-audio-url.")
        if voices or image or video_url:
            raise ValueError("mode='separate' does not allow voices, image, or video.")
        payload["sourceAudio"] = {"url": source_audio_url}

    if include:
        payload["include"] = list(dict.fromkeys(include))

    audio_cfg: Dict[str, Any] = {}
    if audio_format:
        audio_cfg["format"] = audio_format
    if sample_rate is not None:
        if audio_format == "ogg_opus" and sample_rate != 48000:
            raise ValueError("ogg_opus requires sampleRate=48000.")
        audio_cfg["sampleRate"] = sample_rate
    if mode in ("create", "reference_video"):
        if speech_rate is not None:
            audio_cfg["speechRate"] = speech_rate
        if loudness_rate is not None:
            audio_cfg["loudnessRate"] = loudness_rate
        if pitch_rate is not None:
            audio_cfg["pitchRate"] = pitch_rate
    elif any(x is not None for x in (speech_rate, loudness_rate, pitch_rate)):
        raise ValueError(f"mode={mode!r} does not accept speechRate, loudnessRate, or pitchRate.")

    if audio_cfg:
        payload["audioConfig"] = audio_cfg

    if duration_hint is not None:
        max_dur = 360 if model == "listenhub-voice-1.5" else 110
        if not (1 <= duration_hint <= max_dur):
            raise ValueError(f"durationHint must be within 1..{max_dur} for {model}.")
        payload["durationHint"] = duration_hint

    if watermark is not None:
        payload["watermark"] = watermark

    return payload


def poll_voice_task(
    task_id: str,
    *,
    timeout: int = 360,
    interval: int = 6,
    auto_retry_output: bool = True,
) -> Dict[str, Any]:
    deadline = time.time() + timeout
    retried = False
    while True:
        resp = api_request("GET", f"/v1/listenhub-voice/tasks/{task_id}")
        data = resp.get("data") or {}
        status = data.get("status")
        if status == "success":
            return data
        if status == "failed":
            if auto_retry_output and data.get("retryableOutput") and not retried:
                retried = True
                print(
                    f"[listenhub-voice] Task {task_id} failed with retryableOutput=true; "
                    "calling /retry (free recovery)...",
                    file=sys.stderr,
                )
                api_request("POST", f"/v1/listenhub-voice/tasks/{task_id}/retry", body={})
                time.sleep(min(interval, 5))
                continue
            raise ListenHubError(
                f"Voice task {task_id} failed: code={data.get('errorCode')} "
                f"{data.get('errorMessage') or 'unknown error'} "
                f"(creditRefunded={data.get('creditRefunded')})",
                payload=data,
            )
        if time.time() >= deadline:
            raise ListenHubError(
                f"Timed out waiting for task {task_id} (last status={status}). "
                f"Check later with: python3 scripts/listenhub_voice.py status {task_id} --wait",
                payload=data,
            )
        print(f"[listenhub-voice] task={task_id} status={status}...", file=sys.stderr)
        time.sleep(interval)


def save_task_outputs(task: Dict[str, Any], out_path: Optional[Path], out_dir: Optional[Path]) -> List[str]:
    saved: List[str] = []
    outputs = task.get("outputs") or []
    audio_url = task.get("audioUrl")

    if out_path and audio_url:
        download_file(audio_url, out_path)
        saved.append(str(out_path))
        meta_path = out_path.with_suffix(out_path.suffix + ".meta.json")
        meta_path.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")

    if out_dir and outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx, item in enumerate(outputs):
            url = item.get("url")
            if not url:
                continue
            ext = item.get("format") or "bin"
            stem = item.get("name") or f"{item.get('type', 'track')}_{idx:02d}"
            safe_stem = "".join(c if c.isalnum() or c in "-_." else "_" for c in stem)
            dest = out_dir / f"{safe_stem}.{ext}"
            download_file(url, dest)
            saved.append(str(dest))
        (out_dir / f"task_{task.get('id', 'result')}.meta.json").write_text(
            json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    elif out_dir and audio_url and not out_path:
        out_dir.mkdir(parents=True, exist_ok=True)
        ext = ((task.get("params") or {}).get("audioConfig") or {}).get("format") or "mp3"
        dest = out_dir / f"{task.get('id', 'audio')}.{ext}"
        download_file(audio_url, dest)
        saved.append(str(dest))
        (out_dir / f"{task.get('id', 'audio')}.meta.json").write_text(
            json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return saved


def probe_duration_ms(audio_path: Path) -> int:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(audio_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    sec = float(proc.stdout.strip())
    return max(1, int(round(sec * 1000)))


def cmd_voices(args: argparse.Namespace) -> int:
    resp = api_request("GET", "/v1/listenhub-voice/voices", query={"keyword": args.keyword})
    print(json.dumps(resp.get("data", resp), ensure_ascii=False, indent=2))
    return 0


def cmd_estimate(args: argparse.Namespace) -> int:
    body: Dict[str, Any] = {"model": args.model, "mode": args.mode}
    if args.duration is not None:
        body["durationHint"] = args.duration
    resp = api_request("POST", "/v1/listenhub-voice/estimate-credits", body=body)
    print(json.dumps(resp.get("data", resp), ensure_ascii=False, indent=2))
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    text = _read_text(args.text, args.text_file)
    voices = parse_voice_specs(args.voice, model=args.model) if args.voice else None
    image = build_image_ref(args.image) if args.image else None
    payload = build_generate_payload(
        model=args.model,
        mode="create",
        text=text,
        voices=voices,
        image=image,
        audio_format=args.format,
        sample_rate=args.sample_rate,
        speech_rate=args.speech_rate,
        loudness_rate=args.loudness_rate,
        pitch_rate=args.pitch_rate,
        duration_hint=args.duration_hint,
        watermark=args.watermark,
    )
    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    resp = api_request("POST", "/v1/listenhub-voice/generate", body=payload)
    task_id = (resp.get("data") or {}).get("taskId")
    if not task_id:
        raise ListenHubError(f"Missing taskId in response: {resp}")

    if args.no_wait:
        print(json.dumps(resp.get("data"), ensure_ascii=False, indent=2))
        return 0

    task = poll_voice_task(task_id, timeout=args.timeout, interval=args.interval)
    saved = save_task_outputs(
        task,
        Path(args.out) if args.out else None,
        Path(args.out_dir) if args.out_dir else None,
    )
    print(json.dumps({"task": task, "saved": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_reference_video(args: argparse.Namespace) -> int:
    text = _read_text(args.text, args.text_file)
    voices = parse_voice_specs(args.voice, model=DEFAULT_VOICE_MODEL) if args.voice else None
    payload = build_generate_payload(
        model=DEFAULT_VOICE_MODEL,
        mode="reference_video",
        text=text,
        voices=voices,
        video_url=args.video_url,
        include=args.include,
        audio_format=args.format,
        sample_rate=args.sample_rate,
        speech_rate=args.speech_rate,
        loudness_rate=args.loudness_rate,
        pitch_rate=args.pitch_rate,
        duration_hint=args.duration_hint,
        watermark=args.watermark,
    )
    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    resp = api_request("POST", "/v1/listenhub-voice/generate", body=payload)
    task_id = (resp.get("data") or {}).get("taskId")
    if args.no_wait:
        print(json.dumps(resp.get("data"), ensure_ascii=False, indent=2))
        return 0
    task = poll_voice_task(task_id, timeout=args.timeout, interval=args.interval)
    saved = save_task_outputs(
        task,
        Path(args.out) if args.out else None,
        Path(args.out_dir) if args.out_dir else None,
    )
    print(json.dumps({"task": task, "saved": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_dubbing(args: argparse.Namespace) -> int:
    dub_cfg: Dict[str, Any] = {"targetLanguage": args.target_lang}
    if args.dialogue_enhancement:
        dub_cfg["dialogueEnhancement"] = args.dialogue_enhancement
    if args.custom_subtitle_url:
        dub_cfg["customSubtitle"] = {"format": "srt", "url": args.custom_subtitle_url}
    if args.glossary_json:
        dub_cfg["glossaries"] = json.loads(Path(args.glossary_json).read_text(encoding="utf-8"))
    payload = build_generate_payload(
        model=DEFAULT_VOICE_MODEL,
        mode="dubbing",
        video_url=args.video_url,
        dubbing=dub_cfg,
        include=args.include,
        audio_format=args.format,
        sample_rate=args.sample_rate,
        watermark=args.watermark,
    )
    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    resp = api_request("POST", "/v1/listenhub-voice/generate", body=payload)
    task_id = (resp.get("data") or {}).get("taskId")
    if args.no_wait:
        print(json.dumps(resp.get("data"), ensure_ascii=False, indent=2))
        return 0
    task = poll_voice_task(task_id, timeout=args.timeout, interval=args.interval)
    saved = save_task_outputs(
        task,
        Path(args.out) if args.out else None,
        Path(args.out_dir) if args.out_dir else None,
    )
    print(json.dumps({"task": task, "saved": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_separate(args: argparse.Namespace) -> int:
    text = _read_text(args.text, args.text_file)
    payload = build_generate_payload(
        model=DEFAULT_VOICE_MODEL,
        mode="separate",
        text=text,
        source_audio_url=args.source_audio_url,
        audio_format=args.format,
        sample_rate=args.sample_rate,
        watermark=args.watermark,
    )
    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    resp = api_request("POST", "/v1/listenhub-voice/generate", body=payload)
    task_id = (resp.get("data") or {}).get("taskId")
    if args.no_wait:
        print(json.dumps(resp.get("data"), ensure_ascii=False, indent=2))
        return 0
    task = poll_voice_task(task_id, timeout=args.timeout, interval=args.interval)
    saved = save_task_outputs(task, None, Path(args.out_dir) if args.out_dir else Path("stems"))
    print(json.dumps({"task": task, "saved": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    if args.wait:
        task = poll_voice_task(args.task_id, timeout=args.timeout, interval=args.interval)
    else:
        task = (api_request("GET", f"/v1/listenhub-voice/tasks/{args.task_id}").get("data")) or {}
    saved = []
    if task.get("status") == "success":
        saved = save_task_outputs(
            task,
            Path(args.out) if args.out else None,
            Path(args.out_dir) if args.out_dir else None,
        )
    print(json.dumps({"task": task, "saved": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_retry(args: argparse.Namespace) -> int:
    api_request("POST", f"/v1/listenhub-voice/tasks/{args.task_id}/retry", body={})
    task = poll_voice_task(args.task_id, timeout=args.timeout, interval=args.interval, auto_retry_output=False)
    saved = save_task_outputs(
        task,
        Path(args.out) if args.out else None,
        Path(args.out_dir) if args.out_dir else None,
    )
    print(json.dumps({"task": task, "saved": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_transcribe(args: argparse.Namespace) -> int:
    audio_path = Path(args.audio)
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")
    file_size = audio_path.stat().st_size
    if file_size > 52428800:
        raise ValueError("Audio file exceeds 50 MiB limit for ListenHub transcription.")
    mime, _ = mimetypes.guess_type(str(audio_path))
    if not mime:
        mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "application/octet-stream"
    duration_ms = probe_duration_ms(audio_path)

    # 1. Request private presigned upload URL
    up = api_request(
        "POST",
        "/v1/audio-transcriptions/uploads",
        body={
            "fileName": audio_path.name,
            "contentType": mime,
            "fileSize": file_size,
        },
    ).get("data") or {}
    file_key = up["fileKey"]
    presigned_url = up["presignedUrl"]
    put_headers = up.get("headers") or {"Content-Type": mime}

    # 2. PUT raw file directly
    put_file(presigned_url, audio_path, headers=put_headers)

    # 3. Create transcription task with stable idempotencyKey
    digest = hashlib.sha256(audio_path.read_bytes()).hexdigest()[:16]
    idem_key = f"lhad_{digest}_{int(time.time())}"
    body: Dict[str, Any] = {
        "fileKey": file_key,
        "fileName": audio_path.name,
        "durationMs": duration_ms,
        "idempotencyKey": idem_key,
    }
    if args.terms:
        body["terms"] = args.terms[:50]

    task = api_request("POST", "/v1/audio-transcriptions", body=body).get("data") or {}
    task_id = task["id"]

    # 4. Poll until completed
    deadline = time.time() + args.timeout
    while True:
        st = api_request("GET", f"/v1/audio-transcriptions/{task_id}").get("data") or {}
        status = st.get("status")
        if status == "completed":
            break
        if status == "failed":
            raise ListenHubError(f"Transcription task {task_id} failed: {st}", payload=st)
        if time.time() >= deadline:
            raise ListenHubError(f"Timed out waiting for transcription {task_id} (status={status})", payload=st)
        print(f"[listenhub-asr] task={task_id} status={status}...", file=sys.stderr)
        time.sleep(max(5, args.interval))

    # 5. Fetch word-level transcript JSON
    transcript = api_request("GET", f"/v1/audio-transcriptions/{task_id}/transcript").get("data") or {}
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "taskId": task_id,
                "out": args.out,
                "sentences": len(transcript.get("sentences") or []),
                "detectedLanguage": transcript.get("detectedLanguage"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="ListenHub SeedAudio 1.5 (listenhub-voice-1.5) & Cloud ASR CLI"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_v = sub.add_parser("voices", help="List built-in ListenHub Voice presets")
    p_v.add_argument("--keyword", default=None)
    p_v.set_defaults(func=cmd_voices)

    p_e = sub.add_parser("estimate", help="Estimate credits before generating")
    p_e.add_argument("--model", default=DEFAULT_VOICE_MODEL, choices=["listenhub-voice-1.5", "listenhub-voice-1.0"])
    p_e.add_argument("--mode", default="create", choices=["create", "reference_video", "dubbing", "separate"])
    p_e.add_argument("--duration", type=float, default=60.0)
    p_e.set_defaults(func=cmd_estimate)

    p_g = sub.add_parser("generate", help="Generate end-to-end audio drama via SeedAudio 1.5")
    p_g.add_argument("--model", default=DEFAULT_VOICE_MODEL, choices=["listenhub-voice-1.5", "listenhub-voice-1.0"])
    p_g.add_argument("--text", default=None)
    p_g.add_argument("--text-file", default=None)
    p_g.add_argument("--voice", action="append", default=None, help="speaker:<id> or reference:<url> (repeatable)")
    p_g.add_argument("--image", default=None, help="Reference image path or URL (mutually exclusive with --voice)")
    p_g.add_argument("--format", default="mp3", choices=["mp3", "wav", "pcm", "ogg_opus"])
    p_g.add_argument("--sample-rate", type=int, default=None, choices=[8000, 16000, 24000, 32000, 44100, 48000])
    p_g.add_argument("--speech-rate", type=float, default=None)
    p_g.add_argument("--loudness-rate", type=float, default=None)
    p_g.add_argument("--pitch-rate", type=float, default=None)
    p_g.add_argument("--duration-hint", type=float, default=None)
    p_g.add_argument("--watermark", action="store_true", default=None)
    p_g.add_argument("--out", default=None, help="Output audio file path")
    p_g.add_argument("--out-dir", default=None, help="Directory to save all outputs + metadata")
    p_g.add_argument("--no-wait", action="store_true")
    p_g.add_argument("--dry-run", action="store_true", help="Print validated JSON payload without calling API")
    p_g.add_argument("--timeout", type=int, default=360)
    p_g.add_argument("--interval", type=int, default=6)
    p_g.set_defaults(func=cmd_generate)

    p_rv = sub.add_parser("reference-video", help="Re-dub or re-score a video with SeedAudio 1.5")
    p_rv.add_argument("--video-url", required=True)
    p_rv.add_argument("--text", default=None)
    p_rv.add_argument("--text-file", default=None)
    p_rv.add_argument("--voice", action="append", default=None)
    p_rv.add_argument("--include", action="append", default=None, choices=["video_url"])
    p_rv.add_argument("--format", default="mp3", choices=["mp3", "wav", "pcm", "ogg_opus"])
    p_rv.add_argument("--sample-rate", type=int, default=None)
    p_rv.add_argument("--speech-rate", type=float, default=None)
    p_rv.add_argument("--loudness-rate", type=float, default=None)
    p_rv.add_argument("--pitch-rate", type=float, default=None)
    p_rv.add_argument("--duration-hint", type=float, default=None)
    p_rv.add_argument("--watermark", action="store_true", default=None)
    p_rv.add_argument("--out", default=None)
    p_rv.add_argument("--out-dir", default=None)
    p_rv.add_argument("--no-wait", action="store_true")
    p_rv.add_argument("--dry-run", action="store_true")
    p_rv.add_argument("--timeout", type=int, default=420)
    p_rv.add_argument("--interval", type=int, default=6)
    p_rv.set_defaults(func=cmd_reference_video)

    p_d = sub.add_parser("dubbing", help="Translate & dub a video into 30 target languages (SeedAudio 1.5)")
    p_d.add_argument("--video-url", required=True)
    p_d.add_argument("--target-lang", required=True)
    p_d.add_argument("--dialogue-enhancement", choices=["off", "low", "medium", "high"], default=None)
    p_d.add_argument("--custom-subtitle-url", default=None)
    p_d.add_argument("--glossary-json", default=None)
    p_d.add_argument(
        "--include",
        action="append",
        default=None,
        choices=["video_url", "subtitles.srt", "subtitles.jsonl", "subtitles_source.srt", "subtitles_source.jsonl"],
    )
    p_d.add_argument("--format", default="mp3", choices=["mp3", "wav", "pcm", "ogg_opus"])
    p_d.add_argument("--sample-rate", type=int, default=None)
    p_d.add_argument("--watermark", action="store_true", default=None)
    p_d.add_argument("--out", default=None)
    p_d.add_argument("--out-dir", default=None)
    p_d.add_argument("--no-wait", action="store_true")
    p_d.add_argument("--dry-run", action="store_true")
    p_d.add_argument("--timeout", type=int, default=420)
    p_d.add_argument("--interval", type=int, default=6)
    p_d.set_defaults(func=cmd_dubbing)

    p_sep = sub.add_parser("separate", help="Separate an audio file into up to 6 stems (SeedAudio 1.5)")
    p_sep.add_argument("--source-audio-url", required=True)
    p_sep.add_argument("--text", default=None)
    p_sep.add_argument("--text-file", default=None)
    p_sep.add_argument("--format", default="wav", choices=["mp3", "wav", "pcm", "ogg_opus"])
    p_sep.add_argument("--sample-rate", type=int, default=None)
    p_sep.add_argument("--watermark", action="store_true", default=None)
    p_sep.add_argument("--out-dir", default="stems")
    p_sep.add_argument("--no-wait", action="store_true")
    p_sep.add_argument("--dry-run", action="store_true")
    p_sep.add_argument("--timeout", type=int, default=360)
    p_sep.add_argument("--interval", type=int, default=6)
    p_sep.set_defaults(func=cmd_separate)

    p_st = sub.add_parser("status", help="Inspect or wait on an existing ListenHub Voice task")
    p_st.add_argument("task_id")
    p_st.add_argument("--wait", action="store_true")
    p_st.add_argument("--out", default=None)
    p_st.add_argument("--out-dir", default=None)
    p_st.add_argument("--timeout", type=int, default=360)
    p_st.add_argument("--interval", type=int, default=6)
    p_st.set_defaults(func=cmd_status)

    p_rt = sub.add_parser("retry", help="Recover outputs from a failed task when retryableOutput=true (free)")
    p_rt.add_argument("task_id")
    p_rt.add_argument("--out", default=None)
    p_rt.add_argument("--out-dir", default=None)
    p_rt.add_argument("--timeout", type=int, default=300)
    p_rt.add_argument("--interval", type=int, default=5)
    p_rt.set_defaults(func=cmd_retry)

    p_tr = sub.add_parser("transcribe", help="Run ListenHub cloud word-level ASR for subtitle alignment")
    p_tr.add_argument("audio", help="Local audio file path (mp3/wav/m4a/etc., <= 50 MiB)")
    p_tr.add_argument("--terms", nargs="*", default=None, help="Optional proper nouns / character names")
    p_tr.add_argument("--out", required=True, help="Output transcript JSON path")
    p_tr.add_argument("--timeout", type=int, default=300)
    p_tr.add_argument("--interval", type=int, default=5)
    p_tr.set_defaults(func=cmd_transcribe)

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
