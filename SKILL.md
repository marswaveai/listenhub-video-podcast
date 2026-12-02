---
name: listenhub-video-podcast
description: >
  Produce complete 3–10 minute dual-host or multi-host video podcasts with
  ListenHub SeedAudio 1.5, real-time 44-bar audio FFT spectrum, spinning
  direct-drive vinyl studio console, synchronized subtitles, Ken Burns media
  photo B-roll, embedded video demos, and a magazine cover — then export to
  3:4 portrait (1080x1440) or 4:3 landscape (1440x1080) MP4 at 3x–5x realtime
  speed via hardware-accelerated compositing instead of slow screen recording
  or frame-by-frame browser capture. Use when the user asks to create a video
  podcast, turn a topic or news event into a dual-host podcast video, pair an
  audio podcast with a studio visual player, add media B-roll photos and a
  cover to a podcast, export a podcast for WeChat Channels / Bilibili /
  Xiaohongshu / YouTube Shorts, or says "做个视频播客", "双人播客视频",
  "播客配画面", "播客转视频", "播客工作台", "给播客加 B-roll 和封面".
---

# ListenHub Video Podcast

Turn any topic, article, news event, or existing audio podcast into a **publish-ready 3:4 portrait or 4:3 landscape video podcast** in minutes — featuring a Swiss-editorial × Hi-Fi direct-drive vinyl studio console, real FFT audio spectrum, dynamic speaker indicators, verbatim synced captions, Ken Burns media B-roll photos, embedded video demos, and a magazine-grade cover.

Core architectural win: **never wait 5 minutes to screen-record in real time, and never capture 9,000+ full-screen headless browser frames.** `scripts/fast_export.py` captures native HTML/CSS plates and micro-sprites once (~15s), computes a real 44-bar FFT spectrum from the master audio, and runs a dirty-rect NumPy compositor directly into macOS `h264_videotoolbox` (or `libx264` fallback) — exporting a 5-minute 1080×1440 30fps MP4 in **~60–80 seconds**.

## Step 0: Check Environment & Pick Audio Route

```bash
python3 scripts/check_env.py
```

Local requirements: Python 3.9+, `Pillow`, `numpy`, `ffmpeg`/`ffprobe`, and Chrome/Chromium.

Pick the highest available route automatically (never hardcode or commit API keys):

| Route | When to Use | Voice & ASR | Cover Image |
| --- | --- | --- | --- |
| **Route 1 (Preferred)** | `LISTENHUB_API_KEY` is set (or `~/.config/listenhub/openapi.json` exists) | `scripts/listenhub_voice.py` (SeedAudio 1.5 `listenhub-voice-1.5` up to 360s/pass, up to 6 `--voice` reference voices + cloud word-level ASR) | `scripts/listenhub_image.py` (`seedream-5-5` 3:4 / 4:3 cover) |
| **Route 2 (Host Built-In)** | No `LISTENHUB_API_KEY`, host agent provides built-in TTS / image tools | Generate dialogue clips with host TTS, mix with `scripts/mix_podcast.py` | Generate cover with host image tool |
| **Route 3 (BYO Audio)** | User already supplies a finished `.mp3`/`.wav`/`.m4a` podcast | Skip generation; transcribe via cloud ASR or provide `subtitles[]` directly | Use user image or editorial cover |

To configure Route 1, create a personal key in **ListenHub → API Keys** and export:
```bash
export LISTENHUB_API_KEY="lh_sk_your_key_here"
```

## Step 1: Initialize Project Workspace

```bash
python3 scripts/build_project.py init my-podcast \
  --title "Episode Title" \
  --studio "MY STUDIO" \
  --episode "EP.01" \
  --accent "#ff621f" \
  --hosts "Alex:主讲" "Maya:搭档"
```

This creates `prompts/`, `segments/`, `broll/`, `player/media/`, `player/index.html` (from `assets/studio-player.html`), and `player/podcast_data.json`.

## Step 2: Research & Script the Podcast (5-Minute Sweet Spot)

For a natural 5-minute dual-host episode:
- Structure into **4–5 clear chapters**, ~50–60 seconds each (staying in the 55s sweet spot keeps SeedAudio 1.5 timbre rock-solid and prevents pacing drift; see [references/seedaudio-podcast-guide.md](./references/seedaudio-podcast-guide.md)).
- Target **215–245 Chinese characters** (or **120–145 English words**) per 55-second segment.
- Write conversational spoken dialogue — short turns, natural reactions, real numbers/facts verified via web search when covering live news.
- Every SeedAudio 1.5 prompt must explicitly state `[0.0s:TOTALs]` global dry studio ambience ("室内专业播客近场干声，全程无背景音乐") and sequential `[start:end]` dialogue segments so music is controlled cleanly during mixing.

## Step 3: Generate Audio, Mix to -16 LUFS, & Run ASR Alignment

### Generate segments (Route 1 — SeedAudio 1.5)

```bash
python3 scripts/listenhub_voice.py generate \
  --text-file my-podcast/prompts/part1.txt \
  --voice "reference:https://.../host1_demo.mp3" \
  --voice "reference:https://.../host2_demo.mp3" \
  --duration-hint 56 \
  --format mp3 \
  --out my-podcast/segments/part1.mp3
```

Respect rate limits (~5 `/generate` calls per minute; if a `GET` poll hits 429, recover the finished audio free with `scripts/listenhub_voice.py status <taskId>` instead of re-generating).

### Mix into broadcast master + `chapters.json`

Write `my-podcast/mix_plan.json` (see [references/schema.md](./references/schema.md)) listing speech `seg` items and optional interleaved `demo` audio/video clips, then run:

