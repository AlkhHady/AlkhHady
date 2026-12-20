#!/usr/bin/env python3
"""
Generates every SVG used by README.md (dark + light variants).

  python scripts/generate.py --photo path/to/photo.jpg   # first time / new photo
  python scripts/generate.py                              # refresh stats (used by GitHub Actions)
  python scripts/generate.py --offline                    # rebuild from data/stats.json, no network

The photo is only needed to (re)build the banner. Its pixel grid is cached in
data/banner.json, so the raw photo never has to be committed.
"""
import datetime as dt
import hashlib
import html
import json
import math
import os
import re
import sys
import textwrap
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
USER = CFG["username"]
OUT = ROOT / "assets"
STATS_CACHE = ROOT / "data" / "stats.json"
BANNER_CACHE = ROOT / "data" / "banner.json"
ICON_DIR = Path(__file__).resolve().parent / "icons"

FONT = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
W = 900

# ----------------------------------------------------------------------------
# Themes (blue). levels[0] = empty cell ... levels[4] = brightest
# ----------------------------------------------------------------------------
THEMES = {
    "dark": dict(
        text="#e6edf3", muted="#8b949e", border="#30363d", accent="#3b82f6", accent2="#7db4ff",
        levels=["#161b22", "#0b2a5c", "#1d4ed8", "#3b82f6", "#93c5fd"], invert=False,
    ),
    "light": dict(
        text="#1f2328", muted="#59636e", border="#d0d7de", accent="#1d4ed8", accent2="#1e40af",
        levels=["#eaeef2", "#bfdbfe", "#60a5fa", "#2563eb", "#1e3a8a"], invert=True,
    ),
}

BASE_CSS = (
    "text{font-family:" + FONT + "}"
    "@keyframes pop{0%{opacity:0}4%{opacity:1}90%{opacity:1}97%{opacity:0}100%{opacity:0}}"
    "@keyframes blink{0%,49%{opacity:1}50%,100%{opacity:0}}"
    ".p{animation:pop 14s ease-in-out infinite both}"
    ".b{animation:blink 1.1s steps(1) infinite}"
    "@media (prefers-reduced-motion:reduce){.p,.b{animation:none}}"
)


def esc(s):
    return html.escape(str(s), quote=True)


