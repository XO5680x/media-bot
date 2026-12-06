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
USER_DATA_FILE = "/home/ubuntu/media-bot/user_data.json"
USER_RESULTS_FILE = "/home/ubuntu/media-bot/user_results.json"
UNFILTERED_FILE = "/home/ubuntu/media-bot/unfiltered_addons.json"


def _load_unfiltered() -> list[str]:
    if os.path.exists(UNFILTERED_FILE):
        try:
            return json.load(open(UNFILTERED_FILE, "r", encoding="utf-8"))
        except Exception:
            pass
    return []


def _save_unfiltered(items: list[str]):
    with open(UNFILTERED_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)
USER_RESULTS: dict[int, dict[int, dict[str, str]]] = {}
USER_MEMORY: dict[int, list[dict[str, str]]] = {}
YTDLP_JOBS: dict[str, dict] = {}
CURRENT_USER_ID: int | None = None
CURRENT_CHANNEL_ID: int | None = None


def _load_user_memory():
    if os.path.exists(USER_RESULTS_FILE):
        try:
            raw_r = json.load(open(USER_RESULTS_FILE, "r", encoding="utf-8"))
            for k, v in raw_r.items():
                USER_RESULTS[int(k)] = {int(ik): iv for ik, iv in v.items()}
        except Exception:
            pass
    if os.path.exists(USER_DATA_FILE):
        try:
            raw = json.load(open(USER_DATA_FILE, "r", encoding="utf-8"))
            for k, v in raw.items():
                USER_MEMORY[int(k)] = v
        except Exception:
            pass


def _save_user_results():
    try:
        with open(USER_RESULTS_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): {str(ik): iv for ik, iv in v.items()} for k, v in USER_RESULTS.items()}, f)
    except Exception:
        pass


def _save_user_memory():
    try:
        with open(USER_DATA_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): v[-10:] for k, v in USER_MEMORY.items()}, f)
    except Exception:
        pass


_load_user_memory()
DEFAULT_QUALITY: str = "1080p"
MAX_SIZE_GB: float = 0.0
GLOBAL_FILTER: bool = False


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


async def notify_user(channel_id: int | None, user_id: int | None, text: str):
    if channel_id:
        ch = bot.get_channel(channel_id)
        if ch:
            prefix = f"<@{user_id}> " if user_id else ""
            await ch.send(f"{prefix}{text}")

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
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Referer": QB_URL}) as session:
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


import re as _re


def _parse_size_gb(title: str) -> float:
    m = _re.search(r"(\d+(?:\.\d+)?)\s*(gb|gib|mb|mib)", title.lower())
    if not m:
        return 999.0
    val = float(m.group(1))
    return val / 1024.0 if m.group(2).startswith("m") else val


