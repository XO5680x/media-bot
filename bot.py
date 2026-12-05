import asyncio
import json
import os
from datetime import datetime, timedelta
import aiohttp
import discord
from discord import app_commands
from dotenv import load_dotenv
from apscheduler.schedulers.asyncio import AsyncIOScheduler

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
ARIA2_URL = os.getenv("ARIA2_URL", "http://127.0.0.1:6800/jsonrpc")
ARIA2_SECRET = os.getenv("ARIA2_SECRET", "")
QB_URL = os.getenv("QB_URL", "http://127.0.0.1:8080")
QB_USER = os.getenv("QB_USER", "admin")
QB_PASS = os.getenv("QB_PASS", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
JELLYFIN_URL = os.getenv("JELLYFIN_URL", "http://127.0.0.1:8096").rstrip("/")
JELLYFIN_API_KEY = os.getenv("JELLYFIN_API_KEY", "").strip()
VPN_PROXY_URL = os.getenv("VPN_PROXY_URL", "").strip() or None
VPN_DOMAINS = ("cncverse.dpdns.org", "api.wecollege.net")


def _proxy_for(url: str) -> str | None:
    if VPN_PROXY_URL and any(d in url for d in VPN_DOMAINS):
        return VPN_PROXY_URL
    return None

ADDONS_FILE = "/home/ubuntu/media-bot/addons.json"
LAST_RESULTS: dict[int, dict[str, str]] = {}
YTDLP_JOBS: dict[str, dict] = {}
LAST_CHANNEL_ID: int | None = None


async def trigger_jellyfin_scan():
    if not JELLYFIN_API_KEY:
        return
    try:
        async with aiohttp.ClientSession() as session:
            await session.post(
                f"{JELLYFIN_URL}/Library/Refresh",
                headers={"X-Emby-Token": JELLYFIN_API_KEY},
                timeout=8,
            )
    except Exception:
        pass


async def notify_channel(text: str):
    if LAST_CHANNEL_ID:
        ch = bot.get_channel(LAST_CHANNEL_ID)
        if ch:
            await ch.send(text)

LOCAL_DIRS = {
    "downloads": "/srv/media/downloads",
    "movies": "/srv/media/movies",
    "shows": "/srv/media/shows",
}
CLOUD_DIRS = {
    "downloads": "/srv/media/cloud/downloads",
    "movies": "/srv/media/cloud/movies",
    "shows": "/srv/media/cloud/shows",
}
DEST_DIRS = LOCAL_DIRS

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_media",
            "description": "Search for a movie or series by title (e.g. 'Inception' or 'Breaking Bad') across VyseTV and Stremio addons.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Clean movie or series title ONLY (no year or extra words, e.g. 'Darling')"},
                    "media_type": {"type": "string", "enum": ["movie", "series"], "default": "movie"},
                    "year": {"type": "integer", "description": "Optional release year like 2010"},
                    "season": {"type": "integer", "description": "Optional season number for series"},
                    "episode": {"type": "integer", "description": "Optional episode number for series"},
                    "quality": {"type": "string", "description": "Optional quality filter like 1080p or 720p"},
                    "language": {"type": "string", "description": "Optional language filter like telugu or hindi"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_by_number",
            "description": "Download a result from the last search by its number (1, 2, 3...).",
            "parameters": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer", "description": "Result number from the search list"},
                    "folder": {"type": "string", "enum": ["downloads", "movies", "shows"], "default": "movies"},
                },
                "required": ["number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_direct",
            "description": "Download a direct HTTP/HTTPS URL using aria2.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "folder": {"type": "string", "enum": ["downloads", "movies", "shows"], "default": "downloads"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_torrent",
            "description": "Download a magnet link or .torrent URL using qBittorrent.",
            "parameters": {
                "type": "object",
                "properties": {
                    "magnet": {"type": "string"},
                    "folder": {"type": "string", "enum": ["downloads", "movies", "shows"], "default": "downloads"},
                },
                "required": ["magnet"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_download_status",
            "description": "Get active aria2 download status.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


async def aria2_rpc(method: str, params: list):
    payload = {
        "jsonrpc": "2.0",
        "id": "bot",
        "method": method,
        "params": [f"token:{ARIA2_SECRET}", *params],
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(ARIA2_URL, json=payload, timeout=10) as resp:
            return await resp.json()


async def qb_add_torrent(magnet_or_url: str, savepath: str) -> bool:
    async with aiohttp.ClientSession() as session:
        login_data = {"username": QB_USER, "password": QB_PASS}
        async with session.post(f"{QB_URL}/api/v2/auth/login", data=login_data, timeout=10) as resp:
            if resp.status != 200:
                return False
        data = {"urls": magnet_or_url, "savepath": savepath}
        async with session.post(f"{QB_URL}/api/v2/torrents/add", data=data, timeout=10) as resp:
            return resp.status == 200


def load_addons() -> list[dict]:
    if not os.path.exists(ADDONS_FILE):
        return []
    try:
        with open(ADDONS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_addons(addons: list[dict]):
    with open(ADDONS_FILE, "w", encoding="utf-8") as f:
        json.dump(addons, f, indent=2)


async def _fetch_stremio_addon(
    session: aiohttp.ClientSession, addon: dict, imdb_id: str, media_type: str, q_low: str, l_low: str, limit: int = 5
) -> list[str]:
    base = addon["url"].rstrip("/")
    url = f"{base}/stream/{media_type}/{imdb_id}.json"
    matched = []
    try:
        async with session.get(url, proxy=_proxy_for(url), timeout=12) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
            four_k = []
            ten_eighty = []
            other = []
            for s in data.get("streams", []):
                if (q_low == "1080p" or not q_low) and len(four_k) >= 2 and len(ten_eighty) >= 2:
                    break
                name_part = (s.get("name") or "").replace("\n", " | ").strip()
                desc_part = (s.get("description") or s.get("title") or "").replace("\n", " | ").strip()
                title = f"{name_part} — {desc_part}".strip(" —") or "Unknown"
                info_hash = s.get("infoHash", "")
                link = f"magnet:?xt=urn:btih:{info_hash}" if info_hash else s.get("url", "")
                if not link:
                    continue
                t_low = title.lower()
                l_ok = (not l_low) or (l_low in t_low)
                if not l_ok:
                    continue
                item = {"source": addon.get("name", "Addon"), "title": title, "link": link}
                if "2160p" in t_low or "4k" in t_low:
                    four_k.append(item)
                elif "1080p" in t_low:
                    ten_eighty.append(item)
                elif not q_low or q_low in t_low:
                    other.append(item)
            if q_low == "1080p" or not q_low:
                matched = four_k[:2] + ten_eighty[:2]
            else:
                matched = (four_k + ten_eighty + other)[:limit]
    except Exception:
        return []
    return matched[:4]


async def search_stremio_addons(
    imdb_id: str, media_type: str = "movie", quality: str | None = None, language: str | None = None
) -> tuple[list[dict], list[dict]]:
    addons = load_addons()
    if not addons:
        return [], []
    q_low = (quality or "").lower()
    l_low = (language or "").lower()
    cnc_addons = [a for a in addons if "cncverse" in a.get("name", "").lower() or "cncverse" in a.get("url", "").lower()]
    sel_addons = [a for a in addons if a not in cnc_addons and "selection" in a.get("name", "").lower()]
    other_addons = [a for a in addons if a not in cnc_addons and a not in sel_addons]
    async with aiohttp.ClientSession() as session:
        cnc_batches, sel_batches, other_batches = await asyncio.gather(
            asyncio.gather(*[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 4) for a in cnc_addons]),
            asyncio.gather(*[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 4) for a in sel_addons]),
            asyncio.gather(*[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 4) for a in other_addons]),
        )
    cnc_items = [item for batch in cnc_batches for item in batch]
    other_items = [item for batch in sel_batches for item in batch] + [item for batch in other_batches for item in batch]
    return cnc_items, other_items


async def resolve_imdb_id(query: str, media_type: str = "movie", year: int | None = None) -> tuple[str | None, str]:
    if query.startswith("tt") and query[2:].split(":")[0].isdigit():
        return query, query
    url = f"https://v3-cinemeta.strem.io/catalog/{media_type}/top/search={query}.json"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=10) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    metas = data.get("metas", [])
                    if metas:
                        m = metas[0]
                        if year:
                            for item in metas:
                                if str(year) in str(item.get("releaseInfo", "")):
                                    m = item
                                    break
                        return m.get("id"), f"{m.get('name')} ({m.get('releaseInfo', '')})"
    except Exception:
        pass
    return None, query


async def search_vyse_engine(
    imdb_id: str,
    media_type: str = "movie",
    season: int | None = None,
    episode: int | None = None,
    quality: str | None = None,
    language: str | None = None,
) -> list[dict]:
    if not os.path.exists("/home/ubuntu/media-bot/vyse_cli"):
        return []
    base_imdb = imdb_id.split(":")[0]
    tmdb_id = None
    try:
        find_url = f"https://api.themoviedb.org/3/find/{base_imdb}?api_key=b3556f3b206e16f82df4d1f6fd4545e6&external_source=imdb_id"
        async with aiohttp.ClientSession() as session:
            async with session.get(find_url, timeout=8) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    key = "tv_results" if media_type == "series" else "movie_results"
                    res_list = data.get(key) or data.get("movie_results") or data.get("tv_results") or []
                    if res_list:
                        tmdb_id = res_list[0].get("id")
    except Exception:
        return []
    if not tmdb_id:
        return []
    cmd = ["/home/ubuntu/media-bot/vyse_cli", str(tmdb_id), media_type]
    if media_type == "series" and season and episode:
        cmd.extend([str(season), str(episode)])
    try:
        env = os.environ.copy()
        if VPN_PROXY_URL:
            env["HTTPS_PROXY"] = VPN_PROXY_URL
            env["HTTP_PROXY"] = VPN_PROXY_URL
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=18)
        items = json.loads(stdout.decode() or "[]")
    except Exception:
        return []
    q_low = (quality or "").lower()
    l_low = (language or "").lower()
    out = []
    for s in items:
        title = (s.get("title") or "").strip()
        url = s.get("url") or ""
        if not url:
            continue
        t_low = title.lower()
        q_ok = True
        if q_low == "1080p":
            q_ok = any(k in t_low for k in ("1080p", "2160p", "4k", "auto"))
        elif q_low:
            q_ok = q_low in t_low
        l_ok = (not l_low) or (l_low in t_low)
        if q_ok and l_ok:
            out.append({
                "source": s.get("source", "Vyse"),
                "title": title,
                "link": url,
                "subtitles": s.get("subtitles") or [],
            })
    return out