def svg(w, h, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img">'
        f"<style>{BASE_CSS}</style>{body}</svg>"
    )


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
def http_get(url, accept=None):
    headers = {"User-Agent": "readme-generator"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def api(path, accept=None):
    return json.loads(http_get("https://api.github.com" + path, accept))


def parse_contributions(page):
    tips = {}
    for m in re.finditer(r'<tool-tip[^>]*\bfor="([^"]+)"[^>]*>(.*?)</tool-tip>', page, re.S):
        n = re.match(r"\s*(\d+)\s+contribution", m.group(2))
        tips[m.group(1)] = int(n.group(1)) if n else 0
    days = []
    for tag in re.findall(r"<td[^>]*data-date=[^>]*>", page):
        date = re.search(r'data-date="([\d-]+)"', tag).group(1)
        lvl = int(re.search(r'data-level="(\d)"', tag).group(1))
        cid = re.search(r'\bid="([^"]+)"', tag).group(1)
        days.append({"date": date, "level": lvl, "count": tips.get(cid, 0)})
    days.sort(key=lambda d: d["date"])
    return days


def streaks(days):
    cur_len, cur_end, i = 0, None, len(days) - 1
    if i >= 0 and days[i]["count"] == 0:  # today may still be empty
        i -= 1
    j = i
    while j >= 0 and days[j]["count"] > 0:
        cur_len += 1
        j -= 1
    cur = (cur_len, days[j + 1]["date"] if cur_len else None, days[i]["date"] if cur_len else None)
    best = (0, None, None)
    run = 0
    for k, d in enumerate(days):
        if d["count"] > 0:
            run += 1
            if run > best[0]:
                best = (run, days[k - run + 1]["date"], d["date"])
        else:
            run = 0
    return cur, best


def fetch_stats():
    s = {}
    page = http_get(f"https://github.com/users/{USER}/contributions")
    days = parse_contributions(page)
    if not days:
        raise RuntimeError("could not parse contribution calendar")
    s["days"] = days
    s["total"] = sum(d["count"] for d in days)
    cur, best = streaks(days)
    s["current"], s["longest"] = list(cur), list(best)

    def attempt(key, fn):
        try:
            s[key] = fn()
        except Exception as e:  # keep going, fall back to cache later
            print(f"  ! {key}: {e}")

    attempt("commits", lambda: api(f"/search/commits?q=author:{USER}&per_page=1",
                                   "application/vnd.github.cloak-preview")["total_count"])
    attempt("prs", lambda: api(f"/search/issues?q=type:pr+author:{USER}&per_page=1")["total_count"])
    attempt("issues", lambda: api(f"/search/issues?q=type:issue+author:{USER}&per_page=1")["total_count"])

    try:
        repos = api(f"/users/{USER}/repos?per_page=100&type=owner")
        own = [r for r in repos if not r["fork"]]
        s["repos"] = len(own)
        s["stars"] = sum(r["stargazers_count"] for r in own)
        s["repo_info"] = {r["name"]: {"language": r["language"], "stars": r["stargazers_count"],
                                      "description": r["description"]} for r in own}
        langs = {}
        try:
            for r in own:
                for k, v in api(f"/repos/{USER}/{r['name']}/languages").items():
                    langs[k] = langs.get(k, 0) + v
        except Exception as e:
            print(f"  ! language bytes: {e} (using primary language per repo)")
            langs = {}
            for r in own:
                if r["language"]:
                    langs[r["language"]] = langs.get(r["language"], 0) + 1
        s["languages"] = langs
    except Exception as e:
        print(f"  ! repos: {e}")
    s["updated"] = dt.date.today().isoformat()
    return s


def load_stats(offline):
    cache = json.loads(STATS_CACHE.read_text()) if STATS_CACHE.exists() else {}
    if offline:
        return cache
    try:
        fresh = fetch_stats()
    except Exception as e:
        print(f"! could not fetch data ({e}); using cache")
        return cache
    merged = {**cache, **fresh}
    write(STATS_CACHE, json.dumps(merged, indent=1))
    return merged


# ----------------------------------------------------------------------------
# Banner grids (photo -> pixel grid, name -> pixel grid)
# ----------------------------------------------------------------------------
def build_banner_grids(photo_path):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

    cols, rows = 52, 64
    im = Image.open(photo_path).convert("L").crop(tuple(CFG["photo_crop"]))
    im = ImageOps.autocontrast(im, cutoff=1).filter(ImageFilter.GaussianBlur(1.4))
    im = im.point(lambda v: int(255 * ((v / 255.0) ** 0.8)))
    # subject mask: polygon (in crop coordinates) to cut the head out of the busy background
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).polygon([tuple(p) for p in CFG["photo_mask"]], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(5))
    im = im.resize((cols, rows), Image.LANCZOS)
    mask = mask.resize((cols, rows), Image.LANCZOS)
    photo = [[[round(im.getpixel((x, y)) / 255.0, 3), round(mask.getpixel((x, y)) / 255.0, 3)]
              for x in range(cols)] for y in range(rows)]

    font = None
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/Library/Fonts/Arial Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"):
        if Path(p).exists():
            font = ImageFont.truetype(p, 220)
            break
    if font is None:
        raise SystemExit("No bold TrueType font found for the banner name.")
    text = CFG["name"]
    bb = font.getbbox(text)
    t = Image.new("L", (bb[2] - bb[0] + 40, bb[3] - bb[1] + 40), 0)
    ImageDraw.Draw(t).text((20 - bb[0], 20 - bb[1]), text, font=font, fill=255)
    t = t.crop(t.getbbox())
    max_cols = 86  # keep the name inside the banner
    trows = max(8, min(14, int(max_cols * t.height / t.width)))
    tcols = max(1, round(trows * t.width / t.height))
    t = t.resize((tcols, trows), Image.LANCZOS)
    name = [[1 if t.getpixel((x, y)) > 105 else 0 for x in range(tcols)] for y in range(trows)]
    data = {"photo": photo, "name": name}
    write(BANNER_CACHE, json.dumps(data))
    return data


def level_of(v):
    return 0 if v < 0.14 else 1 if v < 0.34 else 2 if v < 0.54 else 3 if v < 0.74 else 4