async def _fetch_stremio_addon(
    session: aiohttp.ClientSession, addon: dict, imdb_id: str, media_type: str, q_low: str, l_low: str, limit: int = 5, skip_filter: bool = False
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
                if skip_filter:
                    other.append({"source": addon.get("name", "Addon"), "title": title, "link": link})
                    continue
                if MAX_SIZE_GB > 0:
                    sz = _parse_size_gb(title)
                    if sz != 999.0 and sz > MAX_SIZE_GB:
                        continue
                item = {"source": addon.get("name", "Addon"), "title": title, "link": link}
                if "2160p" in t_low or "4k" in t_low:
                    four_k.append(item)
                elif "1080p" in t_low:
                    ten_eighty.append(item)
                elif not q_low or q_low in t_low:
                    other.append(item)
            if skip_filter:
                return other[:20]

            def _big_and_small(lst: list[dict]) -> list[dict]:
                if len(lst) <= 2:
                    return lst
                by_sz = sorted(lst, key=lambda x: _parse_size_gb(x["title"]))
                return [by_sz[-1], by_sz[0]]

            if q_low == "1080p" or not q_low:
                picked = _big_and_small(four_k) + _big_and_small(ten_eighty)
                pool = sorted(
                    [x for x in (four_k + ten_eighty) if x not in picked],
                    key=lambda x: _parse_size_gb(x["title"]),
                )
                compressed = [x for x in pool if _parse_size_gb(x["title"]) <= 12.0][:2] or pool[:2]
                matched = (picked + compressed)[:6]
            else:
                matched = sorted(four_k + ten_eighty + other, key=lambda x: _parse_size_gb(x["title"]))[:limit]
    except Exception:
        return []
    return matched[:6]


async def search_stremio_addons(
    imdb_id: str, media_type: str = "movie", quality: str | None = None, language: str | None = None, addon_filter: str | None = None
) -> tuple[list[dict], list[dict]]:
    addons = load_addons()
    if addon_filter:
        af = addon_filter.lower()
        addons = [a for a in addons if af in a.get("name", "").lower()]
    if not addons:
        return [], []
    q_low = (quality or "").lower()
    l_low = (language or "").lower()
    cnc_addons = [a for a in addons if "cncverse" in a.get("name", "").lower() or "cncverse" in a.get("url", "").lower()]
    sel_addons = [a for a in addons if a not in cnc_addons and "selection" in a.get("name", "").lower()]
    other_addons = [a for a in addons if a not in cnc_addons and a not in sel_addons]
    async with aiohttp.ClientSession() as session:
        cnc_batches, sel_batches, other_batches = await asyncio.gather(
            asyncio.gather(*[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 10, skip_filter=True) for a in cnc_addons]),
            asyncio.gather(*[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 6, skip_filter=(not GLOBAL_FILTER) or any(u in a.get("name","").lower() for u in _load_unfiltered())) for a in sel_addons]),
            asyncio.gather(*[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 6, skip_filter=(not GLOBAL_FILTER) or any(u in a.get("name","").lower() for u in _load_unfiltered())) for a in other_addons]),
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
    out = []
    for s in items:
        title = (s.get("title") or "").strip()
        url = s.get("url") or ""
        if not url:
            continue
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
        hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        try:
            async with session.head(url, headers=hdrs, proxy=_proxy_for(url), timeout=3, allow_redirects=True) as r:
                if r.status < 400:
                    return item
        except Exception:
            pass
        try:
            hdrs["Range"] = "bytes=0-0"
            async with session.get(url, headers=hdrs, proxy=_proxy_for(url), timeout=4, allow_redirects=True) as r:
                if r.status < 400 or r.status == 416:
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
    addon_filter: str | None = None,
) -> str:
    imdb_id, title_label = await resolve_imdb_id(query, media_type, year)
    if not imdb_id:
        return f"Could not find IMDb ID for `{query}`."
    stream_id = f"{imdb_id}:{season}:{episode}" if (media_type == "series" and season and episode and ":" not in imdb_id) else imdb_id
    af = (addon_filter or "").lower()
    run_vyse = (not af) or ("vyse" in af) or ("movy" in af)
    (cnc_items, stremio_items), vyse_items = await asyncio.gather(
        search_stremio_addons(stream_id, media_type, quality, language, addon_filter),
        search_vyse_engine(imdb_id, media_type, season, episode, quality, language) if run_vyse else asyncio.sleep(0, result=[]),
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

    uid = CURRENT_USER_ID or 0
    USER_RESULTS[uid] = {}
    def _dl_tag(it: dict) -> str:
        lnk = (it.get("link") or "").lower()
        ttl = (it.get("title") or "").lower()
        if lnk.startswith("magnet:") or ".torrent" in lnk:
            return "[Torrent]"
        if ".m3u8" in lnk or "hls" in ttl:
            return "[HLS]"
        return "[Direct]"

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
            USER_RESULTS[uid][idx] = item
            out.append(f"**{idx}.** {_dl_tag(item)} [{item['source']}] {item['title']}")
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
            USER_RESULTS[uid][idx] = item
            out.append(f"**{idx}.** {_dl_tag(item)} [{item['source']}] {item['title']}")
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
            USER_RESULTS[uid][idx] = item
            out.append(f"**{idx}.** {_dl_tag(item)} [{item['source']}] {item['title']}")
            idx += 1
    else:
        out.append("No streams found across Stremio addons.")

    _save_user_results()
    return "\n".join(out)


async def run_tool(name: str, args: dict) -> str:
    if name == "search_media":
        return await search_media_all(
            args["query"],
            args.get("media_type", "movie"),
            args.get("season"),
            args.get("episode"),
            args.get("quality") or DEFAULT_QUALITY,
            args.get("language"),
            args.get("year"),
            args.get("addon_filter"),
        )
    if name == "download_by_number":
        num = int(args["number"])
        uid = CURRENT_USER_ID or 0
        item = USER_RESULTS.get(uid, {}).get(num)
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
            if len(YTDLP_JOBS) > 10:
                for old_k in [k for k, v in list(YTDLP_JOBS.items())[:-10] if v["done"]]:
                    YTDLP_JOBS.pop(old_k, None)
            job_ch, job_uid = CURRENT_CHANNEL_ID, CURRENT_USER_ID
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
                        await notify_user(job_ch, job_uid, f"✅ Download finished: **{file_base}** → `{target_dir}`")
                    else:
                        await notify_user(job_ch, job_uid, f"❌ Download failed: **{file_base}** ({YTDLP_JOBS[jid]['progress']})")
                finally:
                    YTDLP_JOBS[jid]["done"] = True
            asyncio.create_task(_watch_ytdlp(job_id, proc))
            return f"Started HLS download #{num} with **yt-dlp** (`-N 16`) → `{target_dir}`{sub_note} (check `/status`)"
        stale_ctrl = os.path.join(target_dir, f"{file_base}.mp4.aria2")
        if os.path.exists(stale_ctrl):
            os.remove(stale_ctrl)
        aria_opts = {
            "dir": target_dir,
            "out": f"{file_base}.mp4",
            "allow-overwrite": "true",
            "auto-file-renaming": "false",
            "header": ["User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"],
        }
        if _proxy_for(link):
            aria_opts["all-proxy"] = _proxy_for(link)
        res = await aria2_rpc("aria2.addUri", [[link], aria_opts])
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


async def ask_groq(user_text: str, user_id: int = 0, user_name: str = "User") -> str:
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
        *USER_MEMORY.get(user_id, [])[-6:],
        {"role": "user", "content": f"[{user_name}]: {user_text}"},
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
                reply_txt = msg.get("content") or "No response."
                hist = USER_MEMORY.setdefault(user_id, [])
                hist.append({"role": "user", "content": user_text})
                hist.append({"role": "assistant", "content": reply_txt[:500]})
                _save_user_memory()
                return reply_txt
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
        global CURRENT_USER_ID, CURRENT_CHANNEL_ID
        CURRENT_USER_ID = message.author.id
        CURRENT_CHANNEL_ID = message.channel.id
        async with message.channel.typing():
            reply = await ask_groq(prompt, message.author.id, message.author.display_name)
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
    try:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Referer": QB_URL}) as session:
            await session.post(f"{QB_URL}/api/v2/auth/login", data={"username": QB_USER, "password": QB_PASS}, timeout=5)
            async with session.get(f"{QB_URL}/api/v2/torrents/info?filter=active&limit=5", timeout=5) as qr:
                qitems = await qr.json()
        if qitems:
            lines.append("\n**qBittorrent Downloads:**")
            for t in qitems:
                lines.append(f"- **{t['name'][:40]}**: `{t['progress']*100:.1f}%` ({t['state']})")
    except Exception:
        pass
    await interaction.followup.send("\n".join(lines) if lines else "No active `aria2`, `yt-dlp`, or `qBittorrent` downloads.")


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


@bot.tree.command(name="filter_on", description="Enable quality and size filtering for all Stremio addons")
async def filter_on_cmd(interaction: discord.Interaction):
    global GLOBAL_FILTER
    GLOBAL_FILTER = True
    await interaction.response.send_message("Filtering **ENABLED** for all Stremio addons.")


@bot.tree.command(name="filter_off", description="Disable quality and size filtering for all Stremio addons")
async def filter_off_cmd(interaction: discord.Interaction):
    global GLOBAL_FILTER
    GLOBAL_FILTER = False
    await interaction.response.send_message("Filtering **DISABLED** for all Stremio addons (raw results).")


@bot.tree.command(name="addon_unfilter", description="Toggle raw unfiltered search for one Stremio addon")
@app_commands.describe(addon="Addon name (e.g. Comet, SELection)", remove="Set True to re-enable filtering for this addon")
async def addon_unfilter_cmd(interaction: discord.Interaction, addon: str, remove: bool = False):
    items = _load_unfiltered()
    key = addon.strip().lower()
    if remove:
        items = [x for x in items if x != key]
        _save_unfiltered(items)
        await interaction.response.send_message(f"Re-enabled filtering for **`{addon}`**.")
    else:
        if key not in items:
            items.append(key)
            _save_unfiltered(items)
        await interaction.response.send_message(f"Disabled filtering for **`{addon}`** (returns raw results).")


@bot.tree.command(name="addon_search", description="Search a single specific addon by name for one task")
@app_commands.describe(addon="Addon name (e.g. Comet, SELection, CNCVerse, Vyse)", query="Movie or show title", media_type="movie or series")
@app_commands.choices(media_type=[
    app_commands.Choice(name="movie", value="movie"),
    app_commands.Choice(name="series", value="series"),
])
async def addon_search_cmd(interaction: discord.Interaction, addon: str, query: str, media_type: str = "movie"):
    global CURRENT_USER_ID, CURRENT_CHANNEL_ID
    CURRENT_USER_ID = interaction.user.id
    CURRENT_CHANNEL_ID = interaction.channel_id
    await interaction.response.defer(thinking=True)
    res = await search_media_all(query, media_type, quality=DEFAULT_QUALITY, addon_filter=addon)
    res += "\n\nReply with the number to download."
    chunk = ""
    sent_first = False
    for line in res.splitlines(keepends=True):
        if len(chunk) + len(line) > 1900:
            if not sent_first:
                await interaction.followup.send(chunk)
                sent_first = True
            else:
                await interaction.channel.send(chunk)
            chunk = line
        else:
            chunk += line
    if chunk:
        if not sent_first:
            await interaction.followup.send(chunk)
        else:
            await interaction.channel.send(chunk)


@bot.tree.command(name="max_size", description="Set max file size in GB for search results (0 = no limit)")
@app_commands.describe(gb="Maximum size in GB (e.g. 5, 10, or 0 for unlimited)")
async def max_size_cmd(interaction: discord.Interaction, gb: float):
    global MAX_SIZE_GB
    MAX_SIZE_GB = max(0.0, gb)
    msg = "unlimited" if MAX_SIZE_GB == 0 else f"{MAX_SIZE_GB:g} GB"
    await interaction.response.send_message(f"Max file size filter set to **`{msg}`**.")


@bot.tree.command(name="quality", description="Set default quality filter for searches")
@app_commands.describe(mode="Quality filter (1080p = 4K+1080p, 4k = 4K only, 720p, all)")
@app_commands.choices(mode=[
    app_commands.Choice(name="1080p+ (4K & 1080p)", value="1080p"),
    app_commands.Choice(name="4K / 2160p only", value="4k"),
    app_commands.Choice(name="720p", value="720p"),
    app_commands.Choice(name="All qualities", value="all"),
])
async def quality_cmd(interaction: discord.Interaction, mode: str):
    global DEFAULT_QUALITY
    DEFAULT_QUALITY = "" if mode == "all" else mode
    await interaction.response.send_message(f"Default quality filter set to **`{mode}`**.")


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



import shutil as _shutil


@bot.tree.command(name="disk", description="Check free VPS local storage and rclone Drive mount")
async def disk_cmd(interaction: discord.Interaction):
    total, used, free = _shutil.disk_usage("/srv/media")
    gb = 1024 ** 3
    msg = f"**VPS Local (`/srv/media`):** {free/gb:.1f} GB free / {total/gb:.1f} GB total ({used/total*100:.0f}% used)"
    if os.path.ismount("/srv/media/cloud"):
        ct, cu, cf = _shutil.disk_usage("/srv/media/cloud")
        msg += f"\n**rclone Cloud (`Steamx:`):** {cf/gb:.1f} GB free / {ct/gb:.1f} GB total"
    await interaction.response.send_message(msg)


@bot.tree.command(name="delete", description="Delete a movie or show folder from /srv/media")
@app_commands.describe(title="Folder name (or partial name) to delete")
async def delete_cmd(interaction: discord.Interaction, title: str):
    q = title.lower().strip()
    matches = []
    for base in ("/srv/media/movies", "/srv/media/shows", "/srv/media/cloud/movies", "/srv/media/cloud/shows"):
        if not os.path.exists(base):
            continue
        for name in os.listdir(base):
            if q in name.lower():
                matches.append(os.path.join(base, name))
    if not matches:
        await interaction.response.send_message(f"No folder matching `{title}` found.")
        return
    if len(matches) > 1:
        await interaction.response.send_message("Multiple matches found, be more specific:\n" + "\n".join(f"- `{m}`" for m in matches[:10]))
        return
    target = matches[0]
    _shutil.rmtree(target) if os.path.isdir(target) else os.remove(target)
    await trigger_jellyfin_scan()
    await interaction.response.send_message(f"Deleted `{target}` and triggered Jellyfin scan.")


@bot.tree.command(name="queue", description="Show qBittorrent-nox torrents")
async def queue_cmd(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)
    try:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Referer": QB_URL}) as session:
            await session.post(f"{QB_URL}/api/v2/auth/login", data={"username": QB_USER, "password": QB_PASS}, timeout=8)
            async with session.get(f"{QB_URL}/api/v2/torrents/info?limit=10", timeout=8) as r:
                items = await r.json()
        if not items:
            await interaction.followup.send("No torrents in qBittorrent.")
            return
        lines = [f"- **{t['name'][:45]}**: `{t['progress']*100:.1f}%` ({t['state']})" for t in items[:10]]
        await interaction.followup.send("\n".join(lines))
    except Exception as e:
        await interaction.followup.send(f"qBittorrent error: `{e}`")


@bot.tree.command(name="pause", description="Pause an active aria2 download by GID")
@app_commands.describe(gid="aria2 GID from /status")
async def pause_cmd(interaction: discord.Interaction, gid: str):
    res = await aria2_rpc("aria2.pause", [gid.strip()])
    await interaction.response.send_message(f"Paused `{gid}`: `{res}`")


@bot.tree.command(name="resume", description="Resume a paused aria2 download by GID")
@app_commands.describe(gid="aria2 GID")
async def resume_cmd(interaction: discord.Interaction, gid: str):
    res = await aria2_rpc("aria2.unpause", [gid.strip()])
    await interaction.response.send_message(f"Resumed `{gid}`: `{res}`")


@bot.tree.command(name="sub_search", description="Fetch English/custom subtitle for an existing movie folder")
@app_commands.describe(title="Movie title", lang="Language code (eng, tel, hin)")
async def sub_search_cmd(interaction: discord.Interaction, title: str, lang: str = "eng"):
    await interaction.response.defer(thinking=True)
    imdb_id, label = await resolve_imdb_id(title, "movie")
    if not imdb_id:
        await interaction.followup.send(f"Could not find `{title}`.")
        return
    sub_url = None
    async with aiohttp.ClientSession() as session:
        async with session.get(f"https://opensubtitles-v3.strem.io/subtitles/movie/{imdb_id}.json", timeout=8) as r:
            if r.status == 200:
                for sub in (await r.json()).get("subtitles", []):
                    if lang.lower() in (sub.get("lang") or "").lower() and sub.get("url"):
                        sub_url = sub["url"]
                        break
    if not sub_url:
        await interaction.followup.send(f"No `{lang}` subtitle found for **{label}**.")
        return
    clean_name = "".join(c for c in label if c.isalnum() or c in " ()-_.").strip()
    dest_dir = os.path.join("/srv/media/movies", clean_name)
    os.makedirs(dest_dir, exist_ok=True)
    sub_path = os.path.join(dest_dir, f"{clean_name}.{lang[:2]}.srt")
    async with aiohttp.ClientSession() as session:
        async with session.get(sub_url, timeout=10) as sr:
            if sr.status == 200:
                open(sub_path, "wb").write(await sr.read())
    await trigger_jellyfin_scan()
    await interaction.followup.send(f"Saved subtitle to `{sub_path}`.")


@bot.tree.command(name="jellyfin_scan", description="Trigger an instant Jellyfin library scan")
async def jellyfin_scan_cmd(interaction: discord.Interaction):
    await trigger_jellyfin_scan()
    await interaction.response.send_message("Triggered Jellyfin library scan.")


@bot.tree.command(name="recent", description="Show latest items added to Jellyfin")
async def recent_cmd(interaction: discord.Interaction):
    if not JELLYFIN_API_KEY:
        await interaction.response.send_message("`JELLYFIN_API_KEY` not set.")
        return
    await interaction.response.defer(thinking=True)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{JELLYFIN_URL}/Items/Latest?Limit=8",
                headers={"X-Emby-Token": JELLYFIN_API_KEY},
                timeout=8,
            ) as r:
                items = await r.json()
        lines = [f"- **{it.get('Name')}** ({it.get('ProductionYear', '')})" for it in items]
        await interaction.followup.send("\n".join(lines) if lines else "No recent items.")
    except Exception as e:
        await interaction.followup.send(f"Jellyfin error: `{e}`")


