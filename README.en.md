# ListenHub Video Podcast

[中文](./README.md)

Turn any topic, essay, breaking news story, or existing podcast recording into a **publish-ready 3:4 portrait or 4:3 landscape video podcast** — featuring a Swiss-editorial × Hi-Fi direct-drive vinyl console, live 44-bar audio FFT spectrum, dynamic host indicators, crisp synced subtitles, Ken Burns media photo B-roll, embedded video demos, and a magazine cover.

No 5-minute manual screen recording. No 10-minute frame-by-frame headless browser capture. `scripts/fast_export.py` snapshots native HTML/CSS plates and micro-sprites once, computes real FFT spectrum bars from the audio track, and runs a dirty-rect NumPy compositor directly into macOS `h264_videotoolbox` hardware encoding (or `libx264` fallback on Linux/Windows) — exporting a **5-minute 1080×1440 30fps MP4 in ~60–80 seconds (3.6x–5.2x realtime)**.

## Rendered Examples

### 3:4 Vertical Video Podcast (Magazine Cover Intro + Media Photo B-Roll + Spinning Vinyl)

![3:4 Vertical Video Podcast Preview](./docs/preview-buffett-grid.jpg)

### 4:3 Landscape Studio Console (Dark Signal Orange / Swiss Paper Light)

![4:3 Landscape Studio Console Preview](./docs/preview-landscape-4x3.png)

## Highlights

- **Social-Safe 3:4 & 4:3 Aspect Ratios:** 3:4 portrait (1080×1440) avoids top/bottom UI overlays on WeChat Channels, Xiaohongshu, and Shorts/Reels; 4:3 landscape (1440×1080) fits Bilibili, YouTube, and X cleanly.
- **3x–5x Realtime Hardware Export:** Captures pixel-identical Chrome typography and lighting once, then composites vinyl rotation, FFT bars, Ken Burns B-roll, and video streams at **140–250 fps** on Apple Silicon.
- **Vinyl × Media Photo B-Roll × Embedded Video Demos:** Seamlessly alternates between a 33⅓ RPM direct-drive vinyl platter, documentary media photos with smooth Ken Burns motion and 0.35s crossfades (keeping host lighting and subtitles live underneath), and full-bleed embedded demo videos.
- **Cover Built In:** Optionally holds a full-bleed editorial cover over the opening piano swell, crossfades smoothly into the console, and embeds it as the MP4 `attached_pic` thumbnail.
- **100% Data-Driven Branding:** Customize `studioName`, `episodeBadge`, `accentColor` (default industrial orange `#ff621f`), and 1–4 `hosts` entirely in `podcast_data.json`.
- **Three Flexible Routes:** Works with `LISTENHUB_API_KEY` (SeedAudio 1.5 + Cloud ASR + Seedream 5.5), host-agent built-in TTS/image tools (zero API key), or your own pre-recorded podcast audio.

## Installation

### 1. Prerequisites

Python 3.9+, `ffmpeg` / `ffprobe`, and Chrome or Chromium:

```bash
git clone https://github.com/marswaveai/listenhub-video-podcast.git
cd listenhub-video-podcast
pip install Pillow numpy
```

Place or symlink this repository into your Agent skills folder (compatible with Cola, Claude Code, Codex, Cursor, and any Agent Skills client).

### 2. Optional: Configure ListenHub API Key

This repository contains no API keys. To enable SeedAudio 1.5, Cloud ASR, and Seedream 5.5:

```bash
export LISTENHUB_API_KEY="lh_sk_your_personal_key_here"
python3 scripts/check_env.py
```

## Quick Start

```bash
# 1. Initialize workspace
python3 scripts/build_project.py init my-podcast \
  --title "The Oracle of Omaha: 96 Years of Warren Buffett" \
  --studio "MY STUDIO" \
  --episode "EP.01" \
  --accent "#ff621f" \
  --hosts "Alex:Host" "Maya:Co-host"

# 2. Generate multi-host segments via SeedAudio 1.5 (or drop in your own audio)
python3 scripts/listenhub_voice.py generate \
  --text-file my-podcast/prompts/part1.txt \
  --voice "reference:https://.../host1.mp3" \
  --voice "reference:https://.../host2.mp3" \
  --duration-hint 56 --format mp3 \
  --out my-podcast/segments/part1.mp3

# 3. Mix to -16 LUFS broadcast standard with felt-piano transitions
python3 scripts/mix_podcast.py \
  --plan my-podcast/mix_plan.json \
  --out my-podcast/player/media/podcast.mp3 \
  --chapters my-podcast/chapters.json

# 4. Run word-level ASR & sync player/podcast_data.json
python3 scripts/listenhub_voice.py transcribe my-podcast/player/media/podcast.mp3 \
  --out my-podcast/transcript.json

python3 scripts/build_project.py sync my-podcast \
  --chapters my-podcast/chapters.json \
  --transcript my-podcast/transcript.json

# 5. Live interactive browser preview (HTTP 206 Range scrubbing)
python3 scripts/serve_studio.py 8789 my-podcast/player

# 6. Fast-export 3:4 portrait MP4 (~60s for a 5-min episode)
python3 scripts/fast_export.py \
  --player-dir my-podcast/player \
  --mode portrait --theme dark \
  --cover my-podcast/cover.jpg --intro-cover-sec 1.2 \
  --out my-podcast/episode-3x4.mp4
```

Switch `--mode portrait` to `--mode landscape` (or `--theme light`) for 4:3 horizontal / Swiss paper-light exports.

## License

[MIT](./LICENSE) — MarsWave / ListenHub