async def _filter_alive(items: list[dict]) -> list[dict]:
    if not items:
        return []
    async def check(session: aiohttp.ClientSession, item: dict):
        url = item.get("link", "")
        if url.startswith("magnet:") or "Movy" in item.get("source", ""):
            return item
        try:
            async with session.head(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=3, allow_redirects=True) as r:
                if r.status < 400 or r.status == 405:
                    return item
        except Exception:
            return None
        return None
    async with aiohttp.ClientSession() as session:
        checked = await asyncio.gather(*[check(session, it) for it in items])
    return [x for x in checked if x is not None]


async def search_media_all(
    query: str,
    media_type: str = "movie",
    season: int | None = None,
    episode: int | None = None,
    quality: str | None = None,
    language: str | None = None,
    year: int | None = None,
) -> str:
    imdb_id, title_label = await resolve_imdb_id(query, media_type, year)
    if not imdb_id:
        return f"Could not find IMDb ID for `{query}`."
    stream_id = f"{imdb_id}:{season}:{episode}" if (media_type == "series" and season and episode and ":" not in imdb_id) else imdb_id
    (cnc_items, stremio_items), vyse_items = await asyncio.gather(
        search_stremio_addons(stream_id, media_type, quality, language),
        search_vyse_engine(imdb_id, media_type, season, episode, quality, language),
    )
    vyse_items, cnc_items, stremio_items = await asyncio.gather(
        _filter_alive(vyse_items),
        _filter_alive(cnc_items),
        _filter_alive(stremio_items),
    )
    def _q_rank(item: dict) -> int:
        t = (item.get("title") or "").lower()
        if "2160p" in t or "4k" in t:
            return 0
        if "1080p" in t:
            return 1
        return 2

    cnc_items.sort(key=_q_rank)
    stremio_items.sort(key=_q_rank)

    LAST_RESULTS.clear()
    out = [f"**{title_label}** (`{stream_id}`)"]
    idx = 1
    out.append("\n**VyseTV Engine:**")
    if vyse_items:
        for item in vyse_items:
            item["meta_title"] = title_label
            item["stream_id"] = stream_id
            item["media_type"] = media_type
            item["season"] = season
            item["episode"] = episode
            LAST_RESULTS[idx] = item
            out.append(f"**{idx}.** [{item['source']}] {item['title']}")
            idx += 1
    else:
        out.append("No streams found across VyseTV sources.")

    out.append("\n**CNCVerse Bridge:**")
    if cnc_items:
        for item in cnc_items:
            item["meta_title"] = title_label
            item["stream_id"] = stream_id
            item["media_type"] = media_type
            item["season"] = season
            item["episode"] = episode
            LAST_RESULTS[idx] = item
            out.append(f"**{idx}.** [{item['source']}] {item['title']}")
            idx += 1
    else:
        out.append("No streams found on CNCVerse Bridge.")

    out.append("\n**Stremio Addons:**")
    if stremio_items:
        for item in stremio_items:
            item["meta_title"] = title_label
            item["stream_id"] = stream_id
            item["media_type"] = media_type
            item["season"] = season
            item["episode"] = episode
            LAST_RESULTS[idx] = item
            out.append(f"**{idx}.** [{item['source']}] {item['title']}")
            idx += 1
    else:
        out.append("No streams found across Stremio addons.")

    return "\n".join(out)


