#!/usr/bin/env python3
"""
Generic podcast audio mixer for ListenHub Video Podcast.

Takes ordered speech segments (and optional interleaved demo clips), trims dead
edge silence, loudness-normalizes each clip to -16 LUFS broadcast standard, adds
subtle warm felt-piano chord transitions, exports a 256kbps MP3 master, and
writes an exact `chapters.json` timeline.

Usage:
  python3 mix_podcast.py --plan mix_plan.json --out player/media/podcast.mp3 --chapters chapters.json

Plan JSON format:
{
  "introPad": 1.8,
  "interGap": 1.0,
  "outroPad": 3.0,
  "chords": true,
  "items": [
    {"kind": "seg", "key": "part1", "title": "Opening", "audio": "segments/part1.mp3"},
    {
      "kind": "demo", "key": "demo1", "title": "Live Demo 01",
      "audio": "demos/clip1.mp4", "clipStart": 0.0, "clipEnd": 10.0,
      "badge": "LIVE DEMO 01", "headline": "Feature Demo", "sub": "Direct audio output",
      "video": "media/demo1.mp4"
    }
  ]
}
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

SR = 48000


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def probe_dur(path: Path) -> float:
    return float(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            text=True,
        ).strip()
    )


def prep_clip(
    src: Path,
    dst: Path,
    trim_silence: bool = True,
    clip_start: float | None = None,
    clip_end: float | None = None,
    target_lufs: float = -16.0,
) -> float:
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    if clip_start is not None:
        cmd += ["-ss", f"{clip_start:.3f}"]
    if clip_end is not None and clip_start is not None:
        cmd += ["-t", f"{max(0.1, clip_end - clip_start):.3f}"]
    elif clip_end is not None:
        cmd += ["-t", f"{clip_end:.3f}"]
    cmd += ["-i", str(src)]

    filters = []
    if trim_silence:
        filters.append(
            "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.12,"
            "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.15,areverse"
        )
        filters.append("highpass=f=75")
    filters.append(f"loudnorm=I={target_lufs}:TP=-1.5:LRA=9")
    cmd += ["-af", ",".join(filters), "-ar", str(SR), "-ac", "2", str(dst)]
    run(cmd)

    dur = probe_dur(dst)
    tmp = dst.with_suffix(".fade.wav")
    af2 = f"afade=t=in:st=0:d=0.02,afade=t=out:st={max(0.0, dur - 0.04):.3f}:d=0.04"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(dst), "-af", af2, "-ar", str(SR), "-ac", "2", str(tmp)])
    tmp.replace(dst)
    return probe_dur(dst)


def read_wav_stereo(path: Path) -> list[tuple[float, float]]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        n = wf.getnframes()
        vals = struct.unpack(f"<{n * ch}h", wf.readframes(n))
    if ch == 2:
        return [(vals[i] / 32768.0, vals[i + 1] / 32768.0) for i in range(0, len(vals), 2)]
    return [(v / 32768.0, v / 32768.0) for v in vals]


def add_warm_chord(
    buf: list[tuple[float, float]],
    start_s: float,
    notes_hz: list[float],
    dur_s: float,
    amp: float = 0.055,
) -> None:
    """Synthesize a soft felt-piano chord swell without external audio dependencies."""
    i0 = int(start_s * SR)
    n = int(dur_s * SR)
    for k in range(n):
        idx = i0 + k
        if idx < 0 or idx >= len(buf):
            continue
        t = k / SR
        attack = min(1.0, t / 0.14)
        decay = math.exp(-t * (2.6 / max(0.8, dur_s)))
        env = attack * decay
        sl = sr_s = 0.0
        for ni, f in enumerate(notes_hz):
            s = math.sin(2.0 * math.pi * f * t) * 0.78 + math.sin(2.0 * math.pi * 2.0 * f * t) * 0.14
            pan = 0.5 + (ni - (len(notes_hz) - 1) / 2.0) * 0.12
            sl += s * (1.0 - pan * 0.3)
            sr_s += s * (0.7 + pan * 0.3)
        scale = amp * env / max(1.0, len(notes_hz) ** 0.7)
        l0, r0 = buf[idx]
        buf[idx] = (l0 + sl * scale, r0 + sr_s * scale)


def write_wav_stereo(path: Path, samples: list[tuple[float, float]]) -> None:
    out = bytearray(len(samples) * 4)
    for i, (l, r) in enumerate(samples):
        l = math.tanh(l * 0.96)
        r = math.tanh(r * 0.96)
        struct.pack_into(
            "<hh", out, i * 4,
            max(-32767, min(32767, int(l * 32767))),
            max(-32767, min(32767, int(r * 32767))),
        )
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(out)


def fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Mix segmented podcast audio into a broadcast-ready MP3 + chapters.json")
    parser.add_argument("--plan", required=True, help="Path to mix_plan.json")
    parser.add_argument("--out", required=True, help="Output MP3 path")
    parser.add_argument("--chapters", required=True, help="Output chapters.json path")
    parser.add_argument("--bitrate", default="256k")
    args = parser.parse_args()

    plan_path = Path(args.plan).resolve()
    base_dir = plan_path.parent
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    items = plan.get("items") or []
    if not items:
        raise SystemExit("mix_plan.json has no items")

    intro_pad = float(plan.get("introPad", 1.8))
    inter_gap = float(plan.get("interGap", 0.9))
    outro_pad = float(plan.get("outroPad", 2.8))
    use_chords = bool(plan.get("chords", True))

    out_mp3 = Path(args.out).resolve()
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_ch = Path(args.chapters).resolve()
    out_ch.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="lhvp_mix_") as td:
        tmp_dir = Path(td)
        prepped = []
        for idx, item in enumerate(items):
            src = (base_dir / item["audio"]).resolve()
            dst = tmp_dir / f"{idx:02d}_{item['key']}.wav"
            is_demo = item.get("kind") == "demo"
            dur = prep_clip(
                src, dst,
                trim_silence=not is_demo,
                clip_start=item.get("clipStart"),
                clip_end=item.get("clipEnd"),
                target_lufs=-16.5 if is_demo else -16.0,
            )
            prepped.append((item, dst, dur))
            print(f"  prepped {item['key']} ({item.get('kind','seg')}): {dur:.2f}s")

        cursor = intro_pad
        chapters = []
        placements = []
        for idx, (item, wav_path, dur) in enumerate(prepped):
            start = cursor
            end = start + dur
            ch_entry = {
                "kind": item.get("kind", "seg"),
                "key": item["key"],
                "title": item["title"],
                "start": round(start, 2),
                "end": round(end, 2),
                "mmss": fmt_mmss(start),
            }
            for opt in ("badge", "headline", "sub", "video", "accent"):
                if opt in item:
                    ch_entry[opt] = item[opt]
            chapters.append(ch_entry)
            placements.append((start, end, wav_path, ch_entry["kind"]))
            gap = float(item.get("gapAfter", inter_gap))
            cursor = end + (gap if idx < len(prepped) - 1 else outro_pad)

        total_samples = int(math.ceil(cursor * SR))
        master: list[tuple[float, float]] = [(0.0, 0.0)] * total_samples

        if use_chords:
            add_warm_chord(master, 0.12, [174.61, 220.00, 261.63, 329.63, 392.00], 3.2, amp=0.07)

        chord_cycle = [
            [220.00, 261.63, 329.63],
            [174.61, 220.00, 261.63],
            [196.00, 246.94, 293.66],
            [174.61, 220.00, 329.63],
        ]
        for idx, (start, end, wav_path, kind) in enumerate(placements):
            seg = read_wav_stereo(wav_path)
            i0 = int(start * SR)
            for k, (l, r) in enumerate(seg):
                if i0 + k < total_samples:
                    l0, r0 = master[i0 + k]
                    master[i0 + k] = (l0 + l, r0 + r)
            if use_chords and idx < len(placements) - 1 and kind == "seg" and placements[idx + 1][3] == "seg":
                add_warm_chord(master, end + 0.12, chord_cycle[idx % len(chord_cycle)], 1.5, amp=0.045)

        if use_chords:
            end_last = placements[-1][1]
            add_warm_chord(master, end_last - 0.3, [130.81, 196.00, 246.94, 293.66, 329.63], 3.2, amp=0.08)

        master_wav = tmp_dir / "master.wav"
        write_wav_stereo(master_wav, master)
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(master_wav), "-c:a", "libmp3lame", "-b:a", args.bitrate, "-ar", str(SR), str(out_mp3)])

    final_dur = probe_dur(out_mp3)
    out_ch.write_text(json.dumps({"duration": round(final_dur, 2), "chapters": chapters}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"MIXED: {out_mp3} ({final_dur:.2f}s, {out_mp3.stat().st_size / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
