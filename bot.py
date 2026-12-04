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

ADDONS_FILE = "/home/ubuntu/media-bot/addons.json"
NUVIO_FILE = "/home/ubuntu/media-bot/nuvio_plugins.json"
LAST_RESULTS: dict[int, dict[str, str]] = {}

DEST_DIRS = {
    "downloads": "/srv/media/downloads",
    "movies": "/srv/media/movies",
    "shows": "/srv/media/shows",
}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_media",
            "description": "Search for a movie or series by title (e.g. 'Inception' or 'Breaking Bad') across Stremio addons and Nuvio plugins.",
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
        async with session.get(url, timeout=12) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
            for s in data.get("streams", [])[:50]:
                name_part = (s.get("name") or "").replace("\n", " | ").strip()
                desc_part = (s.get("description") or s.get("title") or "").replace("\n", " | ").strip()
                title = f"{name_part} — {desc_part}".strip(" —") or "Unknown"
                info_hash = s.get("infoHash", "")
                link = f"magnet:?xt=urn:btih:{info_hash}" if info_hash else s.get("url", "")
                if not link:
                    continue
                t_low = title.lower()
                q_ok = True
                if q_low == "1080p":
                    q_ok = any(k in t_low for k in ("1080p", "2160p", "4k"))
                elif q_low:
                    q_ok = q_low in t_low
                l_ok = (not l_low) or (l_low in t_low)
                if q_ok and l_ok:
                    matched.append({"source": addon.get("name", "Addon"), "title": title, "link": link})
    except Exception:
        return []
    return matched[:limit]


async def search_stremio_addons(
    imdb_id: str, media_type: str = "movie", quality: str | None = None, language: str | None = None
) -> list[dict]:
    addons = load_addons()
    if not addons:
        return []
    q_low = (quality or "").lower()
    l_low = (language or "").lower()
    sel_addons = [a for a in addons if "selection" in a.get("name", "").lower()]
    other_addons = [a for a in addons if "selection" not in a.get("name", "").lower()]
    async with aiohttp.ClientSession() as session:
        sel_batches = await asyncio.gather(
            *[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 20) for a in sel_addons]
        )
        other_batches = await asyncio.gather(
            *[_fetch_stremio_addon(session, a, imdb_id, media_type, q_low, l_low, 5) for a in other_addons]
        )
    return [item for batch in sel_batches for item in batch] + [item for batch in other_batches for item in batch]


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


async def _run_nuvio_plugin(
    p: dict, imdb_id: str, media_type: str, season: int | None, episode: int | None, q_low: str, l_low: str
) -> list[dict]:
    cmd = ["node", "/home/ubuntu/media-bot/nuvio_runner.js", p["path"], imdb_id, media_type]
    if season and episode:
        cmd.extend([str(season), str(episode)])
    matched = []
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        items = json.loads(stdout.decode() or "[]")
        for s in items[:20]:
            title = s.get("name", s.get("title", "Nuvio Stream")).replace("\n", " | ")
            url = s.get("url", "")
            if not url:
                continue
            t_low = title.lower()
            q_ok = True
            if q_low == "1080p":
                q_ok = any(k in t_low for k in ("1080p", "2160p", "4k"))
            elif q_low:
                q_ok = q_low in t_low
            l_ok = (not l_low) or (l_low in t_low)
            if q_ok and l_ok:
                matched.append({"source": f"Nuvio:{p['name']}", "title": title, "link": url})
    except Exception:
        return []
    return matched[:5]