async def run_tool(name: str, args: dict) -> str:
    if name == "search_media":
        return await search_media_all(
            args["query"],
            args.get("media_type", "movie"),
            args.get("season"),
            args.get("episode"),
            args.get("quality") or "1080p",
            args.get("language"),
            args.get("year"),
        )
    if name == "download_by_number":
        num = int(args["number"])
        item = LAST_RESULTS.get(num)
        if not item:
            return f"Result #{num} not found. Please search again."
        is_tv = item.get("media_type") == "series"
        default_folder = "shows" if is_tv else "movies"
        folder_key = args.get("folder") or default_folder
        link = item["link"]

        # Smart >5GB rule: >5GB -> rclone cloud, <=5GB -> local VPS disk
        is_large = False
        import re as _re
        for m in _re.finditer(r"(\d+(?:\.\d+)?)\s*(?:gb|gib)", (item.get("title") or "").lower()):
            if float(m.group(1)) > 5.0:
                is_large = True
                break
        if not is_large and link.startswith("http"):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.head(link, headers={"User-Agent": "Mozilla/5.0"}, proxy=_proxy_for(link), timeout=4, allow_redirects=True) as hr:
                        cl = int(hr.headers.get("Content-Length", 0))
                        if cl > 5 * 1024 * 1024 * 1024:
                            is_large = True
            except Exception:
                pass
        base_map = CLOUD_DIRS if is_large else LOCAL_DIRS
        save_dir = base_map.get(folder_key, base_map[default_folder])

        meta_title = "".join(c for c in (item.get("meta_title") or f"media_{num}") if c.isalnum() or c in " ()-_.").strip()
        if is_tv and item.get("season") and item.get("episode"):
            s_num, e_num = int(item["season"]), int(item["episode"])
            target_dir = os.path.join(save_dir, meta_title, f"Season {s_num:02d}")
            file_base = f"{meta_title} S{s_num:02d}E{e_num:02d}"
        else:
            target_dir = os.path.join(save_dir, meta_title)
            file_base = meta_title
        os.makedirs(target_dir, exist_ok=True)

        # Download English subtitle (stream subtitles first, then OpenSubtitles fallback)
        subs = list(item.get("subtitles") or [])
        sub_note = ""
        if not subs and item.get("stream_id"):
            mtype = item.get("media_type", "movie")
            sid = item["stream_id"]
            for os_base in ("https://opensubtitles-v3.strem.io", "https://opensubtitles.stremio.homes"):
                try:
                    async with aiohttp.ClientSession() as session:
                        async with session.get(f"{os_base}/subtitles/{mtype}/{sid}.json", timeout=8) as osr:
                            if osr.status == 200:
                                osdata = await osr.json()
                                for sub in osdata.get("subtitles", []):
                                    if (sub.get("lang") or "").lower() in ("eng", "en", "english") and sub.get("url"):
                                        subs.append(sub["url"])
                                        break
                                if subs:
                                    break
                except Exception:
                    continue
        if subs:
            sub_url = subs[0]
            sub_ext = "vtt" if ".vtt" in sub_url.lower() else "srt"
            sub_path = os.path.join(target_dir, f"{file_base}.en.{sub_ext}")
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(sub_url, headers={"User-Agent": "Mozilla/5.0"}, proxy=_proxy_for(sub_url), timeout=10) as sr:
                        if sr.status == 200:
                            with open(sub_path, "wb") as sf:
                                sf.write(await sr.read())
                            sub_note = f" + English subtitle (`.en.{sub_ext}`)"
            except Exception:
                pass

        if link.startswith("magnet:"):
            ok = await qb_add_torrent(link, target_dir)
            return f"Started torrent #{num} in qBittorrent (`{target_dir}`){sub_note}" if ok else "Failed to add torrent."
        if ".m3u8" in link.lower() or "hls" in (item.get("title") or "").lower():
            yt_params = [
                "-N", "16",
                "--user-agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "--merge-output-format", "mp4",
            ]
            if "Movy" in (item.get("source") or ""):
                yt_params.extend(["--referer", "https://www.vidy.st/"])
                if VPN_PROXY_URL:
                    yt_params.extend(["--proxy", VPN_PROXY_URL])
            out_tmpl = os.path.join(target_dir, f"{file_base}.%(ext)s")
            job_id = f"hls_{num}_{int(datetime.now().timestamp())}"
            yt_cmd = ["/home/ubuntu/media-bot/venv/bin/yt-dlp", *yt_params, "--newline", "-o", out_tmpl, link]
            proc = await asyncio.create_subprocess_exec(
                *yt_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            YTDLP_JOBS[job_id] = {"label": f"[{item.get('source')}] {meta_title}", "progress": "Starting...", "done": False}
            async def _watch_ytdlp(jid: str, p):
                last_err = ""
                try:
                    async for raw in p.stdout:
                        line = raw.decode(errors="ignore").strip()
                        if "[download]" in line:
                            YTDLP_JOBS[jid]["progress"] = line.replace("[download]", "").strip()[:80]
                        elif "ERROR:" in line:
                            last_err = line[:90]
                    await p.wait()
                    ok = p.returncode == 0
                    YTDLP_JOBS[jid]["progress"] = "Finished" if ok else (last_err or f"Failed (code {p.returncode})")
                    if ok:
                        await trigger_jellyfin_scan()
                        await notify_channel(f"✅ Download finished: **{file_base}** → `{target_dir}`")
                    else:
                        await notify_channel(f"❌ Download failed: **{file_base}** ({YTDLP_JOBS[jid]['progress']})")
                finally:
                    YTDLP_JOBS[jid]["done"] = True
            asyncio.create_task(_watch_ytdlp(job_id, proc))
            return f"Started HLS download #{num} with **yt-dlp** (`-N 16`) → `{target_dir}`{sub_note} (check `/status`)"
        res = await aria2_rpc("aria2.addUri", [[link], {"dir": target_dir, "out": f"{file_base}.mp4"}])
        return f"Started download #{num} in aria2 (`{target_dir}`){sub_note}: {json.dumps(res)}"
    if name == "download_direct":
        save_dir = DEST_DIRS.get(args.get("folder", "downloads"), DEST_DIRS["downloads"])
        res = await aria2_rpc("aria2.addUri", [[args["url"]], {"dir": save_dir}])
        return json.dumps(res)
    if name == "download_torrent":
        save_dir = DEST_DIRS.get(args.get("folder", "downloads"), DEST_DIRS["downloads"])
        ok = await qb_add_torrent(args["magnet"], save_dir)
        return "Added to qBittorrent" if ok else "Failed to add to qBittorrent"
    if name == "get_download_status":
        res = await aria2_rpc("aria2.tellActive", [])
        return json.dumps(res.get("result", []))
    return "Unknown tool"


GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
    "gemini-3-flash",
    "gemini-2.5-flash-lite",
]


