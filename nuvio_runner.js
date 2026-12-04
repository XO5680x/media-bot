const fs = require("fs");
const path = require("path");

async function main() {
  const [pluginPath, imdbId, mediaType = "movie", season, episode] = process.argv.slice(2);
  if (!pluginPath || !imdbId) {
    console.log(JSON.stringify([]));
    return;
  }
  const absPath = path.resolve(pluginPath);
  const mod = require(absPath);
  const fn = mod.getStreams || (mod.default && mod.default.getStreams);
  if (typeof fn !== "function") {
    console.log(JSON.stringify([]));
    return;
  }
  const s = season ? Number(season) : undefined;
  const e = episode ? Number(episode) : undefined;
  const res = await fn(imdbId, mediaType, s, e);
  console.log(JSON.stringify(Array.isArray(res) ? res.slice(0, 5) : []));
}

main().catch(() => {
  console.log(JSON.stringify([]));
});