```bash
python3 scripts/mix_podcast.py \
  --plan my-podcast/mix_plan.json \
  --out my-podcast/player/media/podcast.mp3 \
  --chapters my-podcast/chapters.json
```

`mix_podcast.py` strips dead edge silence, normalizes loudness to **-16 LUFS**, inserts restrained felt-piano transition chords between speech chapters, and emits exact `chapters.json` timestamps.

### Word-level ASR audit & sync

```bash
python3 scripts/listenhub_voice.py transcribe my-podcast/player/media/podcast.mp3 \
  --terms 专有名词1 专有名词2 \
  --out my-podcast/transcript.json

python3 scripts/build_project.py sync my-podcast \
  --chapters my-podcast/chapters.json \
  --transcript my-podcast/transcript.json \
  --speakers my-podcast/speakers.json
```

Inspect `transcript.json` to confirm zero dropped words or early cutoffs, and fix any ASR homophones directly in `player/podcast_data.json`.

## Step 4: Curate Authentic Media B-Roll & Magazine Cover

Visual variety turns a talking-head audio waveform into a documentary-grade video podcast:

1. **Curate real media photos for `brolls[]`:** Fetch high-resolution editorial/public-domain images (e.g., Wikimedia Commons, official press images) matching the exact narrative beats in `subtitles[]`. Always inspect every downloaded image visually before using it — discard low-res, watermarked, or mismatched photos.
2. **Interleave B-roll with spinning vinyl:** Leave 10–25s breathers between B-roll windows so the viewer alternates between authentic historical/news photos (with smooth Ken Burns `zoom-in` / `zoom-out` / `pan-left` / `pan-right` motion and 0.35s crossfades) and the spinning Hi-Fi turntable.
3. **Avoid lower-third clashes:** If a news photo already has a baked-in broadcast chyron at the bottom, leave that b-roll item's `"title": ""` empty so the studio caption bar hides cleanly instead of overlapping.
4. **Add a hero cover image:** Set `player/media/cover.jpg` (square-cropped portrait or artwork) for the spinning vinyl label, and generate a dedicated 3:4 (or 4:3) editorial magazine cover (`my-podcast/cover.jpg`) with `scripts/listenhub_image.py` or a host image tool. Passing `--cover` holds the full-bleed cover during the intro piano swell, crossfades seamlessly into the studio console, and embeds it as the MP4 `attached_pic` thumbnail.

## Step 5: Preview Live & Fast-Export MP4

### Interactive browser preview (HTTP 206 Range scrubbing)

```bash
python3 scripts/serve_studio.py 8789 my-podcast/player
# Open http://127.0.0.1:8789/
# Shortcuts: Space = Play/Pause, T = Dark/Paper Light, V = 4:3 / 3:4, H = Clean HUD
```

### Hardware-accelerated MP4 export (~60s for a 5-min episode)

```bash
# 3:4 vertical (1080x1440 — ideal for WeChat Channels, Xiaohongshu, Shorts/Reels)
python3 scripts/fast_export.py \
  --player-dir my-podcast/player \
  --mode portrait \
  --theme dark \
  --fps 30 \
  --bitrate 6M \
  --cover my-podcast/cover.jpg \
  --intro-cover-sec 1.2 \
  --out my-podcast/episode-3x4.mp4

# 4:3 horizontal (1440x1080 — ideal for Bilibili, YouTube, X)
python3 scripts/fast_export.py \
  --player-dir my-podcast/player \
  --mode landscape \
  --theme dark \
  --cover my-podcast/cover.jpg \
  --out my-podcast/episode-4x3.mp4
```

### Mandatory Pre-Delivery QA

Before delivering the MP4:
1. Run `ffprobe` to verify `h264`, `aac`, `mjpeg` (`attached_pic=1`), duration, and file size.
2. Extract 6 spot-check frames spanning intro cover, spinning vinyl, B-roll photos, demo videos (if any), and outro, tile them into a 3×2 contact sheet, and visually inspect for:
   - zero floating toast notifications or HUD glitches,
   - concentric spinning vinyl with zero edge clipping,
   - crisp B-roll framing with no overlapping lower-third text,
   - readable big subtitles and properly aligned progress bar & timecode.

## Bundled Resources

- `assets/studio-player.html` — Data-driven Swiss Editorial × Hi-Fi Direct-Drive Studio HTML player (3:4 / 4:3, dark / paper light, customizable brand name & accent color, dynamic 1–4 hosts, video demos + photo B-roll).
- `examples/sample-podcast-data.json` — Complete annotated starter configuration.
- [references/schema.md](./references/schema.md) — Exact JSON schemas for `podcast_data.json` and `mix_plan.json`.
- [references/seedaudio-podcast-guide.md](./references/seedaudio-podcast-guide.md) — Crafting natural multi-host SeedAudio 1.5 scripts, pacing formulas, and rate-limit recovery.
- `scripts/check_env.py` — Local dependency & hardware encoder checker.
- `scripts/listenhub_voice.py` — Zero-dependency ListenHub SeedAudio 1.5 + Cloud ASR CLI.
- `scripts/listenhub_image.py` — Zero-dependency ListenHub Seedream 5.5 cover generator CLI.
- `scripts/mix_podcast.py` — Broadcast loudness (-16 LUFS) podcast mixer with felt-piano transitions.
- `scripts/build_project.py` — Workspace initializer & ASR-to-Studio JSON syncer.
- `scripts/serve_studio.py` — HTTP 206 Range-capable local preview server for smooth seeking.
- `scripts/fast_export.py` — Dirty-rect NumPy + `h264_videotoolbox` / `libx264` studio MP4 exporter.