async def ask_groq(user_text: str) -> str:
    if not GEMINI_API_KEY:
        return "GEMINI_API_KEY is not set."
    endpoint = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    headers = {"Authorization": f"Bearer {GEMINI_API_KEY}", "Content-Type": "application/json"}
    messages = [
        {
            "role": "system",
            "content": (
                "You are a helpful media server assistant on Discord. You can chat naturally and decide when "
                "to use tools: search_media (search any movie/series by title across VyseTV/Stremio), download_direct (aria2), "
                "download_torrent (qBittorrent), or get_download_status. "
                "IMPORTANT: NEVER start a download (download_direct or download_torrent) unless the user explicitly asks to download or confirms a specific result. "
                "When `search_media` returns results, output the numbered lines VERBATIM (copy each numbered line exactly as returned—do NOT summarize or drop filenames, languages, or tags), then ask which number to download."
            ),
        },
        {"role": "user", "content": user_text},
    ]
    async with aiohttp.ClientSession() as session:
        for step in range(5):
            data = None
            for m_name in GEMINI_MODELS:
                payload = {
                    "model": m_name,
                    "messages": messages,
                    "tools": TOOLS,
                    "tool_choice": "none" if step == 4 else "auto",
                    "reasoning_effort": "low",
                }
                try:
                    async with session.post(endpoint, headers=headers, json=payload, timeout=20) as resp:
                        data = await resp.json()
                        if not isinstance(data, list) and "choices" in data:
                            break
                except Exception:
                    data = None
                    continue
            if not data or isinstance(data, list) or "choices" not in data:
                return f"API error: {str(data)[:500]}"
            msg = data["choices"][0]["message"]
            if not msg.get("tool_calls"):
                return msg.get("content") or "No response."
            messages.append(msg)
            for tc in msg["tool_calls"]:
                fn_name = tc["function"]["name"]
                fn_args = json.loads(tc["function"]["arguments"] or "{}")
                result = await run_tool(fn_name, fn_args)
                if fn_name == "search_media":
                    return f"{result}\n\nReply with the number to download."
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result[:4000]})
        return "Could not complete request."


class MediaBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.scheduler = AsyncIOScheduler()

    async def setup_hook(self):
        self.scheduler.start()
        await self.tree.sync()


bot = MediaBot()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    is_reply_to_bot = (
        message.reference is not None
        and message.reference.resolved is not None
        and getattr(message.reference.resolved, "author", None) == bot.user
    )
    if bot.user in message.mentions or isinstance(message.channel, discord.DMChannel) or is_reply_to_bot:
        prompt = message.content.replace(f"<@{bot.user.id}>", "").strip()
        if not prompt:
            return
        if is_reply_to_bot:
            prev = message.reference.resolved.content
            prompt = f"Previous bot message:\n{prev}\n\nUser reply: {prompt}"
        global LAST_CHANNEL_ID
        LAST_CHANNEL_ID = message.channel.id
        async with message.channel.typing():
            reply = await ask_groq(prompt)
            chunk = ""
            for line in reply.splitlines(keepends=True):
                if len(chunk) + len(line) > 1900:
                    await message.reply(chunk)
                    chunk = line
                else:
                    chunk += line
            if chunk:
                await message.reply(chunk)


@bot.tree.command(name="dl_direct", description="Download a direct HTTP/HTTPS link with aria2")
@app_commands.describe(url="Direct file URL", folder="Target folder (downloads, movies, shows)")
@app_commands.choices(folder=[
    app_commands.Choice(name="downloads", value="downloads"),
    app_commands.Choice(name="movies", value="movies"),
    app_commands.Choice(name="shows", value="shows"),
])
async def dl_direct(interaction: discord.Interaction, url: str, folder: str = "downloads"):
    await interaction.response.defer(thinking=True)
    save_dir = DEST_DIRS.get(folder, DEST_DIRS["downloads"])
    res = await aria2_rpc("aria2.addUri", [[url], {"dir": save_dir}])
    if "result" in res:
        await interaction.followup.send(f"Added to **aria2** (`{save_dir}`)\nGID: `{res['result']}`")
    else:
        await interaction.followup.send(f"aria2 error: `{res}`")