async def search_nuvio_plugins(
    imdb_id: str,
    media_type: str = "movie",
    season: int | None = None,
    episode: int | None = None,
    quality: str | None = None,
    language: str | None = None,
) -> list[dict]:
    if not os.path.exists(NUVIO_FILE):
        return []
    try:
        with open(NUVIO_FILE, "r", encoding="utf-8") as f:
            plugins = json.load(f)
    except Exception:
        return []
    if not plugins:
        return []
    q_low = (quality or "").lower()
    l_low = (language or "").lower()
    batches = await asyncio.gather(
        *[_run_nuvio_plugin(p, imdb_id, media_type, season, episode, q_low, l_low) for p in plugins]
    )
    return [item for batch in batches for item in batch]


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
    stremio_items, nuvio_items = await asyncio.gather(
        search_stremio_addons(stream_id, media_type, quality, language),
        search_nuvio_plugins(imdb_id, media_type, season, episode, quality, language),
    )
    LAST_RESULTS.clear()
    out = [f"**{title_label}** (`{stream_id}`)"]
    idx = 1
    out.append("\n**Stremio Addons:**")
    if stremio_items:
        for item in stremio_items:
            LAST_RESULTS[idx] = item
            out.append(f"**{idx}.** [{item['source']}] {item['title']}")
            idx += 1
    else:
        out.append("No streams found across Stremio addons.")

    out.append("\n**Nuvio Plugins:**")
    if nuvio_items:
        for item in nuvio_items:
            LAST_RESULTS[idx] = item
            out.append(f"**{idx}.** [{item['source']}] {item['title']}")
            idx += 1
    else:
        out.append("No streams found across Nuvio plugins.")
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
        save_dir = DEST_DIRS.get(args.get("folder", "movies"), DEST_DIRS["movies"])
        link = item["link"]
        if link.startswith("magnet:"):
            ok = await qb_add_torrent(link, save_dir)
            return f"Started torrent #{num} in qBittorrent (`{save_dir}`)" if ok else "Failed to add torrent."
        res = await aria2_rpc("aria2.addUri", [[link], {"dir": save_dir}])
        return f"Started download #{num} in aria2 (`{save_dir}`): {json.dumps(res)}"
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
                "to use tools: search_media (search any movie/series by title across Stremio/Nuvio), download_direct (aria2), "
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


@bot.tree.command(name="status", description="Show active aria2 downloads")
async def status(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)
    res = await aria2_rpc("aria2.tellActive", [])
    items = res.get("result", [])
    if not items:
        await interaction.followup.send("No active `aria2` downloads.")
        return
    lines = []
    for item in items[:10]:
        total = int(item.get("totalLength", 0))
        done = int(item.get("completedLength", 0))
        pct = f"{(done / total * 100):.1f}%" if total > 0 else "0%"
        speed_mb = int(item.get("downloadSpeed", 0)) / (1024 * 1024)
        lines.append(f"- `{item.get('gid')}`: {pct} ({speed_mb:.2f} MB/s)")
    await interaction.followup.send("\n".join(lines))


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


@bot.tree.command(name="nuvio_add", description="Add a Nuvio JS plugin by raw .js URL")
@app_commands.describe(name="Short plugin name", url="Raw .js URL of the Nuvio plugin")
async def nuvio_add(interaction: discord.Interaction, name: str, url: str):
    await interaction.response.defer(thinking=True)
    os.makedirs("/home/ubuntu/media-bot/nuvio_plugins", exist_ok=True)
    safe_name = "".join(c for c in name if c.isalnum() or c in "-_") or "plugin"
    dest = f"/home/ubuntu/media-bot/nuvio_plugins/{safe_name}.js"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url.strip(),
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=15,
            ) as resp:
                if resp.status != 200:
                    await interaction.followup.send(f"Failed to download plugin (HTTP {resp.status}).")
                    return
                code = await resp.text()
        with open(dest, "w", encoding="utf-8") as f:
            f.write(code)
    except Exception as e:
        await interaction.followup.send(f"Error downloading plugin: `{e}`")
        return

    plugins = []
    if os.path.exists(NUVIO_FILE):
        with open(NUVIO_FILE, "r", encoding="utf-8") as f:
            plugins = json.load(f)
    plugins = [p for p in plugins if p["name"] != safe_name]
    plugins.append({"name": safe_name, "url": url.strip(), "path": dest})
    with open(NUVIO_FILE, "w", encoding="utf-8") as f:
        json.dump(plugins, f, indent=2)
    await interaction.followup.send(f"Added Nuvio plugin **{safe_name}**.")


@bot.tree.command(name="nuvio_list", description="List installed Nuvio JS plugins")
async def nuvio_list(interaction: discord.Interaction):
    if not os.path.exists(NUVIO_FILE):
        await interaction.response.send_message("No Nuvio plugins installed. Use `/nuvio_add <name> <url>`.")
        return
    with open(NUVIO_FILE, "r", encoding="utf-8") as f:
        plugins = json.load(f)
    if not plugins:
        await interaction.response.send_message("No Nuvio plugins installed.")
        return
    await interaction.response.send_message("\n".join(f"- **{p['name']}**: `{p['url']}`" for p in plugins))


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
