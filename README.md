<div align="center">

# 🎬 Media-Bot (Samantha)

**A lightweight, low-RAM Discord-to-Jellyfin media automation stack**

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![Dart](https://img.shields.io/badge/VyseTV_Engine-Dart_AOT-0175C2?style=for-the-badge&logo=dart&logoColor=white)](https://dart.dev)
[![Gemini](https://img.shields.io/badge/AI-Google_Gemini-4285F4?style=for-the-badge&logo=google&logoColor=white)](https://ai.google.dev)
[![Ferrofin](https://img.shields.io/badge/Media-Ferrofin_v1.5.3_(Rust)-F74C00?style=for-the-badge&logo=rust&logoColor=white)](https://github.com/mangoleaf/ferrofin)
[![Abyss](https://img.shields.io/badge/Theme-Abyss_v1.2.3_+_Spotlight-14151A?style=for-the-badge)](https://github.com/AumGupta/abyss-jellyfin)

</div>

---

## ✨ Overview

Built specifically for **1 GB RAM Linux VPS** servers, **Media-Bot** replaces heavy ARR stacks (Radarr/Sonarr/Bazarr) with a single **~17 MiB** Discord bot paired with **Ferrofin `v1.5.3` (Rust)** (~85 MiB RAM, drop-in Jellyfin-compatible) styled with **Abyss `v1.2.3` + Spotlight**. It chats naturally via **Google Gemini**, searches **VyseTV**, **CNCVerse Bridge**, and **Stremio** addons in parallel, verifies live links, auto-downloads **English subtitles (`.en.srt`)**, and organizes everything for **Ferrofin**.

---

## 🏗️ Architecture

```text
Discord (@mention / reply / slash commands)
   └── bot.py (Python + discord.py + APScheduler)
         ├── 🧠 AI Brain: Google Gemini (reasoning_effort: low + 6-model fallback)
         ├── 🔎 Metadata: Cinemeta (Title + Year -> IMDb) & TMDB
         ├── ⚡ Parallel Search (Live-Checked):
         │     ├── 1. VyseTV Engine (vyse_cli: Movy 17 servers + 45 scrapers)
         │     ├── 2. CNCVerse Bridge (CNC-Extra, CNC Repo, CNC Dev, StreamX)
         │     └── 3. Stremio Addons (Best 2x 4K + 2x 1080p per addon)
         ├── 🌐 Split-Tunnel Proxy: Cloudflare WARP (wireproxy 127.0.0.1:8889)
         └── ⬇️ Smart Auto-Router + OpenSubtitles (.en.srt):
               ├── Direct MP4/MKV ──▶ aria2c (16 connections, :6800) + AriaNg (:8888)
               ├── HLS (.m3u8)    ──▶ yt-dlp -N 16 + ffmpeg (live /status)
               └── Magnet/Torrent ──▶ qBittorrent-nox (:8080)
                     └── /srv/media/{movies,shows}/Title (Year)/ ──▶ Ferrofin (:8096, Rust + Abyss UI)
```

---

## 🚀 Key Features

- **⚡ 90% Token Optimization:** Search results stream directly to Discord without a second LLM pass—instant replies with full filenames, codecs, audio, sizes, and **`[Direct]` / `[HLS]` / `[Torrent]`** tags.
- **🔢 Clean Numbered Selection:** Long URLs stay hidden; reply with a number (e.g., `1`) to start downloading (with automatic stale `.aria2` cleanup).
- **🦀 Ferrofin Rust Backend (~85 MiB RAM) + Abyss UI:** Drop-in Jellyfin-compatible Rust server styled with **Abyss `v1.2.3` + Spotlight**, Backdrops & `fMP4-HLS` Direct Streaming permanently enabled, low-CPU playback tuning (`EncodingThreadCount=1`, throttling, segment auto-deletion), and auto-restored after `apt` upgrades via [`scripts/restore-ui.sh`](scripts/restore-ui.sh).
- **🎬 Jellyfin/Ferrofin-Ready Organization:** Automatically creates `/srv/media/movies/<Title (Year)>/<Title (Year)>.mp4` (and `Season XX/<Show> SXXEXX.mp4` for TV) with `<Title (Year)>.en.srt` via stream subtitles or **OpenSubtitles** fallback.
- **☁️ Smart >5 GB Storage Rule:** Files **≤ 5 GB** save to local VPS disk; files **> 5 GB** automatically route to your **rclone** Google Drive mount (`/srv/media/cloud/`, 20 GB VFS cache) for direct Jellyfin streaming.
- **🔔 Completion Alerts & Auto-Scan:** Pings Discord when a download finishes and triggers a Jellyfin library refresh (`JELLYFIN_API_KEY`).
- **🌐 Split-Tunneling:** Routes only blocked domains (`api.wecollege.net`, `cncverse.dpdns.org`) through **Cloudflare WARP (`wireproxy`)** while keeping SSH, Jellyfin, and normal addons direct.
- **🔄 Gemini Fallback & Switcher:** Automatically falls back across 6 Gemini models on `503`/timeout errors, with `/models` to switch the active primary model on the fly.

---

## 🛠️ Quick Start

### 1. Prerequisites
- Python 3.10+ (`python3-venv`), `ffmpeg`
- `aria2` (`aria2c` with JSON-RPC on `127.0.0.1:6800`)
- `qbittorrent-nox` (WebUI on `127.0.0.1:8080`)
- `jellyfin` (Media server on `:8096`)
- *(Optional)* `vyse_cli` (compiled Dart binary for VyseTV sources) & `wireproxy` (Cloudflare WARP on `127.0.0.1:8889`)

### 2. Install
```bash
git clone https://github.com/XO5680x/media-bot.git
cd media-bot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

### 3. Configure `.env`
```bash
cp .env.example .env
nano .env
```
| Variable | Description |
|---|---|
| `DISCORD_TOKEN` | Discord Bot Token (enable **Message Content Intent** in Developer Portal) |
| `GEMINI_API_KEY` | Google Gemini API Key |
| `ARIA2_URL` | `http://127.0.0.1:6800/jsonrpc` |
| `ARIA2_SECRET` | Your `aria2.conf` `rpc-secret` |
| `QB_URL` | `http://127.0.0.1:8080` |
| `QB_USER` / `QB_PASS` | qBittorrent-nox WebUI credentials |
| `VPN_PROXY_URL` | *(Optional)* `http://127.0.0.1:8889` for `wireproxy` |

### 4. Run
```bash
./venv/bin/python bot.py
```

---

## 🤖 Discord Commands

### Chat & Search
- `@Bot <title> [year] [quality] [language]` — Search VyseTV, CNCVerse Bridge, and Stremio addons.
- **Reply with a number** (e.g. `1`) — Auto-download video + English `.en.srt` subtitle to Jellyfin.

### Slash Commands
| Command | Description |
|---|---|
| `/models [select]` | View or switch the active Gemini model |
| `/quality [mode]` | Set default quality filter (`1080p+`, `4k`, `720p`, `all`) |
| `/max_size <gb>` | Set max file size in GB (`0` = unlimited) |
| `/filter_on` / `/filter_off` | Enable or disable filtering for all Stremio addons |
| `/addon_unfilter <addon>` | Toggle raw unfiltered search for a single addon |
| `/addon_search <addon> <query>` | Search a single addon for one task |
| `/addon_add <url>` | Add a Stremio addon (`manifest.json` URL) |
| `/addon_list` | List installed Stremio addons |
| `/addon_remove <url>` | Remove a Stremio addon |
| `/dl_direct <url> [folder]` | Send a direct HTTP/HTTPS link to `aria2` |
| `/dl_torrent <magnet> [folder]` | Send a magnet/torrent to `qBittorrent-nox` |
| `/schedule_dl <link> <minutes> [folder]` | Schedule a delayed download |
| `/status` | Check active `aria2`, `yt-dlp`, & `qBittorrent` downloads |
| `/queue` | Show `qBittorrent-nox` torrents |
| `/pause <gid>` / `/resume <gid>` | Pause or resume `aria2` downloads |
| `/sub_search <title> [lang]` | Fetch subtitles from OpenSubtitles |
| `/jellyfin_scan` / `/recent` | Trigger Jellyfin scan or view latest items |
| `/disk` / `/delete <title>` | Check storage or delete a media folder |
| `/services` / `/speedtest` | Check VPS service RAM/status or network speed |
