# Data Schemas (`podcast_data.json` & `mix_plan.json`)

## 1. `player/podcast_data.json`

Everything rendered by `assets/studio-player.html` and `scripts/fast_export.py` is driven by `podcast_data.json`. No HTML editing is required when creating a new episode or brand theme.

```json
{
  "studioName": "LISTENHUB STUDIO",
  "consoleLabel": "SEEDAUDIO 1.5 CONSOLE",
  "episodeBadge": "EP.01",
  "date": "2026.12.02",
  "tagline": "5 MIN SPECIAL",
  "accentColor": "#ff621f",
  "accentColorLight": "#e84a0c",
  "title": "Episode Headline",
  "subtitle": "Host A × Host B · Short description",
  "chassisFooter": "HOST A × HOST B · 05:00",
  "cover": "media/cover.jpg",
  "audio": "media/podcast.mp3",
  "duration": 285.49,
  "introText": "Shown on the subtitle card during the opening music swell.",
  "outroSpeaker": "LISTENHUB STUDIO",
  "outroText": "Shown during the closing chord.",
  "hosts": [
    { "id": "host1", "name": "ALEX", "role": "主讲" },
    { "id": "host2", "name": "MAYA", "role": "搭档" }
  ],
  "chapters": [
    {
      "kind": "seg",
      "key": "part1",
      "title": "Opening Chapter",
      "start": 1.9,
      "end": 57.4,
      "mmss": "00:02"
    },
    {
      "kind": "demo",
      "key": "demo1",
      "title": "Embedded Video Demo",
      "start": 58.0,
      "end": 68.5,
      "mmss": "00:58",
      "badge": "LIVE DEMO 01",
      "headline": "Feature Clip",
      "sub": "One-line takeaway",
      "video": "media/demo1.mp4"
    }
  ],
  "brolls": [
    {
      "key": "br1",
      "start": 4.2,
      "end": 20.5,
      "image": "media/broll_01.jpg",
      "tag": "● ARCHIVE B-ROLL",
      "caption": "2026.12.01 · PRESS PHOTO",
      "title": "Lower-third caption (leave empty string to hide bottom bar)",
      "motion": "zoom-in",
      "focusY": 0.42
    }
  ],
  "subtitles": [
    { "start": 2.0, "end": 4.2, "speaker": "host2", "text": "Welcome back." }
  ]
}
```

### Field Notes

- **`hosts`**: 1–4 speakers. Each `id` matches `subtitles[].speaker`. When that host speaks, their tag illuminates in `accentColor` and the subtitle kicker displays `NAME · ROLE`.
- **`chapters[].kind`**:
  - `"seg"` — Regular host conversation. Shows the spinning turntable (unless a `brolls[]` window is active).
  - `"demo"` — Interleaved real audio or video demonstration. If `"video"` points to an MP4 under `player/`, the chassis fills edge-to-edge with that video synced to master time. If `"video"` is omitted or `null`, the vinyl keeps spinning with a translucent `● REAL AUDIO DEMO` stamp overlay.
- **`brolls[]`**: Media photo windows played inside the studio monitor chassis during `"seg"` talk segments. Unlike video demos, B-roll **preserves live host lighting and real-time subtitles** underneath.
  - `motion`: `"zoom-in"` (default), `"zoom-out"`, `"pan-left"`, or `"pan-right"`.
  - `focusY`: Vertical crop anchor (`0.0` = top, `0.5` = center; `0.35–0.42` works best for portraits so heads are never clipped).
  - `title`: Set to `""` when the source image already has lower-third broadcast text.
- **`accentColor` / `accentColorLight`**: Any 6-digit hex color (default industrial signal orange `#ff621f` / `#e84a0c`). Both the HTML console and the NumPy spectrum + progress bar adapt automatically.

---

## 2. `mix_plan.json` (for `scripts/mix_podcast.py`)

```json
{
  "introPad": 1.9,
  "interGap": 1.0,
  "outroPad": 3.0,
  "chords": true,
  "items": [
    {
      "kind": "seg",
      "key": "part1",
      "title": "Chapter 1",
      "audio": "segments/part1.mp3"
    },
    {
      "kind": "demo",
      "key": "demo1",
      "title": "Video Demo 01",
      "audio": "player/media/demo1.mp4",
      "clipStart": 0.0,
      "clipEnd": 10.5,
      "badge": "DEMO 01",
      "headline": "Demo Title",
      "sub": "Short caption",
      "video": "media/demo1.mp4"
    }
  ]
}
```

All paths inside `mix_plan.json` resolve relative to the directory containing `mix_plan.json`.
