# ListenHub Video Podcast

[English](./README.en.md)

给它一个选题、一篇长文、一条突发新闻，或者一段你已经录好的播客音频，就能做成一条能直接发视频号、小红书、B 站、YouTube 的 **高质感视频播客成片**——带瑞士编辑风 × 直驱黑胶演播室界面、真实 44 柱音频 FFT 频谱、主播实时亮灯、大字同步字幕、带电影感推拉镜头的真实媒体照片 B-roll、嵌入式演示视频，以及专属杂志封面。

最重要的是：**既不用傻蹲在屏幕前实时录 5 分钟屏，也不用无头浏览器一帧一帧截 9000 张全屏图等上十分钟。** 内置的 `fast_export.py` 只用浏览器截一次静态底板和字幕小切片，剩下的黑胶旋转、真实频谱、B-roll 缓推镜头和视频演示全在内存里走脏矩形合成，直通 macOS Apple Silicon 硬件编码（`h264_videotoolbox`，Linux/Windows 自动回退 `libx264`）——**一条 5 分钟的 1080×1440 30fps 超清成片，只要 60–80 秒就能直接吐出来（3.6x–5.2x 实时速度）**。

## 实拍成片效果

### 3:4 竖屏播客成片（封面淡入 + 真实媒体照 B-roll + 黑胶交替）

![巴菲特纪念特辑 3:4 竖屏成片 6 格实截](./docs/preview-buffett-grid.jpg)

### 4:3 横屏演播室工作台（暗夜工业橙 / 瑞士纸刊浅色一键切换）

![4:3 横屏演播室工作台预览](./docs/preview-landscape-4x3.png)

## 为什么这套视频播客方案特别顺手

- **3:4 竖屏 + 4:3 横屏双黄金画幅**：竖屏避开视频号/小红书上下 UI 遮挡，横屏适配 B 站/YouTube/X，同一份 `podcast_data.json` 一行命令双版本通吃。
- **60 秒出 5 分钟成片，告别 1x 录屏和逐帧慢渲染**：HTML 截底板保证 100% 原生字体与工业设计质感，NumPy 脏矩形合成 + Apple Silicon 硬件编码在 M 芯片上可飙到 **140–250 fps**。
- **黑胶 × 媒体照片 B-roll × 演示视频无缝混播**：谈话段黑胶顺时针 33⅓ RPM 旋转；讲到关键新闻、人物、场景时自动淡入真实媒体照（带 Ken Burns 缓推/缓拉/平移镜头，下方字幕与主播亮灯全程不断）；做产品/模型评测时还能直接满幅插入真实演示视频。
- **封面一次到位**：支持为片头前 1.2 秒加全屏杂志封面并丝滑淡入工作台，同时把同一张高清封面写入 MP4 `attached_pic`，微信视频号、Finder、社交媒体直接显示封面不黑屏。
- **完全数据驱动、零硬编码**：品牌名、剧集编号、主题强调色（默认工业信号橙 `#ff621f`）、1–4 位主播名和角色全部写在 `podcast_data.json` 里，不用改一行 HTML。
- **三种素材入口都能跑**：
  1. **有 `LISTENHUB_API_KEY`（推荐）**：调用 ListenHub SeedAudio 1.5（`listenhub-voice-1.5`）一次生成自然不播音腔的多人对话，同一把 Key 完成云端词级 ASR 字幕对齐与 Seedream 5.5 封面生成。
  2. **宿主自带语音/生图工具（免配 Key）**：用 Cola 等 Agent 内置能力生成音频与封面，照样走同一套混音与极速视频导出管线。
  3. **自带现成播客音频**：直接放进 `player/media/podcast.mp3`，配好字幕与 B-roll 一分钟出视频。

## 安装与配置

### 1. 安装依赖

需要 Python 3.9+、`ffmpeg` / `ffprobe`，以及本机装有 Chrome 或 Chromium：

```bash
git clone https://github.com/marswaveai/listenhub-video-podcast.git
cd listenhub-video-podcast
pip install Pillow numpy
```

将本仓库放到你的 Agent skills 目录（或建立软链接）即可被 Cola、Claude Code、Codex、Cursor 等遵循 Agent Skills 规范的客户端自动识别。