@bot.tree.command(name="dl_torrent", description="Download a magnet or torrent URL with qBittorrent")
@app_commands.describe(magnet="Magnet link or .torrent URL", folder="Target folder (downloads, movies, shows)")
@app_commands.choices(folder=[
    app_commands.Choice(name="downloads", value="downloads"),
    app_commands.Choice(name="movies", value="movies"),
    app_commands.Choice(name="shows", value="shows"),
])
async def dl_torrent(interaction: discord.Interaction, magnet: str, folder: str = "downloads"):
    await interaction.response.defer(thinking=True)
    save_dir = DEST_DIRS.get(folder, DEST_DIRS["downloads"])
    ok = await qb_add_torrent(magnet, save_dir)
    if ok:
        await interaction.followup.send(f"Added to **qBittorrent** (`{save_dir}`)")
    else:
        await interaction.followup.send("Failed to add torrent (check `QB_USER`/`QB_PASS` in `.env`).")


@bot.tree.command(name="schedule_dl", description="Schedule a direct or magnet download after N minutes")
@app_commands.describe(link="Direct URL or magnet link", delay_minutes="Minutes from now", folder="Target folder")
@app_commands.choices(folder=[
    app_commands.Choice(name="downloads", value="downloads"),
    app_commands.Choice(name="movies", value="movies"),
    app_commands.Choice(name="shows", value="shows"),
])
async def schedule_dl(interaction: discord.Interaction, link: str, delay_minutes: int, folder: str = "downloads"):
    save_dir = DEST_DIRS.get(folder, DEST_DIRS["downloads"])
    run_at = datetime.now() + timedelta(minutes=max(1, delay_minutes))

    async def job():
        if link.startswith("magnet:"):
            await qb_add_torrent(link, save_dir)
        else:
            await aria2_rpc("aria2.addUri", [[link], {"dir": save_dir}])

    bot.scheduler.add_job(job, "date", run_date=run_at)
    await interaction.response.send_message(f"Scheduled for `{run_at.strftime('%Y-%m-%d %H:%M:%S')}` → `{save_dir}`")


