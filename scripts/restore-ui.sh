#!/usr/bin/env bash
set -euo pipefail

WEB_DIR="/usr/share/jellyfin/web"

mkdir -p "${WEB_DIR}/ui"
if [[ -d "${WEB_DIR}/abyss" ]]; then
  cp -f "${WEB_DIR}/abyss/spotlight.html" "${WEB_DIR}/abyss/spotlight.css" "${WEB_DIR}/abyss/spotlight-loader.js" "${WEB_DIR}/ui/"
  chmod a+r "${WEB_DIR}/ui/spotlight"*
fi

python3 - <<'PY'
import re

p = "/usr/share/jellyfin/web/index.html"
h = open(p, "r", encoding="utf-8").read()

if "spotlight-loader.js" not in h:
    h = h.replace("</body>", '<script src="ui/spotlight-loader.js" data-abyss-spotlight></script></body>', 1)

h = re.sub(r'<style id="hide-top-logo">.*?</style>', '', h, flags=re.S)
style = '<style id="hide-top-logo">body:has(#loginPage:not(.hide)) .skinHeader, body:has(#loginPage) .pageTitle, .pageTitleWithDefaultLogo, .pageTitleWithLogo, .imgLogoIcon { display: none !important; visibility: hidden !important; background-image: none !important; }</style>'
h = h.replace("</body>", style + "</body>", 1)

if "force-backdrops" not in h:
    script = '<script id="force-backdrops">(function(){try{localStorage.setItem("enableBackdrops","true");localStorage.setItem("preferFmp4HlsContainer","true");for(var i=0;i<localStorage.length;i++){var k=localStorage.key(i);if(k&&k.endsWith("-enableBackdrops"))localStorage.setItem(k,"true");}}catch(e){}})();</script>'
    h = h.replace("</head>", script + "</head>", 1)

open(p, "w", encoding="utf-8").write(h)

b = "/usr/share/jellyfin/web/main.jellyfin.bundle.js"
s = open(b, "r", encoding="utf-8").read()
if 'this.get("enableBackdrops",!1),!1)' in s:
    s = s.replace('this.get("enableBackdrops",!1),!1)', 'this.get("enableBackdrops",!1),!0)', 1)
    open(b, "w", encoding="utf-8").write(s)
PY

systemctl restart ferrofin
echo "Ferrofin UI overlays (Abyss Spotlight + hidden login logo + Backdrops ON) restored!"
