# Media-Bot (Samantha)

A lightweight Discord media assistant built for low-RAM Linux VPS servers. It chats naturally using **Google Gemini** (with automatic fallback), searches **Stremio addons** and **Nuvio JS plugins** in parallel, and sends downloads to **aria2** or **qBittorrent-nox** for **Jellyfin**.

## Features
- **Conversational AI & Tool Calling:** Powered by Google Gemini (`reasoning_effort: low`) with automatic model fallback and `/models` switcher.
- **Parallel Media Search:** Searches Cinemeta for IMDb IDs (with year matching), then queries all Stremio addons (`SELection` prioritized) and Nuvio JS plugins concurrently.
- **Clean Numbered Results:** Displays file details without flooding Discord with long URLs—reply with a number (e.g., `1`) to start the download.
- **Dual Downloaders:**
  - `aria2` JSON-RPC for fast multi-connection HTTP/HTTPS downloads.
  - `qBittorrent-nox` Web API for magnets and torrents.
- **Scheduling:** Schedule delayed downloads with `/schedule_dl`.

---

## Setup & Installation

### 1. Prerequisites
- Python 3.10+ (`python3-venv`)
- Node.js 18+ (for Nuvio JS plugins)
- `aria2` (`aria2c` with JSON-RPC enabled on port `6800`)
- `qbittorrent-nox` (WebUI enabled on port `8080`)
- `jellyfin` (optional media server)

### 2. Clone & Install Dependencies
```bash
git clone https://github.com/XO5680x/media-bot.git
cd media-bot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

### 3. Configure Environment
Copy `.env.example` to `.env` and fill in your credentials:
```bash
cp .env.example .env
nano .env
```
Required variables:
- `DISCORD_TOKEN` — Your Discord Bot Token (enable **Message Content Intent** in the Discord Developer Portal).
- `GEMINI_API_KEY` — Your Google Gemini API key.
- `ARIA2_URL` / `ARIA2_SECRET` — `aria2` JSON-RPC URL and secret token.
- `QB_URL` / `QB_USER` / `QB_PASS` — `qBittorrent-nox` WebUI credentials.

### 4. Run the Bot
```bash
./venv/bin/python bot.py
```

*(Optional)* Run as a `systemd` service so it stays online 24/7:
```ini
[Unit]
Description=Media Discord Bot
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/media-bot
ExecStart=/home/ubuntu/media-bot/venv/bin/python /home/ubuntu/media-bot/bot.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

---

## Discord Commands
- `@Bot <movie/show>` — Search by title (and optional year/quality/language) and reply with a number to download.
- `/models [select]` — View or switch the active Gemini model.
- `/addon_add <url>` / `/addon_list` / `/addon_remove <url>` — Manage Stremio addons.
- `/nuvio_add <name> <raw_js_url>` / `/nuvio_list` — Manage Nuvio JS plugins.
- `/dl_direct <url> [folder]` — Send a direct link to `aria2`.
- `/dl_torrent <magnet> [folder]` — Send a magnet/torrent to `qBittorrent-nox`.
- `/schedule_dl <link> <delay_minutes> [folder]` — Schedule a download.
- `/status` — Check active `aria2` downloads.
