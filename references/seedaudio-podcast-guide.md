# SeedAudio 1.5 Multi-Host Podcast Scripting Guide

SeedAudio 1.5 (`listenhub-voice-1.5`) generates up to 6 minutes (360s) of continuous multi-speaker audio in one call, but for production 5-minute video podcasts, splitting into **4–5 segments of 50–60 seconds each** produces noticeably tighter pacing, rock-solid speaker timbre, and cleaner chapter transitions.

## 1. Prompt Template (Copy & Adapt)

```text
56秒中文双人播客对话，自然松弛、温和真诚，像两位熟人面对面聊天，不是播音腔。只朗读引号内的对白，不要读出角色名和括号提示。
角色：
- HostA：@音频1，男主播，自然松弛、沉稳真诚的真实聊天男声。
- HostB：@音频2，女搭档，温和清澈、自然接话的真实聊天女声。
参考素材：@音频1 作为 HostA 的参考音色；@音频2 作为 HostB 的参考音色。
[0.0s:56.0s] 室内专业播客近场干声，安静清晰，全程无背景音乐，无额外音效。
[0.0s:10.0s] HostB（温和自然）：“欢迎收听今天的播客……”
[10.0s:26.0s] HostA（沉稳接话）：“对，今天想跟你聊一个挺有意思的事……”
[26.0s:36.0s] HostB（好奇追问）：“具体怎么回事？”
[36.0s:56.0s] HostA（娓娓道来）：“……”
```

## 2. Pacing Math (Avoid Rushing or Cutoff)

- **Natural Chinese chat speed:** ~3.8–4.4 characters per second → **215–245 Chinese characters per 55–58s segment**.
- **Natural English chat speed:** ~2.2–2.6 words per second → **120–145 English words per 55–58s segment**.
- Always pass `--duration-hint <seconds>` matching the `[0.0s:<seconds>s]` timeline header.
- Keep `全程无背景音乐，无额外音效` in the global line so each segment stays pure dry studio vocals; let `mix_podcast.py` add consistent -16 LUFS loudness normalization and warm felt-piano chapter swells.

## 3. Dialogue Craft Rules

- **Write for ears, not eyes:** Spell numbers and abbreviations cleanly if ambiguous in Chinese (e.g., `一点二万亿美元`, `百分之九十九`, `首席执行官`), then format cleanly with numerals (`1.2万亿美元`, `99%`, `CEO`) in `podcast_data.json` subtitles after ASR.
- **Give the co-host real reactions:** Alternate turns every 8–18 seconds with genuine follow-ups, gentle humor, or counter-questions instead of 40-second monologues.
- **Always anchor factual episodes in verified research:** For breaking news or biographies, verify dates, figures, titles, and direct quotes before scripting.

## 4. Handling API Rate Limits Cleanly

ListenHub OpenAPI enforces ~5 `/generate` requests/min and ~20 status polls/min per user:
- Run 2–3 segments at a time (or stagger submissions by 2–3 seconds) to avoid HTTP 429 during polling.
- If a task was already created (`task=<id>` printed to stderr) and polling hits 429, **do not re-submit** — wait 15 seconds and download the completed MP3 free via:
  ```bash
  python3 scripts/listenhub_voice.py status <taskId>
  ```
