# Media-Bot (Samantha)

A lightweight, low-RAM Discord media server assistant for Linux VPS setups. It chats naturally using **Google Gemini** (with automatic model fallback), searches **Stremio addons** and **Nuvio JS plugins** in parallel, and dispatches downloads to **aria2** or **qBittorrent-nox** for **Jellyfin**.

---

## Architecture

```text
Discord (@mention / reply / slash commands)
   └── bot.py (Python + discord.py + APScheduler)
         ├── AI Brain: Google Gemini (reasoning_effort: low + multi-model fallback)
         ├── Metadata: Cinemeta (Title + Year -> IMDb ID)
         ├── Scrapers (Parallel):
         │     ├── Stremio Addons (SELection prioritized, 20 results + others)
         │     └── Nuvio JS Plugins (via nuvio_runner.js / Node.js)
         └── Downloaders:
               ├── aria2c (JSON-RPC :6800)  -> Direct HTTP/HTTPS
               └── qBittorrent-nox (:8080)  -> Magnets & Torrents
                     └── /srv/media/{movies,shows,downloads} -> Jellyfin (:8096)
```

---

## Key Features
- **Token-Optimized Search:** Search results bypass a second LLM pass and stream directly to Discord—cutting token usage by ~90% while preserving full filenames, codecs, audio, and sizes.
- **Clean Numbered Selection:** Long URLs are kept out of chat; reply with a number (e.g., `1`) to download.
- **Gemini Model Fallback & Switcher:** Automatically falls back across configured Gemini models on `503`/timeout errors, with `/models` to switch the active primary model on the fly.
- **Parallel Scraping:** Queries all Stremio addons and Nuvio JS plugins concurrently with strict `1080p`+ filtering by default.
- **Scheduled Downloads:** Delay direct or magnet downloads using `/schedule_dl`.

---

## Quick Start

### 1. Prerequisites
- Python 3.10+ (`python3-venv`)
- Node.js 18+ (for Nuvio `.js` plugins)
- `aria2` (`aria2c` with JSON-RPC on `127.0.0.1:6800`)
- `qbittorrent-nox` (WebUI on `127.0.0.1:8080`)
- `jellyfin` (optional media server on `:8096`)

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

### 4. Run
```bash
./venv/bin/python bot.py
```

*(Optional)* Run 24/7 with `systemd`:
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

### Chat & Search
- `@Bot <title> [year] [quality] [language]` — Search Stremio addons & Nuvio plugins.
- **Reply with a number** (e.g. `1`) — Download that result to `/srv/media/movies` or `shows`.

### Slash Commands
| Command | Description |
|---|---|
| `/models [select]` | View or switch the active Gemini model |
| `/addon_add <url>` | Add a Stremio addon (`manifest.json` URL) |
| `/addon_list` | List installed Stremio addons |
| `/addon_remove <url>` | Remove a Stremio addon |
| `/nuvio_add <name> <raw_js_url>` | Add a Nuvio `.js` plugin |
| `/nuvio_list` | List installed Nuvio plugins |
| `/dl_direct <url> [folder]` | Send a direct HTTP/HTTPS link to `aria2` |
| `/dl_torrent <magnet> [folder]` | Send a magnet/torrent to `qBittorrent-nox` |
| `/schedule_dl <link> <minutes> [folder]` | Schedule a download |
| `/status` | Check active `aria2` downloads |
