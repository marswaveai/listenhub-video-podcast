#!/usr/bin/env python3
"""
ListenHub Video Podcast — Ultra-Fast Studio MP4 Exporter.

Turns any ListenHub Studio podcast workspace (`index.html` + `podcast_data.json` +
audio + optional media B-roll photos / video demo clips / magazine cover) into a
broadcast-sharp 3:4 portrait (1080x1440) or 4:3 landscape (1440x1080) MP4 at
3x–5x realtime speed — no 5-minute manual screen recording and no slow frame-by-frame
headless browser screenshots.

How it works:
  1. Launches headless Chrome ONCE (~10–18s) to capture pixel-identical HTML/CSS
     plates & micro-sprites (stage plate, transparent vinyl disc, tonearm, dynamic
     host tags, chapter headers, monitor HUD overlays, and unique subtitle cards).
  2. Computes a real 44-bar logarithmic FFT spectrum from the podcast audio via NumPy.
  3. Pre-composites 90 clockwise-rotated vinyl frames onto the turntable chassis,
     renders smooth Ken Burns motion for media B-roll photos with 0.35s crossfades,
     and streams embedded video demo clips directly via FFmpeg.
  4. Pipes a dirty-rect NumPy compositor directly into macOS `h264_videotoolbox`
     hardware encoding (or `libx264` software fallback on Linux/Windows) and embeds
     the cover as both an optional intro crossfade and MP4 `attached_pic`.

Usage:
  python3 fast_export.py \\
    --player-dir my-podcast/player \\
    --mode portrait --theme dark \\
    --cover my-podcast/cover.jpg \\
    --out my-podcast/episode-3x4.mp4
"""
from __future__ import annotations

import argparse
import base64
import functools
import http.server
import io
import json
import math
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageDraw, ImageFont


CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
    shutil.which("chromium-browser") or "",
]

MONO_FONTS = [
    "/System/Library/Fonts/SFNSMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/Monaco.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]


def find_chrome() -> str:
    for p in CHROME_CANDIDATES:
        if p and os.path.exists(p):
            return p
    raise FileNotFoundError("Chrome/Chromium not found. Install Google Chrome or Chromium.")


def load_mono_font(size: int) -> ImageFont.ImageFont:
    for p in MONO_FONTS:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def detect_video_encoder(bitrate: str) -> list[str]:
    """Use Apple Silicon/macOS h264_videotoolbox when available; fall back to fast libx264."""
    try:
        out = subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"], text=True, stderr=subprocess.DEVNULL)
        if "h264_videotoolbox" in out:
            return ["-c:v", "h264_videotoolbox", "-b:v", bitrate, "-maxrate", "10M", "-profile:v", "high"]
    except Exception:
        pass
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-profile:v", "high"]


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path.split("?")[0].endswith((".mp3", ".mp4", ".wav", ".m4a")):
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()

    def copyfile(self, source, outputfile):
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError):
            pass


def start_temp_server(directory: Path) -> tuple[http.server.ThreadingHTTPServer, int]:
    port = find_free_port()
    handler = functools.partial(QuietHandler, directory=str(directory))
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, port