@bot.tree.command(name="services", description="Check status and RAM usage of all VPS services")
async def services_cmd(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)
    svcs = ["jellyfin", "rclone-cloud", "qbittorrent-nox", "media-bot", "aria2", "wireproxy", "ariang"]
    lines = []
    for s in svcs:
        proc = await asyncio.create_subprocess_exec("systemctl", "is-active", s, stdout=asyncio.subprocess.PIPE)
        out, _ = await proc.communicate()
        st = out.decode().strip()
        proc2 = await asyncio.create_subprocess_exec("systemctl", "show", s, "-p", "MemoryCurrent", "--value", stdout=asyncio.subprocess.PIPE)
        out2, _ = await proc2.communicate()
        val = out2.decode().strip()
        mb = f"{int(val)/1048576:.1f} MiB" if val.isdigit() else "-"
        lines.append(f"- `{s}`: **{st}** ({mb})")
    await interaction.followup.send("\n".join(lines))


@bot.tree.command(name="speedtest", description="Quick VPS network and wireproxy health check")
async def speedtest_cmd(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)
    async with aiohttp.ClientSession() as session:
        t0 = datetime.now()
        async with session.get("https://speed.cloudflare.com/__down?bytes=5000000", timeout=15) as r:
            data = await r.read()
        dt = (datetime.now() - t0).total_seconds()
        mbps = (len(data) * 8 / 1e6) / max(dt, 0.01)
        warp_ok = "offline"
        if VPN_PROXY_URL:
            try:
                async with session.get("https://ifconfig.me", proxy=VPN_PROXY_URL, timeout=6) as wr:
                    if wr.status == 200:
                        warp_ok = "online"
            except Exception:
                pass
    await interaction.followup.send(f"**VPS Speed:** `{mbps:.1f} Mbps` | **WARP Proxy:** `{warp_ok}`")


if __name__ == "__main__":
    if not DISCORD_TOKEN or DISCORD_TOKEN == "PUT_YOUR_DISCORD_BOT_TOKEN_HERE":
        raise SystemExit("Set DISCORD_TOKEN in /home/ubuntu/media-bot/.env first.")
    bot.run(DISCORD_TOKEN)