def banner_svg(t, g):
    photo, name = g["photo"], g["name"]
    rows, cols = len(photo), len(photo[0])
    pitch, cell = 5, 4
    px0, py0 = 10, 8
    parts = []
    for x in range(cols):
        rects = []
        for y in range(rows):
            b, f = photo[y][x]
            v = f * (max(1 - b, 0.2) if t["invert"] else max(b, 0.22))
            fill = t["levels"][level_of(v)]
            rects.append(f'<rect x="{px0 + x * pitch}" y="{py0 + y * pitch}" width="{cell}" height="{cell}" rx="1" fill="{fill}"/>')
        parts.append(f'<g class="p" style="animation-delay:{x * 0.025:.2f}s">{"".join(rects)}</g>')

    n_rows, n_cols = len(name), len(name[0])
    npitch = min(9, 590 // n_cols)
    ncell = npitch - 1
    nx0, ny0 = 300, 22
    import random
    rnd = random.Random(7)
    for x in range(n_cols):
        rects = []
        for y in range(n_rows):
            if name[y][x]:
                lvl = 4 if rnd.random() < 0.12 else 3
                fill = t["levels"][lvl] if not t["invert"] else t["levels"][3 if lvl == 4 else 3]
            else:
                fill = t["levels"][0]
            rects.append(f'<rect x="{nx0 + x * npitch}" y="{ny0 + y * npitch}" width="{ncell}" height="{ncell}" rx="1" fill="{fill}"/>')
        parts.append(f'<g class="p" style="animation-delay:{0.6 + x * 0.02:.2f}s">{"".join(rects)}</g>')

    ty = ny0 + n_rows * npitch + 36
    site = CFG["website"].replace("https://", "").replace("http://", "")
    parts.append(
        f'<text x="{nx0}" y="{ty}" font-size="12" fill="{t["muted"]}">$ whoami</text>'
        f'<text x="{nx0}" y="{ty + 26}" font-size="15" font-weight="bold" fill="{t["text"]}">{esc(CFG["tagline"])}</text>'
        f'<text x="{nx0}" y="{ty + 48}" font-size="12.5" fill="{t["muted"]}">{esc(CFG["focus"])}</text>'
        f'<text x="{nx0}" y="{ty + 76}" font-size="12.5" fill="{t["accent"]}">@{esc(USER)}  ·  {esc(site)}'
        f'<tspan class="b" dx="6" fill="{t["accent"]}">█</tspan></text>'
    )
    h = py0 + rows * pitch + 4
    return svg(W, h, "".join(parts))


# ----------------------------------------------------------------------------
# Section pieces
# ----------------------------------------------------------------------------
def heading_svg(t, label, cmd):
    cx = 20 + len(label) * 9.2 + 14
    body = (
        f'<rect x="2" y="12" width="10" height="10" rx="2" fill="{t["accent"]}"/>'
        f'<text x="20" y="22" font-size="15" font-weight="bold" fill="{t["text"]}">{esc(label)}</text>'
        f'<text x="{cx:.0f}" y="22" font-size="12" fill="{t["muted"]}">{esc(cmd)}</text>'
    )
    return svg(W, 34, body)


def fake_hash(s):
    return hashlib.sha1(s.encode()).hexdigest()[:7]


def about_svg(t):
    items = CFG["about"]
    pitch, y0 = 32, 22
    h = y0 + pitch * (len(items) - 1) + 24
    body = [f'<line x1="20" y1="{y0}" x2="20" y2="{y0 + pitch * (len(items) - 1)}" stroke="{t["accent"]}" stroke-width="2"/>']
    for i, (msg,) in enumerate(items):
        y = y0 + i * pitch
        delay = f'style="animation-delay:{i * 0.18:.2f}s"'
        if i == 0:
            node = f'<circle cx="20" cy="{y}" r="6" fill="none" stroke="{t["accent"]}" stroke-width="2.5"/>'
            head = f'<tspan dx="10" font-weight="bold" fill="{t["accent"]}">(HEAD → main)</tspan>'
        else:
            node = f'<circle cx="20" cy="{y}" r="5" fill="{t["accent"]}"/>'
            head = ""
        body.append(
            f'<g class="p" {delay}>{node}'
            f'<text x="44" y="{y + 4}" font-size="12.5"><tspan fill="{t["muted"]}">{fake_hash(msg)}</tspan>{head}'
            f'<tspan dx="10" fill="{t["text"]}" font-weight="bold">{esc(msg)}</tspan></text></g>'
        )
    return svg(W, h, "".join(body))


def icon_path(name):
    s = (ICON_DIR / f"{name}.svg").read_text()
    return re.search(r'<path d="([^"]+)"', s).group(1)


def stack_svg(t):
    items = CFG["stack"]
    per_row, px, py, tile = 8, 112, 96, 56
    rows = math.ceil(len(items) / per_row)
    h = rows * py + 8
    body = []
    for i, it in enumerate(items):
        r, c = divmod(i, per_row)
        x, y = 28 + c * px, 6 + r * py
        if "icon" in it:
            inner = (f'<svg x="{x + 14}" y="{y + 14}" width="28" height="28" viewBox="0 0 24 24">'
                     f'<path d="{icon_path(it["icon"])}" fill="{t["accent2"]}"/></svg>')
        else:
            inner = (f'<text x="{x + tile / 2}" y="{y + tile / 2 + 5}" text-anchor="middle" font-size="14" '
                     f'font-weight="bold" fill="{t["accent2"]}">{esc(it["glyph"])}</text>')
        body.append(
            f'<g class="p" style="animation-delay:{i * 0.06:.2f}s">'
            f'<rect x="{x}" y="{y}" width="{tile}" height="{tile}" rx="10" fill="{t["levels"][0]}" stroke="{t["border"]}"/>'
            f'{inner}'
            f'<text x="{x + tile / 2}" y="{y + tile + 18}" text-anchor="middle" font-size="11" fill="{t["muted"]}">{esc(it["name"])}</text></g>'
        )
    return svg(W, h, "".join(body))


def bar_rows(v):
    return 0 if v <= 0 else min(14, 1 + round(math.log2(v + 1) * 1.9))


def waffle_alloc(langs, total_cells=60):
    tot = sum(langs.values()) or 1
    items = sorted(langs.items(), key=lambda kv: -kv[1])[:5]
    tot = sum(v for _, v in items)
    raw = [(k, v / tot * total_cells) for k, v in items]
    cells = {k: int(r) for k, r in raw}
    left = total_cells - sum(cells.values())
    for k, r in sorted(raw, key=lambda kr: -(kr[1] - int(kr[1])))[:left]:
        cells[k] += 1
    return [(k, cells[k], v / tot * 100) for k, v in items]


def stats_svg(t, s):
    L = t["levels"]
    metrics = [("commits", s.get("commits", 0)), ("PRs", s.get("prs", 0)), ("issues", s.get("issues", 0)),
               ("stars", s.get("stars", 0)), ("repos", s.get("repos", 0))]
    base, pitch, bw = 222, 13, 46
    body = []
    for i, (label, v) in enumerate(metrics):
        x = 24 + i * 82
        n = bar_rows(v)
        cells = []
        for r in range(n):
            y = base - (r + 1) * pitch
            lvl = 4 if r == n - 1 else 3 if r >= n - 3 else 2
            cells.append(f'<rect x="{x}" y="{y}" width="{bw}" height="10" rx="2" fill="{L[lvl]}"/>')
        if n == 0:
            cells.append(f'<rect x="{x}" y="{base - 3}" width="{bw}" height="3" rx="1.5" fill="{L[1]}"/>')
        top = base - max(n, 0) * pitch - 8
        body.append(
            f'<g class="p" style="animation-delay:{i * 0.12:.2f}s">{"".join(cells)}'
            f'<text x="{x + bw / 2}" y="{top}" text-anchor="middle" font-size="13" font-weight="bold" fill="{t["text"]}">{v:,}</text>'
            f'<text x="{x + bw / 2}" y="{base + 18}" text-anchor="middle" font-size="11" fill="{t["muted"]}">{label}</text></g>'
        )
    # languages waffle
    langs = s.get("languages") or {}
    lx, ly = 520, 40
    body.append(f'<text x="{lx}" y="{ly - 14}" font-size="11" fill="{t["muted"]}">languages</text>')
    if langs:
        alloc = waffle_alloc(langs)
        palette = [L[3], L[4], L[2], L[1], t["muted"]]
        seq = []
        for k, (name, n, pct) in enumerate(alloc):
            seq += [palette[k]] * n
        cols_w, ws = 10, 17
        cells = []
        for idx, col in enumerate(seq[:60]):
            r, c = divmod(idx, cols_w)
            cells.append(f'<rect class="p" style="animation-delay:{idx * 0.015 + 0.3:.2f}s" x="{lx + c * ws}" y="{ly + r * ws}" width="14" height="14" rx="2" fill="{col}"/>')
        body.append("".join(cells))
        for k, (name, n, pct) in enumerate(alloc):
            yy = ly + 12 + k * 26
            body.append(
                f'<rect x="{lx + 200}" y="{yy - 10}" width="12" height="12" rx="2" fill="{palette[k]}"/>'
                f'<text x="{lx + 220}" y="{yy}" font-size="12.5" fill="{t["text"]}">{esc(name)}</text>'
                f'<text x="{lx + 340}" y="{yy}" font-size="12.5" text-anchor="end" fill="{t["muted"]}">{pct:.1f}%</text>'
            )
    return svg(W, 250, "".join(body))


def fmt_date(d):
    return dt.date.fromisoformat(d).strftime("%b %-d") if d else ""


def streak_svg(t, s):
    days = s["days"]
    L = t["levels"]
    first = dt.date.fromisoformat(days[0]["date"])
    first_sun = first - dt.timedelta(days=(first.weekday() + 1) % 7)
    pitch, cell, x0, y0 = 12, 10, 34, 30
    cols = {}
    for d in days:
        dd = dt.date.fromisoformat(d["date"])
        col, row = (dd - first_sun).days // 7, (dd.weekday() + 1) % 7
        cols.setdefault(col, []).append((row, d))
    body = []
    months = []
    seen_month = None
    for col in sorted(cols):
        rects = []
        for row, d in cols[col]:
            rects.append(f'<rect x="{x0 + col * pitch}" y="{y0 + row * pitch}" width="{cell}" height="{cell}" rx="2" fill="{L[d["level"]]}"/>')
        body.append(f'<g class="p" style="animation-delay:{col * 0.025:.2f}s">{"".join(rects)}</g>')
        mdate = dt.date.fromisoformat(cols[col][0][1]["date"])
        if mdate.month != seen_month:
            months.append((col, mdate.strftime("%b")))
            seen_month = mdate.month
    for k, (col, name) in enumerate(months):
        if k + 1 < len(months) and months[k + 1][0] - col < 3:
            continue
        body.append(f'<text x="{x0 + col * pitch}" y="{y0 - 8}" font-size="10" fill="{t["muted"]}">{name}</text>')
    for row, lab in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        body.append(f'<text x="0" y="{y0 + row * pitch + 9}" font-size="10" fill="{t["muted"]}">{lab}</text>')

    rx = 720
    cur, best = s["current"], s["longest"]
    blocks = [
        (f'{s["total"]:,}', "contributions this year", ""),
        (f'{cur[0]} day{"s" if cur[0] != 1 else ""}', "current streak", f'{fmt_date(cur[1])} – {fmt_date(cur[2])}' if cur[0] else "no active streak"),
        (f'{best[0]} day{"s" if best[0] != 1 else ""}', "longest streak", f'{fmt_date(best[1])} – {fmt_date(best[2])}' if best[0] else ""),
    ]
    for i, (big, cap, rng) in enumerate(blocks):
        y = 40 + i * 56
        body.append(
            f'<g class="p" style="animation-delay:{0.8 + i * 0.2:.2f}s">'
            f'<text x="{rx}" y="{y}" font-size="22" font-weight="bold" fill="{t["accent"]}">{esc(big)}</text>'
            f'<text x="{rx}" y="{y + 15}" font-size="10.5" fill="{t["muted"]}">{esc(cap)}</text>'
            + (f'<text x="{rx}" y="{y + 28}" font-size="10" fill="{t["muted"]}">{esc(rng)}</text>' if rng else "")
            + "</g>"
        )
    return svg(W, 192, "".join(body))


def wrap(txt, width):
    return textwrap.wrap(txt, width) or [""]


def project_svg(t, proj, info):
    H = 108
    lang = (info or {}).get("language")
    tags = list(proj["tags"])
    if lang and lang not in tags:
        tags.insert(0, lang)
    stars = (info or {}).get("stars", 0)
    lines = wrap(proj["description"], 104)[:2]
    body = [
        f'<rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="8" fill="none" stroke="{t["border"]}"/>',
        f'<rect x="18" y="20" width="9" height="12" rx="2" fill="none" stroke="{t["accent"]}" stroke-width="1.8"/>',
        f'<text x="36" y="31" font-size="15" font-weight="bold" fill="{t["accent2"]}">{esc(proj["repo"])}</text>',
    ]
    nx = 36 + len(proj["repo"]) * 9.2 + 12
    body.append(f'<rect x="{nx:.0f}" y="17" width="46" height="18" rx="9" fill="none" stroke="{t["border"]}"/>'
                f'<text x="{nx + 23:.0f}" y="30" font-size="10" text-anchor="middle" fill="{t["muted"]}">Public</text>')
    body.append(f'<text x="{W - 20}" y="31" font-size="12" text-anchor="end" fill="{t["muted"]}">★ {stars}</text>')
    for i, ln in enumerate(lines):
        body.append(f'<text x="18" y="{56 + i * 18}" font-size="12.5" fill="{t["text"]}">{esc(ln)}</text>')
    cx = 18
    for tg in tags:
        body.append(f'<circle cx="{cx + 4}" cy="{H - 17}" r="4" fill="{t["accent"]}"/>'
                    f'<text x="{cx + 14}" y="{H - 13}" font-size="11.5" fill="{t["muted"]}">{esc(tg)}</text>')
        cx += 14 + len(tg) * 7 + 18
    return svg(W, H, "".join(body))


def button_svg(t, label, kind):
    w, h = 190, 44
    if kind == "github":
        ic = (f'<svg x="16" y="12" width="20" height="20" viewBox="0 0 24 24"><path d="{icon_path("github")}" fill="{t["accent2"]}"/></svg>')
    else:
        ic = (f'<g fill="none" stroke="{t["accent2"]}" stroke-width="1.7" transform="translate(16 12)">'
              f'<circle cx="10" cy="10" r="8.5"/><ellipse cx="10" cy="10" rx="3.6" ry="8.5"/><line x1="1.5" y1="10" x2="18.5" y2="10"/></g>')
    body = (f'<rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="8" fill="none" stroke="{t["border"]}"/>{ic}'
            f'<text x="48" y="27" font-size="13" font-weight="bold" fill="{t["text"]}">{esc(label)}</text>'
            f'<text x="{w - 18}" y="27" font-size="13" text-anchor="end" fill="{t["accent"]}">↗</text>')
    return svg(w, h, body)


def footer_svg(t, s):
    n = s.get("total", 0)
    L = t["levels"]
    cells = []
    for i in range(69):
        cells.append(f'<rect class="p" style="animation-delay:{i * 0.05 + 0.2:.2f}s" x="{i * 13}" y="40" width="11" height="9" rx="2" fill="{L[3]}"/>')
    body = (
        f'<text x="0" y="22" font-size="13" fill="{t["text"]}"><tspan fill="{t["accent"]}" font-weight="bold">$</tspan> git push origin main</text>'
        + "".join(cells)
        + f'<text x="0" y="74" font-size="11.5" fill="{t["muted"]}">Writing objects: 100% ({n}/{n}), done.</text>'
        f'<text class="p" style="animation-delay:2.8s" x="{W - 4}" y="74" font-size="11.5" text-anchor="end" fill="{t["accent"]}">Everything up-to-date</text>'
    )
    return svg(W, 86, body)


HEADINGS = {
    "about": ("about", "git log --graph"),
    "stack": ("stack", f"ls ~/stack | wc -l   # {len(CFG['stack'])}"),
    "stats": ("stats", f"gh api users/{USER}"),
    "streak": ("streak", "git log --since='1 year ago'"),
    "projects": ("projects", "gh repo list --pinned"),
    "contact": ("contact", "git remote -v"),
}


def main():
    args = sys.argv[1:]
    offline = "--offline" in args
    photo = args[args.index("--photo") + 1] if "--photo" in args else None

    stats = load_stats(offline)
    if photo:
        grids = build_banner_grids(photo)
    elif BANNER_CACHE.exists():
        grids = json.loads(BANNER_CACHE.read_text())
    else:
        grids = None
        print("! no banner data yet - run once with --photo path/to/photo.jpg")

    for tname, t in THEMES.items():
        d = OUT / tname
        if grids:
            write(d / "banner.svg", banner_svg(t, grids))
        for key, (label, cmd) in HEADINGS.items():
            write(d / f"h-{key}.svg", heading_svg(t, label, cmd))
        write(d / "about.svg", about_svg(t))
        write(d / "stack.svg", stack_svg(t))
        if stats.get("days"):
            write(d / "stats.svg", stats_svg(t, stats))
            write(d / "streak.svg", streak_svg(t, stats))
            write(d / "footer.svg", footer_svg(t, stats))
        for i, p in enumerate(CFG["projects"], 1):
            write(d / f"project-{i}.svg", project_svg(t, p, stats.get("repo_info", {}).get(p["repo"])))
        write(d / "btn-github.svg", button_svg(t, "GitHub", "github"))
        write(d / "btn-web.svg", button_svg(t, "Portfolio", "web"))
    print("done ->", OUT)


if __name__ == "__main__":
    main()