class CDPClient:
    def __init__(self, ws_url: str):
        u = urlparse(ws_url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {u.path} HTTP/1.1\r\n"
            f"Host: {u.hostname}:{u.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        self._id = 0

    def _send(self, obj: dict):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(n.to_bytes(2, "big"))
        else:
            header.append(0x80 | 127)
            header.extend(n.to_bytes(8, "big"))
        header.extend(mask)
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("WebSocket closed")
            out.extend(chunk)
        return bytes(out)

    def _recv(self) -> dict:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = int.from_bytes(self._recv_exact(2), "big")
            elif length == 127:
                length = int.from_bytes(self._recv_exact(8), "big")
            payload = self._recv_exact(length)
            if opcode == 1:
                return json.loads(payload.decode())
            if opcode == 9:
                mask = os.urandom(4)
                hdr = bytearray([0x8A, 0x80 | len(payload)]) + mask
                self.sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def call(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        cid = self._id
        self._send({"id": cid, "method": method, "params": params or {}})
        while True:
            msg = self._recv()
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error on {method}: {msg['error']}")
                return msg.get("result", {})

    def eval_js(self, expr: str):
        res = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def screenshot_png(self, clip: dict | None = None) -> Image.Image:
        params: dict = {"format": "png", "captureBeyondViewport": False}
        if clip:
            params["clip"] = {
                "x": clip["x"],
                "y": clip["y"],
                "width": clip["w"],
                "height": clip["h"],
                "scale": 1,
            }
        data_b64 = self.call("Page.captureScreenshot", params)["data"]
        return Image.open(io.BytesIO(base64.b64decode(data_b64)))

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def fmt_mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def alpha_composite_np(dst_rgb: np.ndarray, src_rgba: np.ndarray) -> np.ndarray:
    a = src_rgba[:, :, 3:4].astype(np.uint16)
    inv = 255 - a
    return ((src_rgba[:, :, :3].astype(np.uint16) * a + dst_rgb.astype(np.uint16) * inv + 127) // 255).astype(np.uint8)


def paste_rgba_into(canvas: np.ndarray, rgba: np.ndarray, x: int, y: int):
    h, w = rgba.shape[:2]
    ch, cw = canvas.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(cw, x + w), min(ch, y + h)
    if x2 <= x1 or y2 <= y1:
        return
    sx1, sy1 = x1 - x, y1 - y
    canvas[y1:y2, x1:x2] = alpha_composite_np(canvas[y1:y2, x1:x2], rgba[sy1 : sy1 + (y2 - y1), sx1 : sx1 + (x2 - x1)])


def paste_rgb_into(canvas: np.ndarray, rgb: np.ndarray, x: int, y: int):
    h, w = rgb.shape[:2]
    ch, cw = canvas.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(cw, x + w), min(ch, y + h)
    if x2 <= x1 or y2 <= y1:
        return
    sx1, sy1 = x1 - x, y1 - y
    canvas[y1:y2, x1:x2] = rgb[sy1 : sy1 + (y2 - y1), sx1 : sx1 + (x2 - x1)]


def parse_css_rgb(css_color: str, fallback=(148, 148, 160)) -> tuple[int, int, int]:
    s = (css_color or "").strip()
    if s.startswith("rgb"):
        nums = [int(float(x.strip())) for x in s[s.find("(") + 1 : s.find(")")].split(",")[:3]]
        return (nums[0], nums[1], nums[2])
    if s.startswith("#") and len(s) == 7:
        return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
    return fallback


def compute_real_spectrum(audio_path: Path, duration: float, fps: int, n_bars: int = 44) -> np.ndarray:
    sr = 22050
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(audio_path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "pipe:1"]
    )
    samples = np.frombuffer(raw, dtype=np.float32)
    total_frames = int(math.ceil(duration * fps))
    fft_size = 1024
    window = np.hanning(fft_size).astype(np.float32)

    f_starts = np.geomspace(2.0, 185.0, n_bars + 1)
    bins = [(int(round(f_starts[i])), max(int(round(f_starts[i])) + 1, min(fft_size // 2, int(round(f_starts[i + 1]))))) for i in range(n_bars)]

    out = np.zeros((total_frames, n_bars), dtype=np.float32)
    n_samples = len(samples)
    for f in range(total_frames):
        center = int((f + 0.5) * sr / fps)
        start = max(0, min(n_samples - fft_size, center - fft_size // 2))
        chunk = samples[start : start + fft_size]
        if len(chunk) < fft_size:
            chunk = np.pad(chunk, (0, fft_size - len(chunk)))
        mag = np.abs(np.fft.rfft(chunk * window))
        for b_idx, (b0, b1) in enumerate(bins):
            out[f, b_idx] = float(np.mean(mag[b0:b1]))

    out = np.log1p(out * 6.5)
    p97 = float(np.percentile(out, 97)) if out.size else 1.0
    out = np.clip(out / max(1e-6, p97), 0.0, 1.0)

    smoothed = np.zeros_like(out)
    prev = np.full(n_bars, 0.14, dtype=np.float32)
    for f in range(total_frames):
        cur = 0.13 + 0.87 * out[f]
        prev = np.where(cur > prev, prev * 0.42 + cur * 0.58, prev * 0.76 + cur * 0.24)
        smoothed[f] = prev
    return np.clip(smoothed, 0.12, 1.0)


def get_hosts_meta(data: dict) -> tuple[list[dict], dict[str, dict], str]:
    hosts = data.get("hosts") or [
        {"id": "host1", "name": "HOST A", "role": "主讲"},
        {"id": "host2", "name": "HOST B", "role": "搭档"},
    ]
    hmap = {h["id"]: h for h in hosts}
    joined = " × ".join(h["name"] for h in hosts)
    return hosts, hmap, joined


def host_speaker_label(speaker_id: str, hmap: dict[str, dict], fallback_host: dict) -> str:
    hm = hmap.get(speaker_id, fallback_host)
    return f"{hm['name']} · {hm['role']}" if hm.get("role") else hm["name"]


def build_subtitle_cards(data: dict) -> list[dict]:
    hosts, hmap, joined = get_hosts_meta(data)
    studio_name = data.get("studioName") or "LISTENHUB STUDIO"
    intro_text = data.get("introText") or data.get("subtitle") or data.get("title") or ""
    outro_text = data.get("outroText") or "Thanks for listening."
    outro_speaker = data.get("outroSpeaker") or studio_name

    cards: list[dict] = []
    seen: dict[tuple[str, str, str], int] = {}

    def reg(speaker: str, mode_tag: str, text: str) -> int:
        k = (speaker, mode_tag, text)
        if k not in seen:
            seen[k] = len(cards)
            cards.append({"speaker": speaker, "mode": mode_tag, "text": text})
        return seen[k]

    reg(joined, "INTRO", intro_text)
    reg(outro_speaker, "OUTRO", outro_text)
    for ch in data.get("chapters") or []:
        if ch.get("kind") == "demo":
            mode_tag = "VIDEO MONITOR" if ch.get("video") else "AUDIO DEMO"
            speaker = ch.get("badge") or ("LIVE DEMO" if ch.get("video") else "REAL AUDIO DEMO")
            sub_part = f" — {ch['sub']}" if ch.get("sub") else ""
            reg(speaker, mode_tag, f"{ch.get('headline') or ch['title']}{sub_part}")
    for sub in data.get("subtitles") or []:
        reg(host_speaker_label(sub["speaker"], hmap, hosts[0]), "ON AIR", sub["text"])
    return cards


def capture_html_assets(
    player_dir: Path,
    data: dict,
    cards: list[dict],
    mode: str,
    theme: str,
    width: int,
    height: int,
) -> dict:
    httpd, http_port = start_temp_server(player_dir)
    cdp_port = find_free_port()
    chrome_bin = find_chrome()
    q_portrait = "1" if mode == "portrait" else "0"
    url = f"http://127.0.0.1:{http_port}/index.html?portrait={q_portrait}&theme={theme}&clean=1"

    proc = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu-sandbox",
            f"--remote-debugging-port={cdp_port}",
            f"--window-size={width},{height}",
            "--hide-scrollbars",
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        ws_url = None
        for _ in range(60):
            try:
                pages = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=1).read().decode())
                for p in pages:
                    if p.get("type") == "page":
                        ws_url = p["webSocketDebuggerUrl"]
                        break
                if ws_url:
                    break
            except Exception:
                time.sleep(0.1)
        if not ws_url:
            raise RuntimeError("Failed to connect to headless Chrome CDP")

        cdp = CDPClient(ws_url)
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
        )

        for _ in range(80):
            ready = cdp.eval_js(
                "Boolean(window.__PODCAST__ && document.fonts && document.fonts.status === 'loaded' && document.querySelectorAll('.imm-spec-bar').length === 44)"
            )
            if ready:
                break
            time.sleep(0.1)
        time.sleep(0.25)

        extra_css = """
          * { transition: none !important; animation: none !important; }
          .hint-toast { display: none !important; opacity: 0 !important; }
          .imm-controls-row { display: none !important; }
          body.portrait .imm-shell { padding: 26px 26px 24px !important; gap: 18px !important; }
          body.portrait .imm-topbar { padding-bottom: 14px !important; }
          body.portrait .imm-brand { font-size: 0.92rem !important; }
          body.portrait .imm-main { gap: 20px !important; }
          body.portrait .turntable-chassis,
          body.portrait .turntable-chassis.video-demo-on {
            width: 100% !important; height: 578px !important;
            max-height: none !important; aspect-ratio: auto !important;
          }
          body.portrait .imm-platter-ring {
            width: 486px !important; height: 486px !important;
            transform: translate(-11%, 0%) !important;
          }
          body.portrait .imm-vinyl { transform: rotate(0deg) !important; box-shadow: none !important; }
          body.portrait .imm-tonearm-assembly { right: 12% !important; top: 7% !important; height: 78% !important; }
          body.portrait .imm-editorial-col { gap: 18px !important; }
          body.portrait .imm-ep-header { gap: 10px !important; }
          body.portrait .eyebrow-badge, body.portrait .host-tag { font-size: 0.86rem !important; padding: 4px 11px !important; }
          body.portrait .imm-ep-title { font-size: 2.02rem !important; line-height: 1.32 !important; }
          body.portrait .imm-spectrum-panel { padding: 16px 20px 18px !important; }
          body.portrait .imm-spectrum-head { margin-bottom: 12px !important; }
          body.portrait .imm-spectrum-head .mono-meta, body.portrait .imm-now-chapter { font-size: 0.86rem !important; }
          body.portrait .imm-spectrum { height: 54px !important; gap: 4px !important; }
          body.portrait .subtitle-panel { padding: 28px 32px !important; gap: 16px !important; border-left-width: 4px !important; }
          body.portrait .sub-kicker { font-size: 0.96rem !important; }
          body.portrait .sub-main-text { font-size: 2.28rem !important; line-height: 1.48 !important; }
          body.portrait .imm-transport { padding-top: 14px !important; }
          body.portrait .imm-time-cur, body.portrait .imm-time-tot { font-size: 0.9rem !important; min-width: 54px !important; }
          body.portrait .monitor-head-bar { padding: 14px 18px !important; }
          body.portrait .monitor-rec-tag, body.portrait .monitor-head-caption { font-size: 0.84rem !important; }
          body.portrait .monitor-foot-bar { padding: 14px 18px 12px !important; }
          body.portrait .monitor-foot-title { font-size: 1.04rem !important; }
        """
        cdp.eval_js(
            f"""(() => {{
              window.__HOLD_PREVIEW__ = true;
              document.documentElement.setAttribute('data-theme', {json.dumps(theme)});
              document.body.classList.add('is-playing', 'clean-record');
              const st = document.createElement('style');
              st.id = 'fastExportStyle';
              st.textContent = {json.dumps(extra_css)};
              document.head.appendChild(st);
              window.__PODCAST__.previewAt(2.5, true);
              document.getElementById('immTonearm').style.setProperty('--arm-angle', '28deg');
            }})()"""
        )
        time.sleep(0.15)

        layout = cdp.eval_js(
            """(() => {
              const r = (el) => {
                const b = el.getBoundingClientRect();
                return { x: Math.round(b.left), y: Math.round(b.top), w: Math.round(b.width), h: Math.round(b.height) };
              };
              const bars = Array.from(document.querySelectorAll('.imm-spec-bar')).map(r);
              const curEl = document.getElementById('immCurTime');
              const curStyle = getComputedStyle(curEl);
              const rootStyle = getComputedStyle(document.documentElement);
              return {
                chassis: r(document.getElementById('turntableChassis')),
                vinyl: r(document.getElementById('immVinylTrigger')),
                tonearm: r(document.getElementById('immTonearm')),
                hosts: r(document.querySelector('.hosts-switch')),
                specHead: r(document.querySelector('.imm-spectrum-head')),
                specPanel: r(document.querySelector('.imm-spectrum')),
                specBars: bars,
                subtitle: r(document.getElementById('subtitlePanel')),
                chaptersPanel: r(document.querySelector('.imm-chapters-panel')),
                track: r(document.getElementById('immProgressTrack')),
                trackBg: r(document.querySelector('.imm-progress-bg')),
                curTime: r(curEl),
                curTimeFontSize: parseFloat(curStyle.fontSize) || 14,
                curTimeColor: curStyle.color,
                volt: rootStyle.getPropertyValue('--volt').trim() || '#ff621f',
              };
            })()"""
        )

        # 1. Base stage plate
        cdp.eval_js(
            """(() => {
              document.getElementById('immVinylTrigger').style.visibility = 'hidden';
              document.getElementById('immTonearm').style.visibility = 'hidden';
              document.querySelectorAll('.imm-spec-bar').forEach(b => b.style.visibility = 'hidden');
              document.getElementById('immProgressFill').style.visibility = 'hidden';
              document.getElementById('immProgressKnob').style.visibility = 'hidden';
              document.getElementById('immCurTime').style.visibility = 'hidden';
            })()"""
        )
        base_np = np.array(cdp.screenshot_png().convert("RGB"), dtype=np.uint8)

        cdp.eval_js(
            """(() => {
              document.getElementById('immVinylTrigger').style.visibility = '';
              document.getElementById('immTonearm').style.visibility = '';
              document.querySelectorAll('.imm-spec-bar').forEach(b => b.style.visibility = '');
              document.getElementById('immProgressFill').style.visibility = '';
              document.getElementById('immProgressKnob').style.visibility = '';
              document.getElementById('immCurTime').style.visibility = '';
            })()"""
        )

        # 2. Dynamic host highlight sprites (idle + 1 per host)
        hosts, _, _ = get_hosts_meta(data)
        hosts_box = layout["hosts"]
        hosts_imgs: dict[str, np.ndarray] = {}
        for active_id in ["idle"] + [h["id"] for h in hosts]:
            cdp.eval_js(
                f"""(() => {{
                  document.querySelectorAll('.host-tag').forEach(el => {{
                    el.classList.toggle('active', el.id === {json.dumps('tag-' + active_id)});
                  }});
                }})()"""
            )
            hosts_imgs[active_id] = np.array(cdp.screenshot_png(hosts_box).convert("RGB"), dtype=np.uint8)

        # 3. Chapter headers (+ chapter list for landscape)
        spec_head_box = layout["specHead"]
        chapters_box = layout["chaptersPanel"]
        chapters_head_imgs = []
        chapters_list_imgs = []
        for ch in data.get("chapters") or []:
            cdp.eval_js(f"window.__PODCAST__.previewAt({ch['start'] + 0.35:.3f}, true);")
            chapters_head_imgs.append(np.array(cdp.screenshot_png(spec_head_box).convert("RGB"), dtype=np.uint8))
            if mode == "landscape" and chapters_box["w"] > 10 and chapters_box["h"] > 10:
                chapters_list_imgs.append(np.array(cdp.screenshot_png(chapters_box).convert("RGB"), dtype=np.uint8))

        # 4. Unique subtitle cards
        sub_box = layout["subtitle"]
        sub_imgs = []
        for card in cards:
            cdp.eval_js(
                f"""(() => {{
                  document.getElementById('subSpeakerLabel').textContent = {json.dumps(card['speaker'])};
                  document.getElementById('subModeTag').textContent = {json.dumps(card['mode'])};
                  document.getElementById('subMainText').textContent = {json.dumps(card['text'])};
                }})()"""
            )
            sub_imgs.append(np.array(cdp.screenshot_png(sub_box).convert("RGB"), dtype=np.uint8))

        # 5. Isolated transparent sprites (use visibility:hidden — never display:none — so coordinates never shift!)
        cdp.call("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
        cdp.eval_js(
            """(() => {
              const s = document.createElement('style');
              s.id = 'isoSpriteStyle';
              s.textContent = `
                html, body, .viewport, .stage { background: transparent !important; border: none !important; box-shadow: none !important; }
                .imm-ambient, .grain-overlay, .imm-topbar, .imm-editorial-col, .imm-transport,
                .turntable-badge-tl, .turntable-badge-bl, .turntable-lamp, .reg-mark,
                .imm-strobe-rim { visibility: hidden !important; }
                .turntable-chassis { background: transparent !important; border-color: transparent !important; box-shadow: none !important; }
                .imm-platter-ring { background: transparent !important; border-color: transparent !important; box-shadow: none !important; }
                .imm-platter-ring::before { display: none !important; }
              `;
              document.head.appendChild(s);
              window.__PODCAST__.previewAt(2.5, true);
              document.getElementById('immTonearm').style.setProperty('--arm-angle', '28deg');
            })()"""
        )

        # 5a. Vinyl disc RGBA with antialiased circular mask
        cdp.eval_js(
            """(() => {
              document.getElementById('immVinylTrigger').style.visibility = 'visible';
              document.getElementById('immTonearm').style.visibility = 'hidden';
            })()"""
        )
        vinyl_rgba = cdp.screenshot_png(layout["vinyl"]).convert("RGBA")
        vw, vh = vinyl_rgba.size
        yy, xx = np.ogrid[:vh, :vw]
        rad = min(vw, vh) / 2.0 - 1.5
        dist = np.sqrt((xx - (vw - 1) / 2.0) ** 2 + (yy - (vh - 1) / 2.0) ** 2)
        cmask = np.clip((rad - dist) * 1.5 + 0.5, 0.0, 1.0)
        v_arr = np.array(vinyl_rgba, dtype=np.uint8)
        v_arr[:, :, 3] = (v_arr[:, :, 3].astype(np.float32) * cmask).astype(np.uint8)
        vinyl_rgba = Image.fromarray(v_arr, mode="RGBA")

        # 5b. Tonearm RGBA
        cdp.eval_js(
            """(() => {
              document.getElementById('immVinylTrigger').style.visibility = 'hidden';
              document.getElementById('immTonearm').style.visibility = 'visible';
            })()"""
        )
        tonearm_chassis_rgba = np.array(cdp.screenshot_png(layout["chassis"]).convert("RGBA"), dtype=np.uint8)

        # 5c. Audio-only demo stamps
        cdp.eval_js(
            """(() => {
              document.getElementById('immVinylTrigger').style.visibility = 'hidden';
              document.getElementById('immTonearm').style.visibility = 'hidden';
            })()"""
        )
        audio_stamp_overlays: dict[str, np.ndarray] = {}
        for ch in data.get("chapters") or []:
            if ch.get("kind") == "demo" and not ch.get("video"):
                cdp.eval_js(f"window.__PODCAST__.previewAt({ch['start'] + 0.5:.3f}, true);")
                audio_stamp_overlays[ch["key"]] = np.array(
                    cdp.screenshot_png(layout["chassis"]).convert("RGBA"), dtype=np.uint8
                )

        # 5d. Video demo & B-roll monitor HUD overlays
        cdp.eval_js(
            """(() => {
              const s = document.createElement('style');
              s.textContent = `
                .studio-monitor { background: transparent !important; }
                .monitor-frame, .demo-video, .broll-img { background: transparent !important; visibility: hidden !important; }
                .monitor-bar-fill { width: 0% !important; }
                .monitor-foot-time { visibility: hidden !important; }
              `;
              document.head.appendChild(s);
            })()"""
        )
        video_overlays: dict[str, np.ndarray] = {}
        video_bar_box = None

        def grab_bar_box():
            return cdp.eval_js(
                """(() => {
                  const cb = document.getElementById('turntableChassis').getBoundingClientRect();
                  const mb = document.querySelector('.monitor-bar').getBoundingClientRect();
                  return {
                    x: Math.round(mb.left - cb.left),
                    y: Math.round(mb.top - cb.top),
                    w: Math.round(mb.width),
                    h: Math.max(3, Math.round(mb.height)),
                  };
                })()"""
            )

        for ch in data.get("chapters") or []:
            if ch.get("kind") == "demo" and ch.get("video"):
                cdp.eval_js(f"window.__PODCAST__.previewAt({ch['start'] + 0.5:.3f}, true);")
                video_overlays[ch["key"]] = np.array(
                    cdp.screenshot_png(layout["chassis"]).convert("RGBA"), dtype=np.uint8
                )
                if video_bar_box is None:
                    video_bar_box = grab_bar_box()

        broll_overlays: dict[str, np.ndarray] = {}
        for idx, br in enumerate(data.get("brolls") or []):
            bkey = br.get("key") or f"broll_{idx}"
            title_txt = (br.get("title") or "").strip()
            cdp.eval_js(
                f"""(() => {{
                  document.getElementById('turntableChassis').classList.add('video-demo-on');
                  const tag = document.getElementById('monitorTag');
                  const cap = document.getElementById('tvCaption');
                  const ft = document.getElementById('monitorFootTitle');
                  const fr = document.getElementById('monitorFootRow');
                  if (tag) tag.textContent = {json.dumps(br.get('tag') or '● ARCHIVE B-ROLL')};
                  if (cap) cap.textContent = {json.dumps(br.get('caption') or '')};
                  if (ft) ft.textContent = {json.dumps(title_txt)};
                  if (fr) fr.style.display = {json.dumps('' if title_txt else 'none')};
                }})()"""
            )
            broll_overlays[bkey] = np.array(
                cdp.screenshot_png(layout["chassis"]).convert("RGBA"), dtype=np.uint8
            )
            if video_bar_box is None:
                video_bar_box = grab_bar_box()

        cdp.close()

        return {
            "layout": layout,
            "base_np": base_np,
            "vinyl_rgba": vinyl_rgba,
            "tonearm_chassis_rgba": tonearm_chassis_rgba,
            "hosts_imgs": hosts_imgs,
            "chapters_head_imgs": chapters_head_imgs,
            "chapters_list_imgs": chapters_list_imgs,
            "sub_imgs": sub_imgs,
            "audio_stamp_overlays": audio_stamp_overlays,
            "video_overlays": video_overlays,
            "broll_overlays": broll_overlays,
            "video_bar_box": video_bar_box,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        httpd.shutdown()


def prebuild_vinyl_chassis_frames(
    base_np: np.ndarray,
    chassis_box: dict,
    vinyl_box: dict,
    vinyl_rgba: Image.Image,
    tonearm_chassis_rgba: np.ndarray,
    steps: int = 90,
) -> list[np.ndarray]:
    cx, cy, cw, ch = chassis_box["x"], chassis_box["y"], chassis_box["w"], chassis_box["h"]
    vx_rel, vy_rel = vinyl_box["x"] - cx, vinyl_box["y"] - cy
    base_chassis = base_np[cy : cy + ch, cx : cx + cw]
    ta_a = tonearm_chassis_rgba[:, :, 3:4].astype(np.uint16)
    ta_inv = 255 - ta_a
    ta_rgb_mul = tonearm_chassis_rgba[:, :, :3].astype(np.uint16) * ta_a

    frames: list[np.ndarray] = []
    for i in range(steps):
        rot = vinyl_rgba.rotate(-(i * 360.0 / steps), resample=Image.Resampling.BICUBIC, expand=False)
        frame = base_chassis.copy()
        paste_rgba_into(frame, np.array(rot, dtype=np.uint8), vx_rel, vy_rel)
        frame = ((ta_rgb_mul + frame.astype(np.uint16) * ta_inv + 127) // 255).astype(np.uint8)
        frames.append(frame)
    return frames


def prebuild_timecode_sprites(
    base_np: np.ndarray,
    cur_box: dict,
    font_size: float,
    color_rgb: tuple[int, int, int],
    max_sec: int,
) -> list[np.ndarray]:
    bx, by, bw, bh = cur_box["x"], cur_box["y"], cur_box["w"], cur_box["h"]
    bg_patch = Image.fromarray(base_np[by : by + bh, bx : bx + bw])
    font = load_mono_font(max(11, int(round(font_size))))
    sprites: list[np.ndarray] = []
    for s in range(max_sec + 2):
        im = bg_patch.copy()
        draw = ImageDraw.Draw(im)
        txt = fmt_mmss(s)
        tb = draw.textbbox((0, 0), txt, font=font)
        ty = max(0, (bh - (tb[3] - tb[1])) // 2 - tb[1])
        draw.text((0, ty), txt, fill=color_rgb, font=font)
        sprites.append(np.array(im, dtype=np.uint8))
    return sprites


def render_ken_burns_frame(
    img_pil: Image.Image,
    target_w: int,
    target_h: int,
    progress: float,
    motion: str = "zoom-in",
    focus_y: float = 0.42,
) -> np.ndarray:
    sw, sh = img_pil.size
    target_ratio = target_w / target_h
    if (sw / sh) > target_ratio:
        base_h = float(sh)
        base_w = base_h * target_ratio
    else:
        base_w = float(sw)
        base_h = base_w / target_ratio

    p = max(0.0, min(1.0, progress))
    pe = p * p * (3.0 - 2.0 * p)
    if motion == "zoom-out":
        scale, pan_x = 1.12 - 0.10 * pe, 0.0
    elif motion == "pan-right":
        scale, pan_x = 1.10, -0.04 + 0.08 * pe
    elif motion == "pan-left":
        scale, pan_x = 1.10, 0.04 - 0.08 * pe
    else:
        scale, pan_x = 1.02 + 0.10 * pe, 0.0

    crop_w, crop_h = base_w / scale, base_h / scale
    x1 = max(0.0, min(sw - crop_w, sw * (0.5 + pan_x) - crop_w / 2.0))
    y1 = max(0.0, min(sh - crop_h, sh * focus_y - crop_h / 2.0))
    return np.array(img_pil.crop((x1, y1, x1 + crop_w, y1 + crop_h)).resize((target_w, target_h), Image.Resampling.BILINEAR), dtype=np.uint8)


class VideoStreamReader:
    def __init__(self, video_path: Path, target_w: int, target_h: int, fps: int):
        self.w, self.h = target_w, target_h
        self.frame_bytes = target_w * target_h * 3
        self.last_frame: np.ndarray | None = None
        vf = f"fps={fps},scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}"
        self.proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", str(video_path), "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    def read_frame(self) -> np.ndarray | None:
        assert self.proc.stdout is not None
        buf = self.proc.stdout.read(self.frame_bytes)
        if len(buf) == self.frame_bytes:
            self.last_frame = np.frombuffer(buf, dtype=np.uint8).reshape((self.h, self.w, 3)).copy()
            return self.last_frame
        return self.last_frame

    def close(self):
        try:
            if self.proc.stdout:
                self.proc.stdout.close()
            self.proc.terminate()
            self.proc.wait(timeout=2)
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Ultra-fast ListenHub Video Podcast MP4 exporter")
    parser.add_argument("--player-dir", required=True, help="Directory containing index.html & podcast_data.json")
    parser.add_argument("--mode", choices=["portrait", "landscape"], default="portrait")
    parser.add_argument("--theme", choices=["dark", "light"], default="dark")
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--bitrate", default="6M")
    parser.add_argument("--cover", default="", help="Optional cover JPG (embedded as attached_pic + smooth intro crossfade)")
    parser.add_argument("--intro-cover-sec", type=float, default=1.2, help="Intro cover hold seconds (when --cover is set)")
    parser.add_argument("--out", required=True, help="Output MP4 path")
    parser.add_argument("--max-sec", type=float, default=0.0, help="Optional trim seconds for smoke testing")
    args = parser.parse_args()

    t0 = time.perf_counter()
    player_dir = Path(args.player_dir).resolve()
    data = json.loads((player_dir / "podcast_data.json").read_text(encoding="utf-8"))
    audio_path = player_dir / data["audio"]
    duration = float(data["duration"])
    if args.max_sec > 0:
        duration = min(duration, args.max_sec)

    width, height = (1080, 1440) if args.mode == "portrait" else (1440, 1080)
    fps = args.fps
    total_frames = int(math.ceil(duration * fps))

    hosts, hmap, joined_hosts = get_hosts_meta(data)
    studio_name = data.get("studioName") or "LISTENHUB STUDIO"
    intro_text = data.get("introText") or data.get("subtitle") or data.get("title") or ""
    outro_text = data.get("outroText") or "Thanks for listening."
    outro_speaker = data.get("outroSpeaker") or studio_name

    cards = build_subtitle_cards(data)
    card_lookup = {(c["speaker"], c["mode"], c["text"]): idx for idx, c in enumerate(cards)}

    print(f"[1/4] Capturing native HTML/CSS plates ({width}x{height}, {args.mode}/{args.theme}, {len(cards)} cards)...")
    t_s1 = time.perf_counter()
    assets = capture_html_assets(player_dir, data, cards, args.mode, args.theme, width, height)
    print(f"      done in {time.perf_counter() - t_s1:.2f}s")

    print(f"[2/4] Computing real 44-bar FFT audio spectrum ({total_frames} frames @ {fps}fps)...")
    t_s2 = time.perf_counter()
    spec_matrix = compute_real_spectrum(audio_path, duration, fps, n_bars=44)
    print(f"      done in {time.perf_counter() - t_s2:.2f}s")

    print("[3/4] Pre-compositing 90 vinyl frames + timecode sprites...")
    t_s3 = time.perf_counter()
    layout = assets["layout"]
    base_np = assets["base_np"]
    chassis_box = layout["chassis"]
    cx, cy, cw, ch_h = chassis_box["x"], chassis_box["y"], chassis_box["w"], chassis_box["h"]
    vinyl_frames = prebuild_vinyl_chassis_frames(
        base_np, chassis_box, layout["vinyl"], assets["vinyl_rgba"], assets["tonearm_chassis_rgba"], steps=90
    )
    time_sprites = prebuild_timecode_sprites(
        base_np, layout["curTime"], layout["curTimeFontSize"], parse_css_rgb(layout["curTimeColor"]), int(math.ceil(duration))
    )

    spec_box = layout["specPanel"]
    sx, sy, sw, sh = spec_box["x"], spec_box["y"], spec_box["w"], spec_box["h"]
    spec_bg_clean = base_np[sy : sy + sh, sx : sx + sw].copy()
    bar_rects_rel = [(b["x"] - sx, max(1, b["w"])) for b in layout["specBars"]]

    volt_tuple = parse_css_rgb(layout["volt"], fallback=(255, 98, 31))
    volt_rgb = np.array(volt_tuple, dtype=np.uint8)
    c_top = np.clip(np.array(volt_tuple, dtype=np.float32) * 1.15 + 15, 0, 255)
    c_bot = np.clip(np.array(volt_tuple, dtype=np.float32) * 0.58, 0, 255)
    grad_t = np.linspace(1.0, 0.0, max(1, sh), dtype=np.float32)[:, None]
    spec_grad_rows = (c_bot * (1.0 - grad_t) + c_top * grad_t).astype(np.uint8)

    track_box = layout["track"]
    tbg = layout["trackBg"]
    tx, ty, tw, th = track_box["x"], track_box["y"], track_box["w"], track_box["h"]
    track_bg_clean = base_np[ty : ty + th, tx : tx + tw].copy()
    bar_y1 = max(0, tbg["y"] - ty)
    bar_y2 = min(th, bar_y1 + max(3, tbg["h"]))

    def split_ov(d: dict[str, np.ndarray]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        out = {}
        for k, rgba in d.items():
            a = rgba[:, :, 3:4].astype(np.uint16)
            out[k] = (rgba[:, :, :3].astype(np.uint16) * a, 255 - a)
        return out

    video_ov_split = split_ov(assets["video_overlays"])
    broll_ov_split = split_ov(assets["broll_overlays"])
    audio_ov_split = split_ov(assets["audio_stamp_overlays"])

    brolls = data.get("brolls") or []
    broll_pils: dict[str, Image.Image] = {}
    for idx, br in enumerate(brolls):
        bkey = br.get("key") or f"broll_{idx}"
        br["key"] = bkey
        broll_pils[bkey] = Image.open(player_dir / br["image"]).convert("RGB")

    custom_cover_np = None
    custom_cover_path = Path(args.cover).resolve() if args.cover else None
    if custom_cover_path and custom_cover_path.exists():
        cim = Image.open(custom_cover_path).convert("RGB")
        if (cim.width / cim.height) > (width / height):
            nw, nh = int(round(height * (cim.width / cim.height))), height
        else:
            nw, nh = width, int(round(width / (cim.width / cim.height)))
        cim = cim.resize((nw, nh), Image.Resampling.LANCZOS)
        cim = cim.crop(((nw - width) // 2, (nh - height) // 2, (nw - width) // 2 + width, (nh - height) // 2 + height))
        custom_cover_np = np.array(cim, dtype=np.uint8)

    vid_w, vid_h = max(2, cw - 2), max(2, ch_h - 2)
    vbar = assets["video_bar_box"]
    print(f"      done in {time.perf_counter() - t_s3:.2f}s")

    chapters = data.get("chapters") or []
    subtitles = data.get("subtitles") or []
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_path.with_suffix(".tmp.mp4")

    vcodec_args = detect_video_encoder(args.bitrate)
    print(f"[4/4] Compositing & encoding ({' '.join(vcodec_args[:2])}) -> {out_path.name} ...")
    t_s4 = time.perf_counter()

    enc_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps),
        "-i", "pipe:0",
        "-i", str(audio_path),
        "-t", f"{duration:.3f}",
        "-map", "0:v:0", "-map", "1:a:0",
        *vcodec_args,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(tmp_mp4),
    ]
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE)
    assert enc.stdin is not None

    canvas = base_np.copy()
    hosts_box = layout["hosts"]
    spec_head_box = layout["specHead"]
    sub_box = layout["subtitle"]
    chapters_box = layout["chaptersPanel"]
    cur_box = layout["curTime"]

    last_host_state = None
    last_ch_idx = -1
    last_sub_idx = -1
    last_sec_int = -1
    active_video_key = None
    video_reader: VideoStreamReader | None = None
    cover_frame_saved = False
    cover_png = out_path.with_suffix(".cover.jpg")
    ch_cursor = 0
    sub_cursor = 0

    try:
        for f in range(total_frames):
            t = f / fps

            if chapters:
                while ch_cursor + 1 < len(chapters) and t >= chapters[ch_cursor + 1]["start"]:
                    ch_cursor += 1
                ch = chapters[ch_cursor]
                ch_idx = 0 if t < chapters[0]["start"] else ch_cursor
                in_demo = (ch["start"] <= t <= ch["end"]) and (ch.get("kind") == "demo")
            else:
                ch, ch_idx, in_demo = None, -1, False

            has_video = in_demo and bool(ch and ch.get("video"))
            active_broll = None
            if not has_video and brolls:
                for br in brolls:
                    if br["start"] <= t <= br["end"]:
                        active_broll = br
                        break

            # 1. Chassis: video demo / Ken Burns photo B-roll / spinning vinyl
            if has_video and ch is not None:
                vkey = ch["key"]
                if active_video_key != vkey:
                    if video_reader:
                        video_reader.close()
                    video_reader = VideoStreamReader(player_dir / ch["video"], vid_w, vid_h, fps)
                    active_video_key = vkey
                vframe = video_reader.read_frame() if video_reader else None
                chassis_buf = base_np[cy : cy + ch_h, cx : cx + cw].copy()
                if vframe is not None:
                    chassis_buf[1 : 1 + vid_h, 1 : 1 + vid_w] = vframe
                ov_rgb_mul, ov_inv = video_ov_split[vkey]
                chassis_buf = ((ov_rgb_mul + chassis_buf.astype(np.uint16) * ov_inv + 127) // 255).astype(np.uint8)
                if vbar:
                    dpct = max(0.0, min(1.0, (t - ch["start"]) / max(0.1, ch["end"] - ch["start"])))
                    bw_fill = int(round(vbar["w"] * dpct))
                    if bw_fill > 0:
                        chassis_buf[vbar["y"] : vbar["y"] + vbar["h"], vbar["x"] : vbar["x"] + bw_fill] = volt_rgb
                canvas[cy : cy + ch_h, cx : cx + cw] = chassis_buf
            elif active_broll is not None:
                if video_reader is not None:
                    video_reader.close()
                    video_reader = None
                    active_video_key = None
                bkey = active_broll["key"]
                bdur = max(0.2, active_broll["end"] - active_broll["start"])
                bpct = max(0.0, min(1.0, (t - active_broll["start"]) / bdur))
                bframe = render_ken_burns_frame(
                    broll_pils[bkey], vid_w, vid_h, bpct,
                    motion=active_broll.get("motion", "zoom-in"),
                    focus_y=float(active_broll.get("focusY", 0.42)),
                )
                chassis_buf = base_np[cy : cy + ch_h, cx : cx + cw].copy()
                chassis_buf[1 : 1 + vid_h, 1 : 1 + vid_w] = bframe
                ov_rgb_mul, ov_inv = broll_ov_split[bkey]
                chassis_buf = ((ov_rgb_mul + chassis_buf.astype(np.uint16) * ov_inv + 127) // 255).astype(np.uint8)
                if vbar:
                    bw_fill = int(round(vbar["w"] * bpct))
                    if bw_fill > 0:
                        chassis_buf[vbar["y"] : vbar["y"] + vbar["h"], vbar["x"] : vbar["x"] + bw_fill] = volt_rgb
                fade_d = 0.35
                alpha_b = min(min(1.0, (t - active_broll["start"]) / fade_d), min(1.0, (active_broll["end"] - t) / fade_d))
                if alpha_b < 0.999:
                    v_bg = vinyl_frames[int((t / 1.8) * 90) % 90]
                    a_i = int(round(alpha_b * 255))
                    chassis_buf = ((chassis_buf.astype(np.uint16) * a_i + v_bg.astype(np.uint16) * (255 - a_i) + 127) // 255).astype(np.uint8)
                canvas[cy : cy + ch_h, cx : cx + cw] = chassis_buf
            else:
                if video_reader is not None:
                    video_reader.close()
                    video_reader = None
                    active_video_key = None
                v_idx = int((t / 1.8) * 90) % 90
                if in_demo and ch and ch["key"] in audio_ov_split:
                    ov_rgb_mul, ov_inv = audio_ov_split[ch["key"]]
                    canvas[cy : cy + ch_h, cx : cx + cw] = ((ov_rgb_mul + vinyl_frames[v_idx].astype(np.uint16) * ov_inv + 127) // 255).astype(np.uint8)
                else:
                    canvas[cy : cy + ch_h, cx : cx + cw] = vinyl_frames[v_idx]

            # 2. Chapter header
            if ch_idx >= 0 and ch_idx != last_ch_idx:
                paste_rgb_into(canvas, assets["chapters_head_imgs"][ch_idx], spec_head_box["x"], spec_head_box["y"])
                if assets["chapters_list_imgs"]:
                    paste_rgb_into(canvas, assets["chapters_list_imgs"][ch_idx], chapters_box["x"], chapters_box["y"])
                last_ch_idx = ch_idx

            # 3. Host indicator + subtitle card
            if in_demo and ch is not None:
                host_state = "idle"
                mode_tag = "VIDEO MONITOR" if has_video else "AUDIO DEMO"
                speaker = ch.get("badge") or ("LIVE DEMO" if has_video else "REAL AUDIO DEMO")
                sub_part = f" — {ch['sub']}" if ch.get("sub") else ""
                sub_card_idx = card_lookup[(speaker, mode_tag, f"{ch.get('headline') or ch['title']}{sub_part}")]
            else:
                while sub_cursor < len(subtitles) and t > subtitles[sub_cursor]["end"] + 0.15:
                    sub_cursor += 1
                sub = None
                if sub_cursor < len(subtitles):
                    cand = subtitles[sub_cursor]
                    if cand["start"] - 0.12 <= t <= cand["end"] + 0.15:
                        sub = cand
                if sub is not None:
                    host_state = sub["speaker"] if sub["speaker"] in assets["hosts_imgs"] else "idle"
                    sub_card_idx = card_lookup[(host_speaker_label(sub["speaker"], hmap, hosts[0]), "ON AIR", sub["text"])]
                else:
                    host_state = "idle"
                    if t < 1.8:
                        sub_card_idx = card_lookup[(joined_hosts, "INTRO", intro_text)]
                    elif t > duration - 2.6:
                        sub_card_idx = card_lookup[(outro_speaker, "OUTRO", outro_text)]
                    else:
                        sub_card_idx = last_sub_idx if last_sub_idx >= 0 else 0

            if host_state != last_host_state:
                paste_rgb_into(canvas, assets["hosts_imgs"].get(host_state, assets["hosts_imgs"]["idle"]), hosts_box["x"], hosts_box["y"])
                last_host_state = host_state

            if sub_card_idx != last_sub_idx:
                paste_rgb_into(canvas, assets["sub_imgs"][sub_card_idx], sub_box["x"], sub_box["y"])
                last_sub_idx = sub_card_idx

            # 4. 44-bar live audio spectrum
            spec_buf = spec_bg_clean.copy()
            vals = spec_matrix[f]
            for b_idx, (bx_rel, bw_rel) in enumerate(bar_rects_rel):
                bh_px = max(3, int(round(vals[b_idx] * sh)))
                y0 = sh - bh_px
                spec_buf[y0:sh, bx_rel : bx_rel + bw_rel] = spec_grad_rows[y0:sh, None, :]
            canvas[sy : sy + sh, sx : sx + sw] = spec_buf

            # 5. Progress bar + knob
            pct = min(1.0, max(0.0, t / max(0.1, float(data["duration"]))))
            fill_w = int(round(tw * pct))
            tbuf = track_bg_clean.copy()
            if fill_w > 0:
                tbuf[bar_y1:bar_y2, 0:fill_w] = volt_rgb
            kx = max(5, min(tw - 6, fill_w))
            ky = (bar_y1 + bar_y2) // 2
            tbuf[max(0, ky - 5) : min(th, ky + 5), kx - 5 : kx + 5] = volt_rgb
            canvas[ty : ty + th, tx : tx + tw] = tbuf

            # 6. Timecode
            sec_int = int(t)
            if sec_int != last_sec_int and sec_int < len(time_sprites):
                paste_rgb_into(canvas, time_sprites[sec_int], cur_box["x"], cur_box["y"])
                last_sec_int = sec_int

            # 7. Optional full-bleed cover hold + smooth crossfade into studio console
            out_frame = canvas
            if custom_cover_np is not None:
                hold = max(0.0, args.intro_cover_sec)
                fade = 0.55
                if t <= hold:
                    out_frame = custom_cover_np
                elif t < hold + fade:
                    a_s = int(round(((t - hold) / fade) * 255))
                    out_frame = ((canvas.astype(np.uint16) * a_s + custom_cover_np.astype(np.uint16) * (255 - a_s) + 127) // 255).astype(np.uint8)

            if custom_cover_np is None and not cover_frame_saved and t >= min(9.8, duration * 0.5):
                Image.fromarray(canvas).save(cover_png, quality=92)
                cover_frame_saved = True

            enc.stdin.write(memoryview(out_frame))

            if (f + 1) % (fps * 30) == 0 or f + 1 == total_frames:
                speed = (f + 1) / max(0.01, time.perf_counter() - t_s4)
                print(f"      frame {f + 1}/{total_frames} ({(f + 1) * 100 / total_frames:5.1f}%) · {speed:6.1f} fps")
    finally:
        if video_reader is not None:
            video_reader.close()
        enc.stdin.close()
        rc = enc.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg encode failed with code {rc}")

    embed_cover = custom_cover_path if (custom_cover_path and custom_cover_path.exists()) else (cover_png if cover_png.exists() else None)
    if embed_cover is not None:
        subprocess.check_call(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(tmp_mp4), "-i", str(embed_cover),
                "-map", "0:v:0", "-map", "0:a:0", "-map", "1:v:0",
                "-c:v:0", "copy", "-c:a", "copy", "-c:v:1", "mjpeg",
                "-disposition:v:1", "attached_pic",
                "-movflags", "+faststart",
                str(out_path),
            ]
        )
        tmp_mp4.unlink(missing_ok=True)
        cover_png.unlink(missing_ok=True)
    else:
        tmp_mp4.replace(out_path)

    total_time = time.perf_counter() - t0
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"DONE! {out_path} ({size_mb:.1f} MB) in {total_time:.2f}s ({duration / total_time:.1f}x realtime)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