### 2. 配置 ListenHub API Key（可选）

本仓库不包含任何密钥。如需调用 SeedAudio 1.5、云端 ASR 与 Seedream 5.5：

1. 登录 [ListenHub](https://listenhub.ai/)，在设置页 **API Keys** 创建个人 Key。
2. 在本地终端配置环境变量（切勿提交到仓库）：

```bash
export LISTENHUB_API_KEY="lh_sk_your_personal_key_here"
```

如果本机已配置官方 ListenHub CLI，脚本也会自动读取 `~/.config/listenhub/openapi.json`。执行自检确认本地就绪：

```bash
python3 scripts/check_env.py
```

## 快速上手：从零到一条 5 分钟视频播客

```bash
# 1. 初始化一个播客项目
python3 scripts/build_project.py init my-podcast \
  --title "再见，奥马哈的先知：巴菲特的 96 年" \
  --studio "MY STUDIO" \
  --episode "EP.01" \
  --accent "#ff621f" \
  --hosts "Alex:主讲" "Maya:搭档"

# 2. 用 SeedAudio 1.5 生成分段对话音频（或放入你自己的录音）
python3 scripts/listenhub_voice.py generate \
  --text-file my-podcast/prompts/part1.txt \
  --voice "reference:https://.../host1.mp3" \
  --voice "reference:https://.../host2.mp3" \
  --duration-hint 56 --format mp3 \
  --out my-podcast/segments/part1.mp3

# 3. 自动混音标准化（-16 LUFS + 温暖钢琴章节过渡）并生成 chapters.json
python3 scripts/mix_podcast.py \
  --plan my-podcast/mix_plan.json \
  --out my-podcast/player/media/podcast.mp3 \
  --chapters my-podcast/chapters.json

# 4. 云端词级 ASR 字幕对齐并同步到工作台 JSON
python3 scripts/listenhub_voice.py transcribe my-podcast/player/media/podcast.mp3 \
  --out my-podcast/transcript.json

python3 scripts/build_project.py sync my-podcast \
  --chapters my-podcast/chapters.json \
  --transcript my-podcast/transcript.json

# 5. （可选）浏览器实时交互预览（支持 HTTP 206 任意拖拽进度条）
# 快捷键：Space 播放/暂停 · T 暗夜/纸刊浅色 · V 4:3/3:4 · H 纯净模式
python3 scripts/serve_studio.py 8789 my-podcast/player

# 6. 一分钟硬件直出 3:4 竖屏超清成片（带封面淡入 + B-roll + 真实频谱）
python3 scripts/fast_export.py \
  --player-dir my-podcast/player \
  --mode portrait --theme dark \
  --cover my-podcast/cover.jpg --intro-cover-sec 1.2 \
  --out my-podcast/episode-3x4.mp4
```

想同时出一版 4:3 横屏发 B 站或 YouTube？把 `--mode portrait` 换成 `--mode landscape` 再跑一行即可。

## 仓库结构

```text
listenhub-video-podcast/
├── SKILL.md                             # Agent Skill 指令入口
├── assets/
│   └── studio-player.html               # 数据驱动的直驱黑胶演播室工作台
├── scripts/
│   ├── check_env.py                     # 本地依赖与硬件编码环境自检
│   ├── build_project.py                 # 项目初始化与 ASR -> podcast_data.json 同步
│   ├── listenhub_voice.py               # ListenHub SeedAudio 1.5 + 云端 ASR CLI
│   ├── listenhub_image.py               # ListenHub Seedream 5.5 封面生成 CLI
│   ├── mix_podcast.py                   # -16 LUFS 播客混音器（含章节过渡和弦）
│   ├── serve_studio.py                  # 支持 HTTP 206 Range 拖拽的本地预览服务
│   └── fast_export.py                   # 3x–5x 实时硬件直出 MP4 导出器
├── references/
│   ├── schema.md                        # podcast_data.json 与 mix_plan.json 完整字段说明
│   └── seedaudio-podcast-guide.md       # SeedAudio 1.5 多人播客提示词与节奏指南
├── examples/
│   └── sample-podcast-data.json         # 完整最小示例配置
└── docs/                                # 实拍预览图
```

## License

[MIT](./LICENSE) — MarsWave / ListenHub