@bot.tree.command(name="status", description="Show active aria2 and yt-dlp (HLS) downloads")
async def status(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)
    res = await aria2_rpc("aria2.tellActive", [])
    items = res.get("result", [])
    lines = []
    if items:
        lines.append("**aria2 Downloads:**")
        for item in items[:10]:
            total = int(item.get("totalLength", 0))
            done = int(item.get("completedLength", 0))
            pct = f"{(done / total * 100):.1f}%" if total > 0 else "0%"
            speed_mb = int(item.get("downloadSpeed", 0)) / (1024 * 1024)
            lines.append(f"- `{item.get('gid')}`: {pct} ({speed_mb:.2f} MB/s)")
    active_hls = [(k, v) for k, v in YTDLP_JOBS.items() if not v["done"]]
    recent_hls = [(k, v) for k, v in list(YTDLP_JOBS.items())[-3:] if v["done"]]
    if active_hls or recent_hls:
        lines.append("\n**yt-dlp (HLS) Downloads:**")
        for k, v in active_hls:
            lines.append(f"- {v['label']}: `{v['progress']}`")
        for k, v in recent_hls:
            lines.append(f"- {v['label']}: `{v['progress']}`")
    await interaction.followup.send("\n".join(lines) if lines else "No active `aria2` or `yt-dlp` downloads.")


