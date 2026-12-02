#!/usr/bin/env python3
"""
Project scaffolder & ASR-to-Studio builder for ListenHub Video Podcast.

Subcommands:
  init     Create a ready-to-use video podcast workspace with studio player HTML.
  sync     Convert ListenHub ASR transcript.json + chapters.json into player/podcast_data.json
           and refresh player/index.html from assets/studio-player.html.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_HTML = SKILL_DIR / "assets/studio-player.html"
SAMPLE_DATA = SKILL_DIR / "examples/sample-podcast-data.json"


def cmd_init(args: argparse.Namespace) -> int:
    proj = Path(args.dir).resolve()
    for sub in ("prompts", "segments", "broll", "player/media"):
        (proj / sub).mkdir(parents=True, exist_ok=True)

    shutil.copy2(TEMPLATE_HTML, proj / "player/index.html")
    sample = json.loads(SAMPLE_DATA.read_text(encoding="utf-8"))
    if args.title:
        sample["title"] = args.title
    if args.studio:
        sample["studioName"] = args.studio
    if args.episode:
        sample["episodeBadge"] = args.episode
    if args.accent:
        sample["accentColor"] = args.accent
    if args.hosts:
        hosts = []
        for idx, raw in enumerate(args.hosts):
            parts = raw.split(":", 1)
            name = parts[0].strip()
            role = parts[1].strip() if len(parts) > 1 else ("Host" if idx == 0 else "Co-host")
            hosts.append({"id": f"host{idx+1}", "name": name, "role": role})
        sample["hosts"] = hosts

    (proj / "player/podcast_data.json").write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Initialized video podcast project at: {proj}")
    print(f"  Studio HTML: {proj / 'player/index.html'}")
    print(f"  Data config: {proj / 'player/podcast_data.json'}")
    return 0


def split_long_sentence(s: dict, max_chars: int = 38) -> list[tuple[float, float, str]]:
    st = round(s.get("startMs", int(s.get("start", 0) * 1000)) / 1000.0, 2)
    en = round(s.get("endMs", int(s.get("end", 0) * 1000)) / 1000.0, 2)
    txt = s.get("text", "").strip()
    words = s.get("words") or []
    if len(txt) <= max_chars or len(words) <= 8:
        return [(st, en, txt)]

    mid = len(words) // 2
    best_cut = mid
    for idx in range(max(2, mid - 5), min(len(words) - 2, mid + 6)):
        if words[idx].get("punctuation") in ("，", "。", "：", "？", ",", ".", "?", ";"):
            best_cut = idx + 1
            break
    t_mid = round(words[best_cut]["startMs"] / 1000.0, 2)
    p1 = "".join(w["text"] + w.get("punctuation", "") for w in words[:best_cut]).strip()
    p2 = "".join(w["text"] + w.get("punctuation", "") for w in words[best_cut:]).strip()
    return [(st, t_mid, p1), (t_mid, en, p2)]


def cmd_sync(args: argparse.Namespace) -> int:
    proj = Path(args.dir).resolve()
    player = proj / "player"
    player.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TEMPLATE_HTML, player / "index.html")

    data_path = player / "podcast_data.json"
    data = json.loads(data_path.read_text(encoding="utf-8")) if data_path.exists() else {}

    if args.chapters:
        ch_json = json.loads(Path(args.chapters).read_text(encoding="utf-8"))
        data["duration"] = ch_json["duration"]
        data["chapters"] = ch_json["chapters"]

    if args.transcript:
        tr = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
        sents = tr.get("sentences") or tr.get("segments") or tr.get("data", {}).get("sentences") or []
        host_ids = [h["id"] for h in (data.get("hosts") or [{"id": "host1"}, {"id": "host2"}])]
        speaker_overrides = {}
        if args.speakers:
            speaker_overrides = {int(k): v for k, v in json.loads(Path(args.speakers).read_text(encoding="utf-8")).items()}
        subs = []
        for idx, s in enumerate(sents):
            spk = speaker_overrides.get(idx, host_ids[idx % len(host_ids)])
            for st, en, txt in split_long_sentence(s, max_chars=args.max_chars):
                if txt:
                    subs.append({"start": st, "end": en, "speaker": spk, "text": txt})
        data["subtitles"] = subs

    data_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Synced {data_path} (chapters={len(data.get('chapters', []))}, subtitles={len(data.get('subtitles', []))})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Scaffold and sync ListenHub Video Podcast projects")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a new video podcast workspace")
    p_init.add_argument("dir", help="Target project directory")
    p_init.add_argument("--title", default="My Video Podcast Episode")
    p_init.add_argument("--studio", default="LISTENHUB STUDIO")
    p_init.add_argument("--episode", default="EP.01")
    p_init.add_argument("--accent", default="#ff621f", help="Hex brand accent color (default industrial orange)")
    p_init.add_argument("--hosts", nargs="*", help='Hosts as "Name:Role" pairs, e.g. "Alex:Host" "Maya:Co-host"')
    p_init.set_defaults(func=cmd_init)

    p_sync = sub.add_parser("sync", help="Sync chapters.json & ASR transcript.json into player/podcast_data.json")
    p_sync.add_argument("dir", help="Project directory")
    p_sync.add_argument("--chapters", help="Path to chapters.json")
    p_sync.add_argument("--transcript", help="Path to ListenHub ASR transcript.json")
    p_sync.add_argument("--speakers", help="Optional JSON mapping sentence index -> host id")
    p_sync.add_argument("--max-chars", type=int, default=38, help="Split long captions above this char length")
    p_sync.set_defaults(func=cmd_sync)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