@bot.tree.command(name="addon_add", description="Add a Stremio extension/addon URL")
@app_commands.describe(url="Base URL or manifest.json URL of the Stremio addon")
async def addon_add(interaction: discord.Interaction, url: str):
    await interaction.response.defer(thinking=True)
    base = url.strip().removesuffix("/manifest.json").rstrip("/")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{base}/manifest.json",
                headers={"User-Agent": "Mozilla/5.0"},
                proxy=_proxy_for(base),
                timeout=10,
            ) as resp:
                if resp.status != 200:
                    await interaction.followup.send(f"Failed to fetch `manifest.json` (HTTP {resp.status}).")
                    return
                manifest = await resp.json()
                name = manifest.get("name", base)
    except Exception as e:
        await interaction.followup.send(f"Error connecting to addon: `{e}`")
        return

    addons = load_addons()
    if any(a["url"] == base for a in addons):
        await interaction.followup.send(f"**{name}** is already added.")
        return
    addons.append({"name": name, "url": base})
    save_addons(addons)
    await interaction.followup.send(f"Added Stremio addon: **{name}** (`{base}`)")


@bot.tree.command(name="addon_remove", description="Remove a Stremio extension/addon URL")
@app_commands.describe(url="Base URL of the addon to remove")
async def addon_remove(interaction: discord.Interaction, url: str):
    base = url.strip().removesuffix("/manifest.json").rstrip("/")
    addons = load_addons()
    new_addons = [a for a in addons if a["url"] != base]
    if len(new_addons) == len(addons):
        await interaction.response.send_message("Addon not found.")
        return
    save_addons(new_addons)
    await interaction.response.send_message(f"Removed `{base}`.")


@bot.tree.command(name="addon_list", description="List configured Stremio extensions/addons")
async def addon_list(interaction: discord.Interaction):
    addons = load_addons()
    if not addons:
        await interaction.response.send_message("No Stremio addons configured. Use `/addon_add <url>`.")
        return
    chunks = []
    cur = ""
    for a in addons:
        line = f"- **{a['name']}**: `{a['url']}`\n"
        if len(cur) + len(line) > 1900:
            chunks.append(cur)
            cur = line
        else:
            cur += line
    if cur:
        chunks.append(cur)
    await interaction.response.send_message(chunks[0])
    for c in chunks[1:]:
        await interaction.followup.send(c)


@bot.tree.command(name="models", description="Show or switch the active Gemini model")
@app_commands.describe(select="Optional: pick a model to set as primary")
@app_commands.choices(select=[
    app_commands.Choice(name="1. gemini-3.5-flash-lite", value="gemini-3.5-flash-lite"),
    app_commands.Choice(name="2. gemini-4-hydrogen", value="gemini-4-hydrogen"),
    app_commands.Choice(name="3. gemini-3.6-flash", value="gemini-3.6-flash"),
    app_commands.Choice(name="4. gemini-3.1-flash-lite", value="gemini-3.1-flash-lite"),
    app_commands.Choice(name="5. gemini-3-flash", value="gemini-3-flash"),
    app_commands.Choice(name="6. gemini-2.5-flash-lite", value="gemini-2.5-flash-lite"),
])
async def models_cmd(interaction: discord.Interaction, select: str | None = None):
    if select and select in GEMINI_MODELS:
        GEMINI_MODELS.remove(select)
        GEMINI_MODELS.insert(0, select)
        await interaction.response.send_message(f"Switched primary model to **`{select}`** (reasoning: low).")
        return
    lines = [f"{i+1}. `{m}` (reasoning: low){' **[ACTIVE]**' if i == 0 else ''}" for i, m in enumerate(GEMINI_MODELS)]
    await interaction.response.send_message("\n".join(lines))


if __name__ == "__main__":
    if not DISCORD_TOKEN or DISCORD_TOKEN == "PUT_YOUR_DISCORD_BOT_TOKEN_HERE":
        raise SystemExit("Set DISCORD_TOKEN in /home/ubuntu/media-bot/.env first.")
    bot.run(DISCORD_TOKEN)
