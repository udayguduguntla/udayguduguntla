#!/usr/bin/env python3
"""
profile/render.py
Builds the animated SVG cards for the GitHub profile README into profile/cards/.

Run:       python profile/render.py
Static:    STATIC=1 python profile/render.py       (final frame, no animation)
Sample:    SAMPLE=1 python profile/render.py       (clearly labelled sample data, for previews)
Env:       GH_USER (default udayguduguntla), GITHUB_TOKEN (GraphQL), OUT_DIR (default profile/cards)

Every card is a self-contained SVG: no JavaScript, an inline <style> with CSS keyframes, SMIL where needed,
fonts subset to exactly the characters used and embedded as base64 WOFF, and an
@media (prefers-reduced-motion) rule that switches animation off.
"""
import base64
import datetime as dt
import html
import io
import json
import math
import os
import random
import re
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw

# ----------------------------------------------------------------------------- config
ROOT = Path(__file__).resolve().parent
USER = os.environ.get("GH_USER", "udayguduguntla")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
STATIC = os.environ.get("STATIC") == "1"
SAMPLE = os.environ.get("SAMPLE") == "1"
OUT = Path(os.environ.get("OUT_DIR", ROOT / "cards"))

PROFILE = {
    "name": "Uday Kumar Guduguntla",
    "roles": ["AI Engineer", "NLP Software Engineer", "Agentic AI Builder", "Knowledge Graph Engineer"],
    "location": "Chennai, India",
    "work_line": "NLP engineer · GenAI and agentic systems",
    "college_line": "MCA · Narayana Engineering College",
    "focus_line": "RAG · agents · knowledge graphs",
    "status": "building AI agents",
    "email": "udayguduguntla@gmail.com",
    "linkedin": "https://www.linkedin.com/in/udayguduguntla/",
    "portfolio": "http://uday-guduguntla.vercel.app/",
    "leetcode": "https://leetcode.com/u/udayguduguntla/",
    "codechef": "https://www.codechef.com/users/udayguduguntla",
}

# Colours (exact palette from the brief)
BG, BORDER, TEXT, MUTED = "#0F1012", "#26292E", "#F3EEE6", "#A29C94"
TANG, BUTTER, SAGE, BLUSH = "#FF8A3D", "#FFD45C", "#8FD694", "#FF9EB1"
HEAT = ["#1C1E22", "#2E4429", "#4C7A38", "#8FD694", "#FFD45C", "#FF8A3D"]
W, HALF = 1280, 630

TODAY = dt.date.today()


# ----------------------------------------------------------------------------- small helpers
def esc(s):
    """Escape text for XML (every & becomes &amp;)."""
    return html.escape(str(s), quote=True)


def f1(v):
    """Compact number formatting for SVG coordinates."""
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb_hex(c):
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(v)))) for v in c)


def mix(a, b, t):
    ca, cb = hex_rgb(a), hex_rgb(b)
    return rgb_hex([ca[i] + (cb[i] - ca[i]) * t for i in range(3)])


def brand_color(hexv):
    """Brand colour, darkened when it is too light for a cream ball."""
    r, g, b = hex_rgb(hexv)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    if lum > 0.72:
        return rgb_hex([r * 0.55, g * 0.55, b * 0.55])
    return "#" + hexv.lstrip("#")


def heat_idx(count, peak):
    """0..5 index on the heat scale."""
    if count <= 0:
        return 0
    if peak <= 1:
        return 3
    return 1 + min(4, int(4 * (count - 1) / max(1, peak - 1) + 0.0001))


def fmt_num(n):
    n = int(n)
    if n >= 10000:
        return f"{n / 1000:.0f}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def ordinal(d):
    return f"{d.strftime('%b')} {d.day}"


# ----------------------------------------------------------------------------- fonts
class Font:
    """One font file: measures text from hmtx and subsets itself to the characters a card uses."""

    def __init__(self, key, family, weight, filename):
        self.key, self.family, self.weight = key, family, weight
        self.path = ROOT / "fonts" / filename
        self.tt = TTFont(str(self.path))
        self.upm = self.tt["head"].unitsPerEm
        self.cmap = self.tt.getBestCmap()
        self.hmtx = self.tt["hmtx"]

    def adv(self, ch):
        g = self.cmap.get(ord(ch))
        if g is None:
            g = ".notdef"
        return self.hmtx[g][0] / self.upm

    def w(self, s, size, spacing=0.0):
        return sum(self.adv(c) for c in s) * size + spacing * max(0, len(s) - 1)

    def b64(self, chars):
        opts = subset.Options()
        opts.flavor = "woff"
        opts.layout_features = ["kern", "liga", "calt"]
        opts.notdef_outline = False
        opts.name_IDs = [1, 2]
        opts.hinting = False
        font = TTFont(str(self.path))
        sub = subset.Subsetter(opts)
        sub.populate(text="".join(sorted(chars | {" "})))
        sub.subset(font)
        font.flavor = "woff"
        buf = io.BytesIO()
        font.save(buf)
        return base64.b64encode(buf.getvalue()).decode()


FONTS = {
    "b500": Font("b500", "Bricolage Grotesque", 500, "bricolage-grotesque-latin-500-normal.woff"),
    "b700": Font("b700", "Bricolage Grotesque", 700, "bricolage-grotesque-latin-700-normal.woff"),
    "b800": Font("b800", "Bricolage Grotesque", 800, "bricolage-grotesque-latin-800-normal.woff"),
    "mono": Font("mono", "Fragment Mono", 400, "fragment-mono-latin-400-normal.woff"),
}
ICONS = json.loads((ROOT / "icons.json").read_text(encoding="utf8"))


def wrap(s, font, size, maxw):
    """Greedy word wrap using the font's real advance widths."""
    out, cur = [], ""
    for word in s.split():
        t = (cur + " " + word).strip()
        if font.w(t, size) <= maxw or not cur:
            cur = t
        else:
            out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    return out


def icon_defs(slugs):
    """<path> definitions (viewBox 24) for the given simple-icons slugs."""
    return "".join(f'<path id="i-{s}" d="{ICONS[s]["path"]}"/>' for s in slugs if s in ICONS)


# ----------------------------------------------------------------------------- card framework
class Card:
    def __init__(self, name, w, h, label):
        self.name, self.w, self.h, self.label = name, w, h, label
        self.defs, self.base_css, self.anim_css, self.body = [], [], [], []
        self.chars = defaultdict(set)
        self._uid = 0

    def uid(self, p="u"):
        self._uid += 1
        return f"{self.name[:3]}{p}{self._uid}"

    def add(self, s):
        self.body.append(s)

    def d(self, s):
        self.defs.append(s)

    def css(self, s):
        self.base_css.append(s)

    def anim(self, s):
        """Animation CSS. Skipped in STATIC mode; wrapped for prefers-reduced-motion otherwise."""
        if not STATIC:
            self.anim_css.append(s)

    def t(self, x, y, s, font="b700", size=16, fill=TEXT, anchor="start", cls="", attrs="", spacing=0):
        f = FONTS[font]
        self.chars[font].update(s)
        sp = f' letter-spacing="{f1(spacing)}"' if spacing else ""
        c = f' class="{cls}"' if cls else ""
        a = f" {attrs}" if attrs else ""
        fam = f"'{f.family}'," + ("monospace" if font == "mono" else "sans-serif")
        return (f'<text x="{f1(x)}" y="{f1(y)}" font-family="{fam}" font-weight="{f.weight}" '
                f'font-size="{f1(size)}" fill="{fill}" text-anchor="{anchor}"{sp}{c}{a}>{esc(s)}</text>')

    def layer(self, animated, still):
        """SMIL cannot be switched off by CSS, so reduced-motion users get a static twin layer."""
        if STATIC:
            return still
        return f'<g class="anim">{animated}</g><g class="still">{still}</g>'

    def smil(self, s):
        return "" if STATIC else s

    def render(self):
        faces = []
        for key, chars in self.chars.items():
            f = FONTS[key]
            faces.append(
                f"@font-face{{font-family:'{f.family}';font-weight:{f.weight};font-style:normal;"
                f"src:url(data:font/woff;base64,{f.b64(chars)}) format('woff');}}")
        css = "".join(faces) + "".join(self.base_css)
        css += ".still{display:none}"
        if self.anim_css:
            css += "@media (prefers-reduced-motion: no-preference){" + "".join(self.anim_css) + "}"
        css += "@media (prefers-reduced-motion: reduce){.anim{display:none}.still{display:inline}}"
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" role="img" '
            f'aria-label="{esc(self.label)}"><title>{esc(self.label)}</title>'
            f'<defs>{"".join(self.defs)}</defs><style>{css}</style>'
            f'<rect x="0.5" y="0.5" width="{self.w - 1}" height="{self.h - 1}" rx="18" fill="{BG}" stroke="{BORDER}"/>'
            f'{"".join(self.body)}</svg>')

    def save(self):
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / f"{self.name}.svg"
        p.write_text(self.render(), encoding="utf8")
        return p


def tag(c, x, y, text, color=MUTED, anchor="start"):
    """Small mono label used as a card caption."""
    return c.t(x, y, text, "mono", 13, color, anchor)


def logo(slug, x, y, size, fill):
    """simple-icons logo (24x24 path) placed at x,y with the given size."""
    k = size / 24
    return f'<use href="#i-{slug}" transform="translate({f1(x)} {f1(y)}) scale({f1(k)})" fill="{fill}"/>'


# ----------------------------------------------------------------------------- data loading
def http(url, data=None, headers=None, timeout=25, binary=False):
    h = {"User-Agent": "Mozilla/5.0 (profile-cards)"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    return b if binary else b.decode("utf8", "ignore")


GQL = """query($login:String!){ user(login:$login){
 login name location avatarUrl createdAt bio
 followers{totalCount} following{totalCount}
 pullRequests{totalCount} issues{totalCount}
 repositoriesContributedTo(first:1, contributionTypes:[COMMIT,PULL_REQUEST,ISSUE,REPOSITORY]){totalCount}
 repositories(first:100, ownerAffiliations:OWNER, isFork:false, privacy:PUBLIC, orderBy:{field:PUSHED_AT, direction:DESC}){
  totalCount
  nodes{ name description stargazerCount url primaryLanguage{name color}
   languages(first:8, orderBy:{field:SIZE, direction:DESC}){ edges{ size node{ name color } } } } }
 contributionsCollection{
  totalCommitContributions totalPullRequestContributions totalIssueContributions totalPullRequestReviewContributions
  contributionCalendar{ totalContributions weeks{ contributionDays{ date contributionCount contributionLevel } } } } } }"""


def parse_calendar_html(c):
    """Public contribution calendar (works without a token)."""
    tips = {}
    for m in re.finditer(r'<tool-tip[^>]*?for="([^"]+)"[^>]*>([^<]+)</tool-tip>', c):
        t = m.group(2)
        n = re.match(r"(\d+) contribution", t)
        tips[m.group(1)] = int(n.group(1)) if n else 0
    days = []
    for m in re.finditer(r"<td\b[^>]*>", c):
        td = m.group(0)
        d = re.search(r'data-date="([\d-]+)"', td)
        i = re.search(r'\bid="([^"]+)"', td)
        if not d or not i:
            continue
        days.append({"date": dt.date.fromisoformat(d.group(1)), "count": tips.get(i.group(1), 0)})
    days.sort(key=lambda x: x["date"])
    return days


def parse_repos_html(h):
    repos = []
    for it in re.split(r'<li[^>]*itemprop="owns"', h)[1:]:
        name = re.search(r'itemprop="name codeRepository"[^>]*>\s*([^<\s]+)', it)
        if not name:
            continue
        desc = re.search(r'itemprop="description"[^>]*>\s*(.*?)\s*</p>', it, re.S)
        lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', it)
        stars = re.search(r'/stargazers"[^>]*>(.*?)</a>', it, re.S)
        sn = re.sub(r"[^\d]", "", re.sub(r"<[^>]+>", "", stars.group(1))) if stars else ""
        repos.append({
            "name": name.group(1),
            "description": html.unescape(re.sub(r"<[^>]+>", "", desc.group(1))).strip() if desc else "",
            "stars": int(sn) if sn else 0,
            "lang": lang.group(1) if lang else None,
            "url": f"https://github.com/{USER}/{name.group(1)}",
        })
    return repos


def calc_streaks(days):
    """days: sorted list with 'count'. Returns total, current streak (+dates), longest streak (+dates)."""
    total = sum(d["count"] for d in days)
    longest = (0, None, None)
    run, start = 0, None
    for d in days:
        if d["count"] > 0:
            if run == 0:
                start = d["date"]
            run += 1
            if run > longest[0]:
                longest = (run, start, d["date"])
        else:
            run = 0
    # current streak: today may still be empty, so the streak may end yesterday
    cur, end = 0, None
    i = len(days) - 1
    if i >= 0 and days[i]["count"] == 0:
        i -= 1
    while i >= 0 and days[i]["count"] > 0:
        cur += 1
        end = end or days[i]["date"]
        i -= 1
    cur_start = days[i + 1]["date"] if cur else None
    return {"total": total, "cur": (cur, cur_start, end), "longest": longest}


def rank_of(commits, prs, issues, reviews, stars, followers):
    """github-readme-stats style rank -> S, A+, A, A-, B+, B."""
    def exp_cdf(x):
        return 1 - 2 ** -x

    def log_cdf(x):
        return x / (1 + x)

    parts = [(2, exp_cdf(commits / 250)), (3, exp_cdf(prs / 50)), (1, exp_cdf(issues / 25)),
             (1, exp_cdf(reviews / 2)), (4, log_cdf(stars / 50)), (1, log_cdf(followers / 10))]
    tw = sum(w for w, _ in parts)
    pct = (1 - sum(w * v for w, v in parts) / tw) * 100
    for lim, name in [(1, "S"), (12.5, "A+"), (25, "A"), (37.5, "A-"), (50, "B+")]:
        if pct <= lim:
            return name, pct
    return "B", pct


def make_avatar(seed_bytes=None):
    """Placeholder portrait (clearly labelled in the header) used when the real photo cannot be fetched."""
    im = Image.new("RGB", (460, 460))
    px = im.load()
    for y in range(460):
        for x in range(460):
            t = (x * 0.4 + y * 0.6) / 460
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip((255, 138, 61), (143, 214, 148)))
    d = ImageDraw.Draw(im)
    d.ellipse((150, 90, 310, 250), fill=(243, 238, 230))
    d.ellipse((70, 270, 390, 560), fill=(243, 238, 230))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def sample_data():
    rnd = random.Random(7)
    days, d0 = [], TODAY - dt.timedelta(days=364)
    burst = 0
    for i in range(365):
        d = d0 + dt.timedelta(days=i)
        base = 0 if d.weekday() >= 5 and rnd.random() < 0.65 else (rnd.choice([0, 1, 2, 3, 4, 6, 9, 12]) if rnd.random() < 0.8 else 0)
        if i % 47 == 0:
            burst = 6
        if burst:
            base += rnd.randint(2, 7)
            burst -= 1
        days.append({"date": d, "count": base})
    langs = [("Python", 52, "#3776AB"), ("TypeScript", 18, "#3178C6"), ("Jupyter Notebook", 12, "#DA5B0B"),
             ("JavaScript", 8, "#F1E05A"), ("SQL", 6, "#E38C00"), ("Other", 4, "#8B8B8B")]
    return {
        "sample": True, "login": USER, "name": PROFILE["name"], "followers": 42, "following": 30, "repos_total": 24,
        "stars": 128, "contributed_to": 9, "created": dt.date(2021, 6, 1), "commits": 640, "prs": 38, "issues": 12,
        "reviews": 6, "days": days, "languages": langs, "lang_basis": "sample data", "repos": [],
        "achievements": [("Pull Shark", 2), ("Quickdraw", 1), ("YOLO", 1), ("Starstruck", 1), ("Galaxy Brain", 1), ("Pair Extraordinaire", 1)],
        "ach_sample": True, "avatar": make_avatar(), "avatar_real": False,
    }


def load_github():
    """GraphQL when a token exists, public pages otherwise, labelled sample data as the last resort."""
    if SAMPLE:
        return sample_data()
    data = {"sample": False, "login": USER, "name": PROFILE["name"], "repos": [], "languages": [], "lang_basis": "",
            "achievements": [], "ach_sample": False, "avatar_real": False, "avatar": None}
    ok = False
    if TOKEN:
        try:
            body = json.dumps({"query": GQL, "variables": {"login": USER}}).encode()
            r = json.loads(http("https://api.github.com/graphql", body,
                                {"Authorization": f"bearer {TOKEN}", "Content-Type": "application/json"}))
            u = r["data"]["user"]
            cc = u["contributionsCollection"]
            days = []
            for wk in cc["contributionCalendar"]["weeks"]:
                for dd in wk["contributionDays"]:
                    days.append({"date": dt.date.fromisoformat(dd["date"]), "count": dd["contributionCount"]})
            days.sort(key=lambda x: x["date"])
            nodes = [n for n in u["repositories"]["nodes"]]
            langs = defaultdict(lambda: [0, "#8B8B8B"])
            for n in nodes:
                for e in n["languages"]["edges"]:
                    langs[e["node"]["name"]][0] += e["size"]
                    langs[e["node"]["name"]][1] = e["node"]["color"] or "#8B8B8B"
            data.update({
                "name": u["name"] or PROFILE["name"], "followers": u["followers"]["totalCount"],
                "following": u["following"]["totalCount"], "repos_total": u["repositories"]["totalCount"],
                "stars": sum(n["stargazerCount"] for n in nodes),
                "contributed_to": u["repositoriesContributedTo"]["totalCount"],
                "created": dt.date.fromisoformat(u["createdAt"][:10]), "commits": cc["totalCommitContributions"],
                "prs": u["pullRequests"]["totalCount"], "issues": u["issues"]["totalCount"],
                "reviews": cc["totalPullRequestReviewContributions"], "days": days,
                "languages": sorted([(k, v[0], v[1]) for k, v in langs.items()], key=lambda x: -x[1]),
                "lang_basis": "by bytes of code",
                "repos": [{"name": n["name"], "description": n["description"] or "", "stars": n["stargazerCount"],
                           "lang": (n["primaryLanguage"] or {}).get("name"), "url": n["url"]} for n in nodes],
            })
            try:
                data["avatar"] = http(u["avatarUrl"] + ("&" if "?" in u["avatarUrl"] else "?") + "s=460", binary=True)
                data["avatar_real"] = True
            except Exception as e:
                print("avatar fetch failed:", e, file=sys.stderr)
            ok = True
        except Exception as e:
            print("GraphQL failed, using public pages:", e, file=sys.stderr)
    if not ok:
        try:
            days = parse_calendar_html(http(f"https://github.com/users/{USER}/contributions"))
            if len(days) < 200:
                raise ValueError("calendar too short")
            prof = http(f"https://github.com/{USER}")
            repos = parse_repos_html(http(f"https://github.com/{USER}?tab=repositories"))
            fol = re.search(r'([\d.,k]+)\s*</span>\s*followers', prof)
            fng = re.search(r'([\d.,k]+)\s*</span>\s*following', prof)

            def num(m):
                if not m:
                    return 0
                s = m.group(1).lower().replace(",", "")
                return int(float(s[:-1]) * 1000) if s.endswith("k") else int(float(s))

            counts = defaultdict(int)
            for r in repos:
                counts[r["lang"] or "Other"] += 1
            palette = {"Python": "#3776AB", "Jupyter Notebook": "#DA5B0B", "JavaScript": "#F1E05A", "TypeScript": "#3178C6"}
            created = None
            m = re.search(r'Joined[^<]*<[^>]*>\s*<[^>]*datetime="(\d{4}-\d{2}-\d{2})', prof)
            if m:
                created = dt.date.fromisoformat(m.group(1))
            total = sum(d["count"] for d in days)
            data.update({
                "followers": num(fol), "following": num(fng), "repos_total": len(repos),
                "stars": sum(r["stars"] for r in repos), "contributed_to": 0,
                "created": created or dt.date(TODAY.year - 1, 1, 1), "commits": total, "prs": 0, "issues": 0, "reviews": 0,
                "days": days, "repos": repos,
                "languages": sorted([(k, v, palette.get(k, "#8B8B8B")) for k, v in counts.items()], key=lambda x: -x[1]),
                "lang_basis": "primary language per repo",
            })
            try:
                aid = re.search(r"avatars\.githubusercontent\.com/u/(\d+)", prof)
                if aid:
                    data["avatar"] = http(f"https://avatars.githubusercontent.com/u/{aid.group(1)}?s=460&v=4", binary=True, timeout=12)
                    data["avatar_real"] = True
            except Exception as e:
                print("avatar fetch failed:", e, file=sys.stderr)
            ok = True
        except Exception as e:
            print("public pages failed:", e, file=sys.stderr)
    if not ok:
        print("Falling back to SAMPLE data", file=sys.stderr)
        return sample_data()
    # achievements (scraped); an empty list means none unlocked or the page is not available
    try:
        ach = http(f"https://github.com/{USER}?tab=achievements")
        found = []
        for m in re.finditer(r'achievement=([a-z0-9-]+)', ach):
            slug = m.group(1)
            if slug not in [s for s, _ in found]:
                tier = re.search(r'achievement=' + slug + r'[^<]{0,600}?>\s*x(\d+)', ach, re.S)
                found.append((slug, int(tier.group(1)) if tier else 1))
        data["achievements"] = [(s.replace("-", " ").title(), t) for s, t in found]
    except Exception as e:
        print("achievements page not available:", e, file=sys.stderr)
    if not data["avatar"]:
        local = ROOT / "avatar.jpg"
        data["avatar"] = local.read_bytes() if local.exists() else make_avatar()
        data["avatar_real"] = local.exists()
    return data


def load_platforms():
    """LeetCode and CodeChef: live when reachable, otherwise the editable snapshot in platforms.json."""
    snap = {}
    p = ROOT / "platforms.json"
    if p.exists():
        snap = json.loads(p.read_text(encoding="utf8"))
    out = {"leetcode": dict(snap.get("leetcode", {})), "codechef": dict(snap.get("codechef", {}))}
    out["leetcode"]["live"] = False
    out["codechef"]["live"] = False
    if SAMPLE:
        return out
    try:  # LeetCode GraphQL
        q = ('query($u:String!){matchedUser(username:$u){submitStatsGlobal{acSubmissionNum{difficulty count}}}'
             'userContestRanking(username:$u){rating attendedContestsCount}}')
        r = json.loads(http("https://leetcode.com/graphql", json.dumps({"query": q, "variables": {"u": "udayguduguntla"}}).encode(),
                            {"Content-Type": "application/json", "Referer": "https://leetcode.com"}, timeout=15))["data"]
        solved = {x["difficulty"]: x["count"] for x in r["matchedUser"]["submitStatsGlobal"]["acSubmissionNum"]}
        out["leetcode"].update({"solved": solved.get("All", 0), "easy": solved.get("Easy", 0), "medium": solved.get("Medium", 0),
                                "hard": solved.get("Hard", 0), "live": True})
        if r.get("userContestRanking"):
            out["leetcode"].update({"rating": round(r["userContestRanking"]["rating"]), "contests": r["userContestRanking"]["attendedContestsCount"]})
    except Exception as e:
        print("LeetCode live fetch failed (using snapshot):", e, file=sys.stderr)
    try:  # CodeChef public page
        h = http("https://www.codechef.com/users/udayguduguntla", timeout=15)
        rating = re.search(r'rating-number">(\d+)', h)
        solved = re.search(r"Total Problems Solved:\s*(\d+)", h)
        contests = re.search(r"No\. of Contests Participated:\s*<[^>]*>(\d+)", h)
        high = re.search(r"Highest Rating\s*(\d+)", h)
        if rating:
            out["codechef"].update({"rating": int(rating.group(1)), "live": True})
        if solved:
            out["codechef"]["solved"] = int(solved.group(1))
        if contests:
            out["codechef"]["contests"] = int(contests.group(1))
        if high:
            out["codechef"]["highest"] = int(high.group(1))
    except Exception as e:
        print("CodeChef live fetch failed (using snapshot):", e, file=sys.stderr)
    return out


# ============================================================================= CARD 1: header
def avatar_data_uri(D, size=220):
    im = Image.open(io.BytesIO(D["avatar"])).convert("RGB")
    w, h = im.size
    s = min(w, h)
    im = im.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2))
    small = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), im


def weekly_sums(days, n=52):
    days = days[-n * 7:]
    sums = [sum(d["count"] for d in days[i:i + 7]) for i in range(0, len(days), 7)]
    sums = sums[-n:]
    return [0] * (n - len(sums)) + sums


def icon_pin(x, y, col):
    return (f'<g transform="translate({x} {y})" fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="M9 1.5a5.5 5.5 0 0 0-5.5 5.5c0 4 5.5 9.5 5.5 9.5s5.5-5.5 5.5-9.5A5.5 5.5 0 0 0 9 1.5z"/><circle cx="9" cy="7" r="2"/></g>')


def icon_case(x, y, col):
    return (f'<g transform="translate({x} {y})" fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'
            f'<rect x="2" y="5" width="14" height="10" rx="2"/><path d="M6 5V3.5h6V5M2 9.5h14"/></g>')


def icon_cap(x, y, col):
    return (f'<g transform="translate({x} {y})" fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="M9 3L1.5 7 9 11l7.5-4L9 3z"/><path d="M4.5 9v3.5c0 1 2 2 4.5 2s4.5-1 4.5-2V9M16.5 7v4.5"/></g>')


def icon_target(x, y, col):
    return (f'<g transform="translate({x} {y})" fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round">'
            f'<circle cx="9" cy="9" r="6.5"/><circle cx="9" cy="9" r="3"/><circle cx="9" cy="9" r="0.6" fill="{col}"/></g>')


def card_header(D):
    c = Card("01-header", W, 460, f"{PROFILE['name']} - GitHub profile header")
    cx, cy, R = 230, 230, 100
    uri, im = avatar_data_uri(D)

    orbit_slugs = ["python", "fastapi", "openai", "langchain", "neo4j", "postgresql", "apachekafka", "docker"]
    c.d(icon_defs(orbit_slugs))
    c.d(f'<clipPath id="av"><circle cx="{cx}" cy="{cy}" r="{R}"/></clipPath>')
    c.d(f'<linearGradient id="ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{TANG}"/><stop offset=".5" stop-color="{BUTTER}"/>'
        f'<stop offset="1" stop-color="{SAGE}"/></linearGradient>')
    c.d('<linearGradient id="sweep" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
        '<stop offset=".5" stop-color="#fff" stop-opacity=".55"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>')

    # --- avatar: tiles, photo, sweep
    grid = 24
    small = im.resize((grid, grid), Image.BOX)
    s = 2 * R / grid
    rnd = random.Random(3)
    tiles = []
    for iy in range(grid):
        for ix in range(grid):
            if (ix + .5 - grid / 2) ** 2 + (iy + .5 - grid / 2) ** 2 > (grid / 2) ** 2:
                continue
            r_, g_, b_ = small.getpixel((ix, iy))
            ang = rnd.uniform(0, 2 * math.pi)
            dist = rnd.uniform(130, 300)
            dx, dy = math.cos(ang) * dist, math.sin(ang) * dist
            tiles.append(
                f'<rect class="tile" x="{f1(cx - R + ix * s)}" y="{f1(cy - R + iy * s)}" width="{f1(s + .5)}" height="{f1(s + .5)}" '
                f'fill="#{r_:02X}{g_:02X}{b_:02X}" style="--dx:{f1(dx)}px;--dy:{f1(dy)}px;--r:{f1(rnd.uniform(-300, 300))}deg;'
                f'animation-delay:{f1(rnd.uniform(0, 1.1))}s"/>')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="#16181B"/>')
    c.add(f'<g clip-path="url(#av)"><image class="photo" href="{uri}" x="{cx - R}" y="{cy - R}" width="{2 * R}" height="{2 * R}" preserveAspectRatio="xMidYMid slice"/>'
          f'<g>{"".join(tiles)}</g><rect class="scan" x="{cx - R - 70}" y="{cy - R}" width="70" height="{2 * R}" fill="url(#sweep)" opacity="0"/></g>')
    c.css(".tile{opacity:0;transform-box:fill-box;transform-origin:center}.scan{transform-box:fill-box}")
    c.anim(".tile{animation:tile 14s linear infinite both}.photo{animation:photo 14s linear infinite both}"
           ".scan{animation:scan 14s linear infinite both}"
           "@keyframes tile{0%{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r))}7%{opacity:1}"
           "22%{opacity:1;transform:translate(0,0) rotate(0)}30%{opacity:1;transform:translate(0,0) rotate(0)}"
           "37%{opacity:0;transform:translate(0,0) rotate(0)}76%{opacity:0;transform:translate(0,0) rotate(0)}"
           "80%{opacity:1;transform:translate(0,0) rotate(0)}85%{opacity:1;transform:translate(0,0) rotate(0)}"
           "97%{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r))}100%{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r))}}"
           "@keyframes photo{0%,29%{opacity:0}38%,75%{opacity:1}80%,100%{opacity:0}}"
           "@keyframes scan{0%,40%{opacity:0;transform:translateX(0)}41%{opacity:1;transform:translateX(0)}"
           f"54%{{opacity:1;transform:translateX({2 * R + 70}px)}}55%,100%{{opacity:0;transform:translateX({2 * R + 70}px)}}}}")

    # --- spinning gradient ring
    c.add(f'<g class="spin"><circle cx="{cx}" cy="{cy}" r="{R + 14}" fill="none" stroke="url(#ring)" stroke-width="6"/></g>')
    c.css(f".spin{{transform-origin:{cx}px {cy}px}}")
    c.anim("@keyframes spin{to{transform:rotate(360deg)}}.spin{animation:spin 9s linear infinite}")

    # --- halo of 52 bars (weekly contributions)
    weeks = weekly_sums(D["days"], 52)
    peak = max(max(weeks), 1)
    bars = []
    for i, v in enumerate(weeks):
        a = -90 + i * 360 / 52
        ln = 6 + 32 * (v / peak) if v else 6
        col = HEAT[heat_idx(v, peak)] if v else "#2A2D33"
        r0 = R + 30
        x1, y1 = cx + r0 * math.cos(math.radians(a)), cy + r0 * math.sin(math.radians(a))
        x2, y2 = cx + (r0 + ln) * math.cos(math.radians(a)), cy + (r0 + ln) * math.sin(math.radians(a))
        bars.append(f'<line class="bar" x1="{f1(x1)}" y1="{f1(y1)}" x2="{f1(x2)}" y2="{f1(y2)}" stroke="{col}" stroke-width="4" '
                    f'stroke-linecap="round" pathLength="1" style="animation-delay:{f1(i * .03)}s,{f1(i * .11)}s"/>')
    c.add("".join(bars))
    c.css(".bar{stroke-dasharray:1 1}")
    c.anim("@keyframes grow{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}@keyframes breathe{0%,100%{opacity:1}50%{opacity:.55}}"
           ".bar{animation:grow 1s ease-out both,breathe 5s ease-in-out infinite}")

    # --- orbiting logos
    orb_r = 196
    items = []
    for i, sl in enumerate(orbit_slugs):
        a = 2 * math.pi * i / len(orbit_slugs) - math.pi / 2
        x, y = cx + orb_r * math.cos(a), cy + orb_r * math.sin(a)
        col = "#" + ICONS[sl]["hex"]
        r_, g_, b_ = hex_rgb(col)
        if (0.299 * r_ + 0.587 * g_ + 0.114 * b_) / 255 < 0.3:
            col = TEXT
        items.append(f'<g class="ctr" style="transform-origin:{f1(x)}px {f1(y)}px"><circle cx="{f1(x)}" cy="{f1(y)}" r="17" fill="#17191D" stroke="#2D3036"/>'
                     f'{logo(sl, x - 9, y - 9, 18, col)}</g>')
    c.add(f'<g class="orbit"><circle cx="{cx}" cy="{cy}" r="{orb_r}" fill="none" stroke="#2D3036" stroke-dasharray="3 7"/>{"".join(items)}</g>')
    c.css(f".orbit{{transform-origin:{cx}px {cy}px}}")
    c.anim("@keyframes orb{to{transform:rotate(360deg)}}@keyframes orbr{to{transform:rotate(-360deg)}}"
           ".orbit{animation:orb 70s linear infinite}.ctr{animation:orbr 70s linear infinite}")

    # --- status bubble
    st = PROFILE["status"]
    sw = FONTS["mono"].w(st, 14) + 44
    bx, by = 352 - sw / 2, 404
    c.add(f'<rect x="{f1(bx)}" y="{by}" width="{f1(sw)}" height="30" rx="15" fill="#17191D" stroke="#2D3036"/>'
          f'<circle class="dot" cx="{f1(bx + 18)}" cy="{by + 15}" r="5" fill="{SAGE}"/>'
          + c.t(bx + 31, by + 20, st, "mono", 14, TEXT))
    c.css(".dot{transform-box:fill-box;transform-origin:center}")
    c.anim("@keyframes pulse{0%,100%{transform:scale(1);opacity:1}50%{transform:scale(1.5);opacity:.45}}.dot{animation:pulse 2s ease-in-out infinite}")
    if not D.get("avatar_real"):
        if not D.get("sample"):
            c.add(tag(c, 24, 450, "placeholder photo", "#6F6A63"))

    # --- right column
    x0 = 470
    mono = FONTS["mono"]
    w1 = mono.w("~/github", 18)
    w2 = mono.w(" $ ", 18)
    c.add(c.t(x0, 92, "~/github", "mono", 18, SAGE) + c.t(x0 + w1, 92, " $ ", "mono", 18, TANG) + c.t(x0 + w1 + w2, 92, "whoami", "mono", 18, TEXT))
    name = D.get("name") or PROFILE["name"]
    size = min(70, 770 / FONTS["b800"].w(name, 1))
    c.add(c.t(x0 - 2, 92 + 14 + size * .78, name, "b800", size, TEXT))
    ty = 232
    c.add(c.t(x0, ty, ">", "mono", 28, SAGE))
    rx0 = x0 + mono.w("> ", 28)
    roles = PROFILE["roles"]
    out = []
    for i, role in enumerate(roles):
        wr = mono.w(role, 28)
        n = len(role)
        st0 = i * 25
        t_end, h_end, e_end = st0 + 9.5, st0 + 20, st0 + 24.5
        out.append(f'<g class="role ro{i}{" r0" if i == 0 else ""}">{c.t(rx0, ty, role, "mono", 28, BUTTER)}'
                   f'<rect class="cov cov{i}" x="{f1(rx0 - 2)}" y="{ty - 30}" width="{f1(wr + 40)}" height="40" fill="{BG}"/></g>')
        out.append(f'<rect class="cur cur{i}" x="{f1(rx0)}" y="{ty - 26}" width="14" height="32" fill="{TANG}"/>')
        T = lambda p, v, f: f"{p}%{{transform:translateX({f1(v)}px){f}}}"
        c.anim(
            f"@keyframes cov{i}{{0%{{transform:translateX(0)}}{st0}%{{transform:translateX(0);animation-timing-function:steps({n},end)}}"
            f"{t_end}%{{transform:translateX({f1(wr)}px)}}{h_end}%{{transform:translateX({f1(wr)}px);animation-timing-function:steps({n},end)}}"
            f"{e_end}%{{transform:translateX(0)}}100%{{transform:translateX(0)}}}}"
            f".cov{i}{{animation:cov{i} 16s linear infinite}}"
            f"@keyframes ro{i}{{0%{{opacity:{1 if i == 0 else 0}}}{max(st0 - .01, 0)}%{{opacity:{1 if i == 0 else 0}}}{st0}%{{opacity:1}}{e_end}%{{opacity:1}}{e_end + .01}%,100%{{opacity:0}}}}"
            f".ro{i}{{animation:ro{i} 16s linear infinite}}"
            f"@keyframes cur{i}{{0%{{opacity:0;transform:translateX(0)}}{max(st0 - .01, 0)}%{{opacity:0;transform:translateX(0)}}"
            f"{st0}%{{opacity:1;transform:translateX(0);animation-timing-function:steps({n},end)}}"
            f"{t_end}%{{opacity:1;transform:translateX({f1(wr)}px)}}{h_end}%{{opacity:1;transform:translateX({f1(wr)}px);animation-timing-function:steps({n},end)}}"
            f"{e_end}%{{opacity:1;transform:translateX(0)}}{e_end + .01}%{{opacity:0;transform:translateX(0)}}100%{{opacity:0;transform:translateX(0)}}}}"
            f".cur{i}{{animation:cur{i} 16s linear infinite}}")
    c.add("".join(out))
    c.css(".role{display:none}.role.r0{display:inline}.cov{display:none}.cur{display:none}")
    c.anim(".role{display:inline}.cov{display:inline}.cur{display:inline;opacity:0}")

    lines = [(icon_pin, TANG, PROFILE["location"]), (icon_case, BUTTER, PROFILE["work_line"]),
             (icon_cap, SAGE, PROFILE["college_line"]), (icon_target, BLUSH, PROFILE["focus_line"])]
    for i, (ic, col, txt) in enumerate(lines):
        y = 292 + i * 34
        c.add(ic(x0, y - 15, col) + c.t(x0 + 30, y, txt, "b500", 20, TEXT))

    contrib = sum(d["count"] for d in D["days"])
    stats = [(D["followers"], "followers"), (D["stars"], "stars"), (D["repos_total"], "repos"), (contrib, "contributions · last year")]
    sx = x0
    for val, lab in stats:
        c.add(c.t(sx, 430, fmt_num(val), "b800", 34, TANG if lab.startswith("contrib") else TEXT)
              + c.t(sx, 450, lab, "mono", 13, MUTED))
        sx += max(150, FONTS["mono"].w(lab, 13) + 40)
    if D.get("sample"):
        c.add(tag(c, W - 24, 450, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 2: about as a chat
CHAT = [
    ("q", "hey Uday, what do you do?"),
    ("a", "I'm an AI engineer based in Chennai. I build RAG systems, chatbots and multi-agent apps in Python."),
    ("q", "what's in your stack?"),
    ("a", "Python and FastAPI, OpenAI and LangChain for the LLM side, and PostgreSQL, Kafka and Neo4j for the data."),
    ("q", "what have you built?"),
    ("a", "Multi-tenant RAG, conversational agents, a Postgres-to-Neo4j sync pipeline and an AI reports module over SQL and graph data."),
    ("q", "what are you into right now?"),
    ("a", "Agent harnesses, context engineering and knowledge graphs. Say hi if you're building something similar."),
]


def card_about(D):
    H = 720
    c = Card("02-about", W, H, "About Uday, shown as a chat conversation")
    uri, _ = avatar_data_uri(D, 96)
    c.d('<clipPath id="mav"><circle cx="62" cy="42" r="22"/></clipPath>')
    c.add(f'<g clip-path="url(#mav)"><image href="{uri}" x="40" y="20" width="44" height="44"/></g>'
          f'<circle cx="62" cy="42" r="22.5" fill="none" stroke="{TANG}" stroke-width="2"/>'
          + c.t(100, 38, "Uday Kumar", "b700", 20, TEXT)
          + f'<circle class="dot" cx="106" cy="55" r="5" fill="{SAGE}"/>'
          + c.t(118, 60, "online · usually replies in a commit", "mono", 13, MUTED)
          + f'<line x1="0" y1="84" x2="{W}" y2="84" stroke="{BORDER}"/>')
    c.css(".dot{transform-box:fill-box;transform-origin:center}")
    c.anim("@keyframes pulse{0%,100%{transform:scale(1);opacity:1}50%{transform:scale(1.5);opacity:.45}}.dot{animation:pulse 2s ease-in-out infinite}")

    size, lh, padx, pady, maxw, gap = 18, 24, 20, 12, 780, 12
    f = FONTS["b500"]
    layout, y = [], 106
    for kind, txt in CHAT:
        lines = wrap(txt, f, size, maxw - 2 * padx)
        bw = max(f.w(l, size) for l in lines) + 2 * padx
        bh = len(lines) * lh + 2 * pady
        layout.append((kind, lines, bw, bh, y))
        y += bh + gap
    assert y < H - 20, f"chat too tall: {y}"
    LOOP = 22.0
    t = 0.7
    for i, (kind, lines, bw, bh, by) in enumerate(layout):
        left = kind == "q"
        bx = 40 if left else W - 40 - bw
        fill, stroke, tc = ("#1C1E22", "#2D3036", TEXT) if left else (TANG, TANG, "#1B0F05")
        txt_svg = "".join(c.t(bx + padx, by + pady + 17 + j * lh, l, "b500", size, tc) for j, l in enumerate(lines))
        c.add(f'<g class="msg m{i}"><rect x="{f1(bx)}" y="{by}" width="{f1(bw)}" height="{bh}" rx="18" fill="{fill}" stroke="{stroke}"/>{txt_svg}</g>')
        # typing indicator sits where the bubble will appear
        tw_, th_ = 66, 38
        tx = bx if left else bx + bw - tw_
        ty = by + bh - th_
        dots = "".join(f'<circle class="td" cx="{f1(tx + 20 + k * 13)}" cy="{f1(ty + th_ / 2)}" r="3.6" fill="{MUTED if left else "#1B0F05"}" style="animation-delay:{k * .15}s"/>' for k in range(3))
        c.add(f'<g class="typ ty{i}"><rect x="{f1(tx)}" y="{f1(ty)}" width="{tw_}" height="{th_}" rx="19" fill="{fill}" stroke="{stroke}"/>{dots}</g>')
        a, b_ = t / LOOP * 100, (t + 0.9) / LOOP * 100
        origin = "0 100%" if left else "100% 100%"
        c.anim(f"@keyframes mm{i}{{0%,{f1(b_)}%{{opacity:0;transform:scale(.88)}}{f1(b_ + 1.1)}%{{opacity:1;transform:scale(1)}}"
               f"95%{{opacity:1;transform:scale(1)}}98%,100%{{opacity:0;transform:scale(1)}}}}"
               f".m{i}{{animation:mm{i} {LOOP}s linear infinite;transform-box:fill-box;transform-origin:{origin}}}"
               f"@keyframes tt{i}{{0%,{f1(a - .01)}%{{opacity:0}}{f1(a)}%{{opacity:1}}{f1(b_)}%{{opacity:1}}{f1(b_ + .01)}%,100%{{opacity:0}}}}"
               f".ty{i}{{animation:tt{i} {LOOP}s linear infinite}}")
        t += 2.45
    c.css(".typ{opacity:0}")
    c.anim("@keyframes bnc{0%,60%,100%{transform:translateY(0)}30%{transform:translateY(-6px)}}"
           ".td{animation:bnc 0.9s ease-in-out infinite;transform-box:fill-box;transform-origin:center}")
    if D.get("sample"):
        c.add(tag(c, W - 24, H - 18, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 3: tech stack rings
RINGS = [
    ("// ai · nlp · ml", TANG, ["openai", "langchain", "googlegemini", "nvidia", "spacy", "scikitlearn", "pandas", "numpy", "jupyter", "pydantic", "meilisearch", "python"]),
    ("// data · infra", SAGE, ["postgresql", "mysql", "redis", "neo4j", "apachekafka", "clickhouse", "docker", "git", "github", "render", "googledrive", "googledocs"]),
    ("// backend · web", BUTTER, ["fastapi", "wordpress", "meta", "instagram", "html5", "css3", "javascript", "nextdotjs", "vercel", "googlecloud", "pytest", "githubactions"]),
]


def card_tech(D):
    H = 640
    c = Card("03-tech-stack", W, H, "Tech stack: 36 tools on three rotating rings")
    allslugs = [s for _, _, l in RINGS for s in l]
    c.d(icon_defs(allslugs))
    c.d('<radialGradient id="ball" cx=".36" cy=".3" r=".8"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".5" stop-color="#EFE8DC"/><stop offset="1" stop-color="#B7AD9E"/></radialGradient>'
        '<radialGradient id="vig" cx=".5" cy=".5" r=".5"><stop offset=".65" stop-color="#3C3226" stop-opacity="0"/><stop offset="1" stop-color="#3C3226" stop-opacity=".4"/></radialGradient>'
        '<radialGradient id="spec" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#fff" stop-opacity=".95"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="shd" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#000" stop-opacity=".55"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>')
    RAD = 28
    c.d(f'<g id="ballg"><ellipse cx="0" cy="{RAD + 7}" rx="{RAD * .85}" ry="6" fill="url(#shd)"/>'
        f'<circle r="{RAD}" fill="url(#ball)"/><circle r="{RAD}" fill="url(#vig)"/><circle r="{RAD - .5}" fill="none" stroke="#8F8576" stroke-opacity=".55"/>'
        f'<ellipse cx="-9" cy="-12" rx="10" ry="6" transform="rotate(-32 -9 -12)" fill="url(#spec)"/></g>')
    for s in allslugs:
        col = brand_color(ICONS[s]["hex"])
        c.d(f'<g id="it-{s}"><use href="#ballg"/>{logo(s, -13, -13, 26, col)}</g>')
    c.d('<clipPath id="back"><rect x="-760" y="-220" width="1520" height="220"/></clipPath>'
        '<clipPath id="front"><rect x="-760" y="0" width="1520" height="260"/></clipPath>')

    RX, RY, N = 520, 40, 24
    cys = [150, 330, 510]
    tilts = [-5, 4, -5]
    dirs = [1, -1, 1]
    DUR = 28
    for ri, (title, col, slugs) in enumerate(RINGS):
        cy, tilt, dr = cys[ri], tilts[ri], dirs[ri]
        c.add(c.t(W / 2, cy - 92, title, "mono", 14, col, "middle"))

        def item_anim(slug, k, mode):
            """mode 'anim' -> SMIL group; 'still' -> fixed position."""
            th0 = 2 * math.pi * k / len(slugs)
            def pos(th):
                return RX * math.cos(th), RY * math.sin(th)
            def sc(th):
                return 0.72 + 0.48 * (math.sin(th) + 1) / 2
            def op(th):
                return 0.5 + 0.5 * (math.sin(th) + 1) / 2
            if mode == "still":
                x, y = pos(th0)
                return f'<g transform="translate({f1(x)} {f1(y)}) scale({f1(sc(th0))}) rotate({-tilt})" opacity="{f1(op(th0))}"><use href="#it-{slug}"/></g>'
            tr, scv, ov = [], [], []
            for j in range(N + 1):
                th = th0 + dr * 2 * math.pi * j / N
                x, y = pos(th)
                tr.append(f"{f1(x)} {f1(y)}")
                scv.append(f1(sc(th)))
                ov.append(f1(op(th)))
            return (f'<g><animateTransform attributeName="transform" type="translate" values="{";".join(tr)}" dur="{DUR}s" repeatCount="indefinite"/>'
                    f'<g><animateTransform attributeName="transform" type="scale" values="{";".join(scv)}" dur="{DUR}s" repeatCount="indefinite"/>'
                    f'<animate attributeName="opacity" values="{";".join(ov)}" dur="{DUR}s" repeatCount="indefinite"/>'
                    f'<g transform="rotate({-tilt})"><use href="#it-{slug}"/></g></g></g>')

        def ring_group(mode):
            back = "".join(item_anim(s, k, mode) for k, s in enumerate(slugs))
            return (f'<g transform="translate({W / 2} {cy}) rotate({tilt})">'
                    f'<g clip-path="url(#back)">{back}</g>'
                    f'<ellipse rx="{RX}" ry="{RY}" fill="none" stroke="{col}" stroke-opacity=".35" stroke-dasharray="2 8" stroke-width="1.5"/>'
                    f'<g clip-path="url(#front)">{back}</g></g>')
        c.add(c.layer(ring_group("anim"), ring_group("still")))
    if D.get("sample"):
        c.add(tag(c, W - 24, H - 16, "36 tools from my resume", MUTED, "end"))
    return c


# ============================================================================= CARD 4a: GitHub stats (isometric bars + rank coin)
def iso_box(bx, by, a, h, c_top, c_left, c_right, cls, style=""):
    k = 0.866 * a
    L = [(bx - k, by - .5 * a), (bx, by), (bx, by - h), (bx - k, by - .5 * a - h)]
    Rr = [(bx, by), (bx + k, by - .5 * a), (bx + k, by - .5 * a - h), (bx, by - h)]
    T = [(bx, by - h), (bx + k, by - .5 * a - h), (bx, by - a - h), (bx - k, by - .5 * a - h)]
    pts = lambda P: " ".join(f"{f1(x)},{f1(y)}" for x, y in P)
    return (f'<g class="{cls}" style="transform-origin:{f1(bx)}px {f1(by)}px;{style}">'
            f'<polygon points="{pts(L)}" fill="{c_left}"/><polygon points="{pts(Rr)}" fill="{c_right}"/>'
            f'<polygon points="{pts(T)}" fill="{c_top}"/></g>')


def card_stats(D):
    H = 440
    c = Card("04a-stats", HALF, H, "GitHub stats as isometric 3D bars with a rank coin")
    c.add(tag(c, 28, 38, "// github stats", MUTED))
    vals = [("commits", D["commits"], TANG), ("PRs", D["prs"], BUTTER), ("issues", D["issues"], SAGE),
            ("stars", D["stars"], BLUSH), ("repos", D["repos_total"], TANG), ("followers", D["followers"], BUTTER)]
    cap = max(100, max(v for _, v, _ in vals))
    a, hmax = 30, 190
    x0, y0 = 70, 392
    for i, (lab, v, col) in enumerate(vals):
        bx, by = x0 + i * 53.7, y0 - i * 31
        h = 8 + (hmax - 8) * math.log10(1 + v) / math.log10(1 + cap)
        c.add(f'<ellipse cx="{f1(bx)}" cy="{f1(by - .25 * a)}" rx="{f1(a * 1.1)}" ry="{f1(a * .5)}" fill="#000" opacity=".35"/>')
        c.add(iso_box(bx, by, a, h, mix(col, "#FFFFFF", .25), mix(col, "#000000", .45), mix(col, "#000000", .22), "bar3", f"animation-delay:{f1(i * .15)}s"))
        c.add(f'<g class="pop" style="transform-origin:{f1(bx)}px {f1(by - a - h - 14)}px;animation-delay:{f1(i * .15)}s">'
              + c.t(bx, by - a - h - 10, fmt_num(v), "b800", 18, TEXT, "middle") + "</g>")
        c.add(c.t(bx, by + 20, lab, "mono", 11, MUTED, "middle"))
    c.anim("@keyframes grow3{0%{transform:scaleY(0)}12%{transform:scaleY(1.06)}18%,88%{transform:scaleY(1)}95%,100%{transform:scaleY(0)}}"
           "@keyframes pop{0%,10%{transform:scale(0);opacity:0}16%{transform:scale(1.3);opacity:1}20%,88%{transform:scale(1);opacity:1}94%,100%{transform:scale(0);opacity:0}}"
           ".bar3{animation:grow3 9s ease-out infinite both}.pop{animation:pop 9s ease-out infinite both}")
    # rank coin
    rank, pct = rank_of(D["commits"], D["prs"], D["issues"], D["reviews"], D["stars"], D["followers"])
    cx, cy, r = 505, 210, 62
    c.d('<linearGradient id="gold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFF1B8"/><stop offset=".35" stop-color="#FFD45C"/>'
        '<stop offset=".7" stop-color="#D9921E"/><stop offset="1" stop-color="#8A5A12"/></linearGradient>'
        '<linearGradient id="goldr" x1="1" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#FFE9A0"/><stop offset="1" stop-color="#9A6414"/></linearGradient>'
        '<radialGradient id="cshd" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#000" stop-opacity=".5"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>')
    c.d(icon_defs(["github"]))
    c.add(f'<ellipse cx="{cx}" cy="{cy + r + 26}" rx="{r * .9}" ry="9" fill="url(#cshd)"/>')
    face = lambda body: (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#gold)" stroke="#8A5A12" stroke-width="2"/>'
                         f'<circle cx="{cx}" cy="{cy}" r="{r - 9}" fill="none" stroke="url(#goldr)" stroke-width="3"/>'
                         f'<circle cx="{cx}" cy="{cy}" r="{r - 15}" fill="none" stroke="#8A5A12" stroke-opacity=".35"/>{body}')
    size = 60 if len(rank) == 1 else 50
    eng = (c.t(cx, cy + size * .34 + 2, rank, "b800", size, "#FFF3C4", "middle", attrs='opacity=".9"')
           + c.t(cx, cy + size * .34, rank, "b800", size, "#7A4C0C", "middle"))
    c.add(f'<g class="coin" style="transform-origin:{cx}px {cy}px"><g class="cf">{face(eng)}</g>'
          f'<g class="cb">{face(logo("github", cx - 26, cy - 26, 52, "#7A4C0C"))}</g></g>')
    c.add(c.t(cx, cy + r + 52, "GitHub rank", "mono", 12, MUTED, "middle"))
    c.css(".cb{opacity:0}")
    c.anim("@keyframes flip{0%,44%{transform:scaleX(1)}50%{transform:scaleX(0)}56%,94%{transform:scaleX(1)}100%{transform:scaleX(1)}}"
           "@keyframes cfv{0%,49.9%{opacity:1}50%,99.9%{opacity:0}100%{opacity:1}}@keyframes cbv{0%,49.9%{opacity:0}50%,99.9%{opacity:1}100%{opacity:0}}"
           ".coin{animation:flip 12s ease-in-out infinite}.cf{animation:cfv 12s linear infinite}.cb{animation:cbv 12s linear infinite}")
    if D.get("sample"):
        c.add(tag(c, HALF - 24, H - 16, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 4b: most used languages (3D donut)
def card_langs(D):
    H = 440
    c = Card("04b-languages", HALF, H, "Most used languages as a tilted 3D donut")
    c.add(tag(c, 28, 38, "// most used languages", MUTED))
    langs = [(n, v, col) for n, v, col in D["languages"] if v > 0]
    if not langs:
        langs = [("No code yet", 1, "#3A3D44")]
    short = {"Jupyter Notebook": "Jupyter", "TypeScript": "TypeScript"}
    langs = [(short.get(n, n), v, col) for n, v, col in langs]
    top, rest = langs[:5], langs[5:]
    if rest:
        top.append(("Other", sum(v for _, v, _ in rest), "#8B8B8B"))
    tot = sum(v for _, v, _ in top)
    pal = [TANG, BUTTER, SAGE, BLUSH, "#7FB5FF", "#B8A9FF"]
    top = [(n, v, pal[i % len(pal)]) for i, (n, v, _) in enumerate(top)]
    cx, cy, rx, ry, dep = 190, 215, 150, 66, 26
    ri = 0.52
    a0 = -90.0
    slices = []
    for n, v, col in top:
        sweep = 360 * v / tot
        slices.append((n, v, col, a0, a0 + sweep))
        a0 += sweep

    def pt(ang, rad, dy=0):
        t = math.radians(ang)
        return cx + rad * rx * math.cos(t), cy + rad * ry * math.sin(t) + dy

    def arc(a1, a2, rad, dy=0, steps=None):
        steps = steps or max(2, int((a2 - a1) / 5) + 1)
        return [pt(a1 + (a2 - a1) * k / steps, rad, dy) for k in range(steps + 1)]

    P = lambda pts: " ".join(f"{f1(x)},{f1(y)}" for x, y in pts)
    groups = []
    for i, (n, v, col, s, e) in enumerate(slices):
        walls = ""
        # front wall: only the part of the outer edge facing the viewer (sin > 0, i.e. 0..180 degrees)
        segs = []
        for base in (-360, 0, 360):
            lo, hi = max(s, 0 + base), min(e, 180 + base)
            if hi - lo > 0.01:
                segs.append((lo, hi))
        for lo, hi in segs:
            outer = arc(lo, hi, 1.0)
            outer_d = arc(hi, lo, 1.0, dep)
            walls += f'<polygon points="{P(outer + outer_d)}" fill="{mix(col, "#000000", .5)}" stroke="{mix(col, "#000000", .62)}" stroke-width=".6"/>'
        top_pts = arc(s, e, 1.0) + arc(e, s, ri)
        topf = f'<polygon points="{P(top_pts)}" fill="{col}" stroke="{BG}" stroke-width="1.4" stroke-linejoin="round"/>'
        shine = f'<polygon points="{P(arc(s, e, 1.0) + arc(e, s, ri))}" fill="#fff" opacity=".07"/>'
        inner = f'<g class="lift">{walls}{topf}{shine}</g>' if i == 0 else f'{walls}{topf}{shine}'
        groups.append(f'<g class="sl" style="animation-delay:{f1(i * .14)}s">{inner}</g>')
    c.add(f'<ellipse cx="{cx}" cy="{cy + dep + 6}" rx="{rx * 1.02}" ry="{ry * 1.02}" fill="#000" opacity=".35"/>')
    c.add("".join(groups))
    c.add(c.t(cx, cy + 6, f"{top[0][1] / tot * 100:.0f}%", "b800", 30, TEXT, "middle", attrs='opacity=".92"')
          + c.t(cx, cy + 26, top[0][0], "mono", 12, MUTED, "middle"))
    c.anim("@keyframes drop{0%{transform:translateY(-90px);opacity:0}10%{opacity:1}16%{transform:translateY(0)}19%{transform:translateY(6px)}22%,88%{transform:translateY(0);opacity:1}95%,100%{transform:translateY(-90px);opacity:0}}"
           "@keyframes lift{0%,30%{transform:translateY(0)}45%,70%{transform:translateY(-14px)}85%,100%{transform:translateY(0)}}"
           ".sl{animation:drop 8s ease-out infinite both}.lift{animation:lift 8s ease-in-out infinite}")
    # legend
    lx, ly = 380, 128
    for i, (n, v, col) in enumerate(top):
        y = ly + i * 38
        c.add(f'<rect x="{lx}" y="{y - 13}" width="14" height="14" rx="4" fill="{col}"/>'
              + c.t(lx + 24, y, n if len(n) <= 14 else n[:13] + "…", "b700", 16, TEXT)
              + c.t(HALF - 28, y, f"{v / tot * 100:.1f}%", "mono", 14, MUTED, "end"))
    c.add(c.t(lx, ly + len(top) * 38 + 14, D.get("lang_basis") or "", "mono", 11, "#7C766E"))
    if D.get("sample"):
        c.add(tag(c, HALF - 24, H - 16, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 5: streak
def span_label(a, b):
    if not a or not b:
        return "no active streak"
    if a == b:
        return f"{ordinal(a)}, {a.year}"
    if a.year == b.year:
        return f"{ordinal(a)} – {ordinal(b)}"
    return f"{ordinal(a)}, {a.year} – {ordinal(b)}, {b.year}"


def card_streak(D):
    H = 270
    c = Card("05-streak", W, H, "Contribution streaks")
    st = calc_streaks(D["days"])
    cw = W / 3
    c.add(tag(c, 28, 38, "// streak", MUTED))
    for i in (1, 2):
        c.add(f'<line x1="{f1(cw * i)}" y1="64" x2="{f1(cw * i)}" y2="{H - 34}" stroke="{BORDER}"/>')
    d0, d1 = (D["days"][0]["date"], D["days"][-1]["date"]) if D["days"] else (None, None)
    # column 1: total
    x = cw / 2
    c.add(c.t(x, 142, f"{st['total']:,}", "b800", 70, TANG, "middle", cls="num")
          + c.t(x, 176, "Total contributions", "b700", 18, TEXT, "middle")
          + c.t(x, 204, span_label(d0, d1), "mono", 13, MUTED, "middle"))
    # column 2: current streak (ring + flame)
    x = cw * 1.5
    cur, cs, ce = st["cur"]
    lon = st["longest"][0]
    prog = min(1, cur / lon) if lon else 0
    R = 62
    c.add(f'<circle cx="{f1(x)}" cy="132" r="{R}" fill="none" stroke="#1C1E22" stroke-width="9"/>'
          f'<circle class="prog" cx="{f1(x)}" cy="132" r="{R}" fill="none" stroke="{BUTTER}" stroke-width="9" stroke-linecap="round" '
          f'pathLength="100" stroke-dasharray="{f1(prog * 100)} 100" transform="rotate(-90 {f1(x)} 132)"/>')
    flame = (f'<g transform="translate({f1(x)} 70) scale(.8)"><circle cx="0" cy="3" r="27" fill="{BG}"/>'
             f'<g class="flame"><path d="M0 -22C8 -10 16 -4 16 8C16 20 8 28 0 28C-8 28-16 20-16 8C-16 -2-8 -8-4 -16C-2 -12 0 -8 2 -4C4 -10 2 -16 0 -22Z" fill="{TANG}"/>'
             f'<path d="M0 -2C5 4 9 8 9 15C9 22 5 26 0 26C-5 26-9 22-9 15C-9 9-4 6 0 -2Z" fill="{BUTTER}"/></g></g>')
    c.add(flame)
    c.add(c.t(x, 148, str(cur), "b800", 50, TEXT, "middle") + c.t(x, 214, "Current streak", "b700", 18, TEXT, "middle")
          + c.t(x, 238, span_label(cs, ce), "mono", 13, MUTED, "middle"))
    # column 3: longest
    x = cw * 2.5
    ln, ls, le = st["longest"]
    c.add(c.t(x, 142, str(ln), "b800", 70, SAGE, "middle") + c.t(x, 176, "Longest streak", "b700", 18, TEXT, "middle")
          + c.t(x, 204, span_label(ls, le), "mono", 13, MUTED, "middle"))
    c.anim("@keyframes flick{0%,100%{transform:scale(1,1) skewX(0)}25%{transform:scale(.94,1.07) skewX(-3deg)}50%{transform:scale(1.04,.95) skewX(2deg)}75%{transform:scale(.97,1.05) skewX(-2deg)}}"
           ".flame{animation:flick 1.6s ease-in-out infinite;transform-box:fill-box;transform-origin:50% 100%}"
           f"@keyframes pg{{from{{stroke-dasharray:0 100}}to{{stroke-dasharray:{f1(prog * 100)} 100}}}}.prog{{animation:pg 1.6s ease-out both}}")
    if D.get("sample"):
        c.add(tag(c, W - 24, H - 16, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 6: contribution tetris
def calendar_grid(days):
    """Return (cells, ncols); each cell: dict(date,count,col,row)."""
    start = days[0]["date"]
    first_sun = start - dt.timedelta(days=(start.weekday() + 1) % 7)
    cells = []
    for d in days:
        col = (d["date"] - first_sun).days // 7
        row = (d["date"].weekday() + 1) % 7
        cells.append({"date": d["date"], "count": d["count"], "col": col, "row": row})
    return cells, max(x["col"] for x in cells) + 1


def card_tetris(D):
    H = 372
    c = Card("06-contribution-tetris", W, H, "Contribution Tetris: the contribution calendar as falling blocks")
    cells, ncols = calendar_grid(D["days"])
    gx0, gy0 = 64, 168
    pitch = (W - gx0 - 28) / ncols
    cs = pitch - 3.4
    peak = max(x["count"] for x in cells) or 1
    c.add(tag(c, 28, 38, "// contribution tetris", MUTED))
    LOOP = 16
    # crane rail
    rail_y = 66
    c.add(f'<line x1="{gx0 - 10}" y1="{rail_y}" x2="{W - 18}" y2="{rail_y}" stroke="#3A3D44" stroke-width="5" stroke-linecap="round"/>'
          f'<line x1="{gx0 - 10}" y1="{rail_y}" x2="{gx0 - 10}" y2="{rail_y + 40}" stroke="#3A3D44" stroke-width="5"/>'
          f'<line x1="{W - 18}" y1="{rail_y}" x2="{W - 18}" y2="{rail_y + 40}" stroke="#3A3D44" stroke-width="5"/>')
    # month labels + weekday labels
    seen = set()
    for x in cells:
        if x["row"] == 0 and x["date"].day <= 7 and x["date"].month not in seen:
            seen.add(x["date"].month)
            c.add(c.t(gx0 + x["col"] * pitch, gy0 - 12, x["date"].strftime("%b"), "mono", 11, MUTED))
    for r, lab in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        c.add(c.t(gx0 - 10, gy0 + r * pitch + cs * .75, lab, "mono", 11, MUTED, "end"))
    # per-column drop keyframes
    for col in range(ncols):
        p0 = 4 + col * 0.9
        kf = (f"@keyframes cl{col}{{0%,{f1(p0)}%{{transform:translateY(-230px);opacity:0}}{f1(p0 + .3)}%{{opacity:1}}"
              f"{f1(p0 + 2.4)}%{{transform:translateY(0)}}{f1(p0 + 3.1)}%{{transform:translateY(-8px)}}{f1(p0 + 3.8)}%{{transform:translateY(0)}}"
              f"84%{{transform:translateY(0) scale(1);opacity:1}}87%{{transform:scale(1.28);opacity:1}}90%,100%{{transform:scale(1.7);opacity:0}}}}"
              f".cl{col}{{animation:cl{col} {LOOP}s linear infinite both}}")
        c.anim(kf)
    out, lit = [], []
    for x in cells:
        idx = heat_idx(x["count"], peak)
        col = HEAT[idx]
        px, py = gx0 + x["col"] * pitch, gy0 + x["row"] * pitch
        out.append(f'<rect class="ce cl{x["col"]}" x="{f1(px)}" y="{f1(py)}" width="{f1(cs)}" height="{f1(cs)}" rx="4" fill="{col}"/>')
        if x["count"] > 0:
            lit.append(f'<rect x="{f1(px)}" y="{f1(py)}" width="{f1(cs)}" height="{f1(cs)}" rx="4" fill="#fff"/>')
    c.add("".join(out))
    c.css(".ce{transform-box:fill-box;transform-origin:center}")
    # light sweep through the squares (mask)
    gw = pitch * ncols
    c.d(f'<linearGradient id="band" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#000"/><stop offset=".5" stop-color="#fff"/><stop offset="1" stop-color="#000"/></linearGradient>'
        f'<mask id="swm" maskUnits="userSpaceOnUse" x="{gx0}" y="{gy0}" width="{f1(gw)}" height="{f1(pitch * 7)}"><rect x="{gx0}" y="{gy0}" width="{f1(gw)}" height="{f1(pitch * 7)}" fill="#000"/>'
        f'<rect class="band" x="{gx0 - 160}" y="{gy0 - 10}" width="160" height="{f1(pitch * 7 + 20)}" fill="url(#band)"/></mask>')
    c.add(f'<g mask="url(#swm)" opacity=".42">{"".join(lit)}</g>')
    c.anim(f"@keyframes bandmv{{0%,58%{{transform:translateX(0)}}82%,100%{{transform:translateX({f1(gw + 160)}px)}}}}.band{{animation:bandmv {LOOP}s ease-in-out infinite}}")
    # gantry crane trolley
    first_x, last_x = gx0 + cs / 2, gx0 + (ncols - 1) * pitch + cs / 2
    held = HEAT[4]
    c.add(f'<g class="trolley" style="transform:translateX({f1(first_x)}px)"><g transform="translate(0 0)">'
          f'<rect x="-22" y="{rail_y - 9}" width="44" height="16" rx="4" fill="{BUTTER}"/><circle cx="-12" cy="{rail_y + 9}" r="4" fill="#3A3D44"/><circle cx="12" cy="{rail_y + 9}" r="4" fill="#3A3D44"/>'
          f'<line x1="0" y1="{rail_y + 7}" x2="0" y2="{gy0 - 40}" stroke="#8A857D" stroke-width="2"/>'
          f'<path d="M-13 {gy0 - 40} L13 {gy0 - 40} M-13 {gy0 - 40} L-13 {gy0 - 26} M13 {gy0 - 40} L13 {gy0 - 26}" stroke="{BUTTER}" stroke-width="3" fill="none" stroke-linecap="round"/>'
          f'<rect x="{f1(-cs / 2)}" y="{gy0 - 33}" width="{f1(cs)}" height="{f1(cs)}" rx="4" fill="{held}"/></g></g>')
    c.css(f".trolley{{transform:translateX({f1(first_x)}px)}}")
    c.anim(f"@keyframes trol{{0%,4%{{transform:translateX({f1(first_x)}px)}}{f1(4 + (ncols - 1) * .9)}%{{transform:translateX({f1(last_x)}px)}}"
           f"84%{{transform:translateX({f1(last_x)}px)}}92%,100%{{transform:translateX({f1(first_x)}px)}}}}.trolley{{animation:trol {LOOP}s linear infinite}}")
    # busiest day tooltip + today marker
    best = max(cells, key=lambda x: x["count"])
    if best["count"] > 0:
        bx = gx0 + best["col"] * pitch + cs / 2
        by = gy0 + best["row"] * pitch
        txt = f"{best['count']} contributions · {ordinal(best['date'])}"
        tw = FONTS["mono"].w(txt, 12) + 22
        tx = min(max(bx - tw / 2, gx0), W - 24 - tw)
        c.add(f'<g class="tip"><rect x="{f1(tx)}" y="{f1(by - 40)}" width="{f1(tw)}" height="26" rx="8" fill="#17191D" stroke="{TANG}"/>'
              f'<path d="M{f1(bx - 6)} {f1(by - 14)} L{f1(bx)} {f1(by - 6)} L{f1(bx + 6)} {f1(by - 14)}" fill="#17191D" stroke="{TANG}"/>'
              f'<rect x="{f1(bx - 8)}" y="{f1(by - 15)}" width="16" height="3" fill="#17191D"/>'
              + c.t(tx + 11, by - 22, txt, "mono", 12, TEXT) + "</g>")
        c.anim(f"@keyframes tipk{{0%,52%{{opacity:0}}56%,82%{{opacity:1}}86%,100%{{opacity:0}}}}.tip{{animation:tipk {LOOP}s linear infinite}}")
    tcell = [x for x in cells if x["date"] == TODAY] or cells[-1:]
    tc = tcell[0]
    tx_, ty_ = gx0 + tc["col"] * pitch, gy0 + tc["row"] * pitch
    c.add(f'<rect class="today" x="{f1(tx_ - 2)}" y="{f1(ty_ - 2)}" width="{f1(cs + 4)}" height="{f1(cs + 4)}" rx="5" fill="none" stroke="{TANG}" stroke-width="2"/>')
    c.css(".today{transform-box:fill-box;transform-origin:center}")
    c.anim(f"@keyframes tdy{{0%,52%{{transform:scale(1);opacity:0}}56%{{transform:scale(1);opacity:1}}68%{{transform:scale(1.3);opacity:.35}}80%,83%{{transform:scale(1);opacity:1}}86%,100%{{transform:scale(1);opacity:0}}}}.today{{animation:tdy {LOOP}s linear infinite}}")
    # legend
    lx = W - 28 - 6 * (cs + 4) - 90
    ly = gy0 + 7 * pitch + 22
    c.add(c.t(lx, ly + 10, "Less", "mono", 11, MUTED))
    for i, col in enumerate(HEAT):
        c.add(f'<rect x="{f1(lx + 40 + i * (cs + 4))}" y="{ly}" width="{f1(cs - 2)}" height="{f1(cs - 2)}" rx="3" fill="{col}"/>')
    c.add(c.t(lx + 44 + 6 * (cs + 4), ly + 10, "More", "mono", 11, MUTED))
    total = sum(x["count"] for x in cells)
    c.add(c.t(gx0, ly + 10, f"{total:,} contributions in the last year" + ("  ·  SAMPLE DATA" if D.get("sample") else ""), "mono", 12, MUTED))
    return c


# ============================================================================= CARD 7: 60-day activity ribbon
def card_ribbon(D):
    H = 430
    c = Card("07-activity-ribbon", W, H, "Contribution activity for the last 60 days as a 3D ribbon")
    days = D["days"][-60:]
    n = len(days)
    counts = [d["count"] for d in days]
    peak = max(counts) or 1
    c.add(tag(c, 28, 38, "// contribution activity · last 60 days", MUTED))
    X0, Y0 = 110, 372
    TX, TY = 18.2, -2.8          # one day along the ribbon
    DEPTH = (-24, -13)           # depth direction (back)
    hmax = 150

    def S(t, d, h):
        return X0 + t * TX + d * DEPTH[0], Y0 + t * TY + d * DEPTH[1] - h

    hs = [10 + (hmax - 10) * (v / peak) ** 0.85 if v else 10 for v in counts]
    P = lambda pts: " ".join(f"{f1(x)},{f1(y)}" for x, y in pts)
    # floor plate and grid
    floor = [S(-1, -.8, 0), S(n, -.8, 0), S(n, 1.9, 0), S(-1, 1.9, 0)]
    c.add(f'<polygon points="{P(floor)}" fill="#14161A" stroke="{BORDER}"/>')
    grid = []
    for t in range(0, n + 1, 5):
        a, b = S(t, -.8, 0), S(t, 1.9, 0)
        grid.append(f'<line x1="{f1(a[0])}" y1="{f1(a[1])}" x2="{f1(b[0])}" y2="{f1(b[1])}" stroke="{BORDER}" stroke-width="1"/>')
    for d in (0, 0.5, 1.0):
        a, b = S(-1, d, 0), S(n, d, 0)
        grid.append(f'<line x1="{f1(a[0])}" y1="{f1(a[1])}" x2="{f1(b[0])}" y2="{f1(b[1])}" stroke="{BORDER}" stroke-width="1"/>')
    c.add("".join(grid))
    c.d(f'<linearGradient id="face" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#E9822F"/><stop offset=".55" stop-color="#8F4A1C"/><stop offset="1" stop-color="#2E1B0E"/></linearGradient>')
    roofs, fronts = [], []
    for i in range(n - 1):
        h1, h2 = hs[i], hs[i + 1]
        ratio = ((h1 + h2) / 2 - 10) / (hmax - 10)
        roof = [S(i, 0, h1), S(i + 1, 0, h2), S(i + 1, 1, h2), S(i, 1, h1)]
        front = [S(i, 0, 0), S(i + 1, 0, 0), S(i + 1, 0, h2), S(i, 0, h1)]
        ox, oy = S(i, .5, 0)
        fx, fy = S(i, 0, 0)
        dl = f"animation-delay:{f1(i * .035)}s"
        roofs.append(f'<polygon class="rb" style="transform-origin:{f1(ox)}px {f1(oy)}px;{dl}" points="{P(roof)}" fill="{mix(BUTTER, TANG, min(1, ratio * 1.1))}" stroke="#00000033" stroke-width=".5"/>')
        fronts.append(f'<polygon class="rb" style="transform-origin:{f1(fx)}px {f1(fy)}px;{dl}" points="{P(front)}" fill="url(#face)"/>')
    # end cap on the left side
    cap = [S(0, 0, 0), S(0, 1, 0), S(0, 1, hs[0]), S(0, 0, hs[0])]
    c.add("".join(roofs) + f'<polygon points="{P(cap)}" fill="#5B3012"/>' + "".join(fronts))
    c.anim("@keyframes rise{0%{transform:scaleY(0)}30%{transform:scaleY(1.04)}38%,86%{transform:scaleY(1)}94%,100%{transform:scaleY(0)}}.rb{animation:rise 9s ease-out infinite both}")
    # dot riding the ridge
    ridge = [S(i, .5, hs[i]) for i in range(n)]
    path = "M" + " L".join(f"{f1(x)},{f1(y)}" for x, y in ridge)
    pk = counts.index(max(counts))
    dot_anim = (f'<circle r="11" fill="{BUTTER}" opacity=".25"><animateMotion dur="7s" repeatCount="indefinite" path="{path}"/></circle>'
                f'<circle r="5" fill="{TEXT}"><animateMotion dur="7s" repeatCount="indefinite" path="{path}"/></circle>')
    dot_still = f'<circle cx="{f1(ridge[pk][0])}" cy="{f1(ridge[pk][1])}" r="5" fill="{TEXT}"/>'
    c.add(c.layer(dot_anim, dot_still))
    # peak tag
    px_, py_ = ridge[pk]
    if max(counts) > 0:
        txt = f"peak · {max(counts)} on {ordinal(days[pk]['date'])}"
    else:
        txt = "no contributions in this window yet"
    tw = FONTS["mono"].w(txt, 12) + 24
    tx = min(max(px_ - tw / 2, 24), W - 24 - tw)
    ty = max(py_ - 62, 52)
    c.add(f'<g class="ptag"><rect x="{f1(tx)}" y="{f1(ty)}" width="{f1(tw)}" height="28" rx="8" fill="#17191D" stroke="{TANG}"/>'
          + c.t(tx + 12, ty + 19, txt, "mono", 12, TEXT) + "</g>")
    c.anim("@keyframes ptg{0%,34%{opacity:0}40%,86%{opacity:1}92%,100%{opacity:0}}.ptag{animation:ptg 9s linear infinite}")
    a, b = S(0, -.8, 0), S(n - 1, -.8, 0)
    c.add(c.t(a[0], a[1] + 24, ordinal(days[0]["date"]), "mono", 12, MUTED) + c.t(b[0], b[1] + 24, ordinal(days[-1]["date"]), "mono", 12, MUTED, "end"))
    c.add(c.t(W - 28, 38, f"{sum(counts)} contributions in 60 days", "mono", 13, TANG, "end"))
    if D.get("sample"):
        c.add(tag(c, W - 24, H - 16, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 8: trophy cabinet
TIERS = {
    "gold": ("GOLD", ["#7A4C0C", "#FFE08A", "#E0A12C", "#7A4C0C"], BUTTER),
    "silver": ("SILVER", ["#5B6068", "#F2F4F7", "#AEB4BD", "#4A4E55"], "#C9CED6"),
    "bronze": ("BRONZE", ["#4A2A12", "#E9A06A", "#B8693A", "#4A2A12"], "#D98B55"),
}


def tier_of(v, th):
    if v >= th[2]:
        return "gold", 1.0, None
    if v >= th[1]:
        return "silver", (v - th[1]) / (th[2] - th[1]), th[2]
    if v >= th[0]:
        return "bronze", (v - th[0]) / (th[1] - th[0]), th[1]
    return "bronze", max(0.0, v / th[0]), th[0]


def card_trophies(D):
    H = 510
    c = Card("08-trophy-cabinet", W, H, "Trophy cabinet: seven trophies ranked gold, silver or bronze")
    c.add(tag(c, 28, 38, "// trophy cabinet", MUTED))
    years = ((TODAY - D["created"]).days / 365.25) if D.get("created") else 0
    items = [("Commits", D["commits"], (100, 500, 1000)), ("Stars", D["stars"], (1, 10, 50)), ("Pull requests", D["prs"], (1, 10, 50)),
             ("Repositories", D["repos_total"], (5, 15, 30)), ("Followers", D["followers"], (1, 10, 50)),
             ("Issues", D["issues"], (1, 10, 50)), ("Years on GitHub", int(years), (1, 3, 5))]
    # cylindrical metal gradients
    for k, (_, stops, _) in TIERS.items():
        c.d(f'<linearGradient id="m-{k}" x1="0" y1="0" x2="1" y2="0">'
            f'<stop offset="0" stop-color="{stops[0]}"/><stop offset=".28" stop-color="{stops[1]}"/><stop offset=".6" stop-color="{stops[2]}"/><stop offset="1" stop-color="{stops[3]}"/></linearGradient>')
    c.d('<linearGradient id="spot" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFF6DC" stop-opacity=".16"/><stop offset="1" stop-color="#FFF6DC" stop-opacity="0"/></linearGradient>'
        '<linearGradient id="slide" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".7"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
        '<radialGradient id="pool" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#FFE9B0" stop-opacity=".25"/><stop offset="1" stop-color="#FFE9B0" stop-opacity="0"/></radialGradient>')
    bowl = "M-34 -70 L34 -70 C34 -20 20 -4 0 0 C-20 -4 -34 -20 -34 -70 Z"
    handle_l = "M-33 -62 C-58 -62 -56 -30 -26 -26"
    handle_r = "M33 -62 C58 -62 56 -30 26 -26"
    c.d(f'<clipPath id="tclip"><path d="{bowl}"/><rect x="-7" y="-2" width="14" height="30"/><rect x="-27" y="26" width="54" height="11" rx="3"/><rect x="-35" y="36" width="70" height="10" rx="3"/></clipPath>')
    slot = W / len(items)
    for i, (name, val, th) in enumerate(items):
        x = slot * (i + .5)
        tier, prog, nxt = tier_of(val, th)
        label, stops, accent = TIERS[tier]
        # spotlight
        c.add(f'<polygon class="spl" style="animation-delay:{f1(i * .4)}s" points="{f1(x - 16)},58 {f1(x + 16)},58 {f1(x + 78)},392 {f1(x - 78)},392" fill="url(#spot)"/>')
        c.add(f'<ellipse cx="{f1(x)}" cy="394" rx="86" ry="14" fill="url(#pool)"/>')
        # pedestal
        c.add(iso_box(x, 400, 46, 40, "#2B2E34", "#16181C", "#1E2025", "ped"))
        top_y = 400 - 40 - 23
        ty = top_y - 46 + 4
        eng = (c.t(0, -38, label, "b800", 12, "#FFF1C8", "middle", attrs='opacity=".55"').replace('y="-38"', 'y="-37"')
               + c.t(0, -38, label, "b800", 12, "#2B1805", "middle", attrs='opacity=".85"'))
        c.add(f'<g transform="translate({f1(x)} {f1(ty)})"><g class="turn" style="animation-delay:{f1(i * .5)}s">'
              f'<g fill="url(#m-{tier})" stroke="{stops[3]}" stroke-width="1.2" stroke-linejoin="round">'
              f'<path d="{bowl}"/><rect x="-7" y="-2" width="14" height="30"/><rect x="-27" y="26" width="54" height="11" rx="3"/><rect x="-35" y="36" width="70" height="10" rx="3"/></g>'
              f'<path d="{handle_l}" fill="none" stroke="url(#m-{tier})" stroke-width="7" stroke-linecap="round"/>'
              f'<path d="{handle_r}" fill="none" stroke="url(#m-{tier})" stroke-width="7" stroke-linecap="round"/>'
              f'<g clip-path="url(#tclip)"><rect class="slide" x="-60" y="-80" width="36" height="140" fill="url(#slide)" style="animation-delay:{f1(i * .6)}s"/></g>'
              f'{eng}</g></g>')
        # label + progress
        c.add(c.t(x, 436, name, "b700", 16, TEXT, "middle") + c.t(x, 456, fmt_num(val), "b800", 18, accent, "middle"))
        bw = 120
        c.add(f'<rect x="{f1(x - bw / 2)}" y="468" width="{bw}" height="6" rx="3" fill="#1C1E22"/>'
              f'<rect class="pb" x="{f1(x - bw / 2)}" y="468" width="{f1(bw * max(prog, 0.02))}" height="6" rx="3" fill="{accent}" style="animation-delay:{f1(i * .15)}s"/>')
        cap = "max tier" if nxt is None else f"next: {fmt_num(nxt)}"
        c.add(c.t(x, 494, cap, "mono", 11, MUTED, "middle"))
    c.css(".turn,.slide,.pb{transform-box:fill-box}.turn{transform-origin:center}.pb{transform-origin:left}")
    c.anim("@keyframes turn{0%,100%{transform:scaleX(1)}25%{transform:scaleX(.82)}50%{transform:scaleX(1)}75%{transform:scaleX(.82)}}"
           "@keyframes slide{0%{transform:translateX(0)}100%{transform:translateX(100px)}}@keyframes spl{0%,100%{opacity:.75}50%{opacity:1}}"
           "@keyframes pbg{from{transform:scaleX(0)}to{transform:scaleX(1)}}"
           ".turn{animation:turn 7s ease-in-out infinite}.slide{animation:slide 3.4s linear infinite}.spl{animation:spl 5s ease-in-out infinite}"
           ".pb{animation:pbg 1.2s ease-out both}")
    if D.get("sample"):
        c.add(tag(c, W - 24, 38, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 9: GitHub achievements
def glyph(name):
    """Original line glyphs (about 52x52, centred on 0,0) matched to achievement names."""
    n = name.lower()
    s = 'fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"'
    if "shark" in n:
        return f'<g {s}><path d="M-20 14 C-10 14 -6 -4 2 -22 C6 -8 18 4 20 14 Z"/><path d="M-22 22 q6 -5 11 0 t11 0 t11 0 t11 0"/></g>'
    if "quickdraw" in n:
        return f'<g {s}><path d="M6 -24 L-14 4 H0 L-6 24 L16 -6 H2 Z"/></g>'
    if "yolo" in n:
        return f'<g {s}><path d="M0 -24 C10 -14 10 4 4 14 H-4 C-10 4 -10 -14 0 -24 Z"/><circle cx="0" cy="-8" r="3.5"/><path d="M-8 12 L-16 22 M8 12 L16 22 M0 18 V26"/></g>'
    if "star" in n:
        return f'<g {s}><path d="M0 -24 L7 -8 L24 -6 L11 6 L15 24 L0 15 L-15 24 L-11 6 L-24 -6 L-7 -8 Z"/></g>'
    if "galaxy" in n or "brain" in n:
        return f'<g {s}><circle r="5"/><ellipse rx="24" ry="10" transform="rotate(-25)"/><ellipse rx="24" ry="10" transform="rotate(35)"/></g>'
    if "pair" in n:
        return f'<g {s}><circle cx="-9" cy="0" r="14"/><circle cx="9" cy="0" r="14"/></g>'
    if "arctic" in n or "vault" in n:
        return f'<g {s}><path d="M0 -24 V24 M-21 -12 L21 12 M-21 12 L21 -12"/><path d="M-5 -20 L0 -15 L5 -20 M-5 20 L0 15 L5 20"/></g>'
    if "sponsor" in n or "heart" in n:
        return f'<g {s}><path d="M0 20 C-26 2 -20 -18 -8 -18 C-3 -18 0 -14 0 -10 C0 -14 3 -18 8 -18 C20 -18 26 2 0 20 Z"/></g>'
    if "open" in n or "sourcerer" in n:
        return f'<g {s}><path d="M-20 20 L10 -10"/><path d="M12 -26 V-14 M6 -20 H18 M-4 -22 V-16 M-7 -19 H-1 M20 -4 V2 M17 -1 H23"/></g>'
    return f'<g {s}><path d="M0 -24 L22 0 L0 24 L-22 0 Z"/></g>'


LOCKED = ["Pull Shark", "Quickdraw", "YOLO", "Starstruck", "Galaxy Brain", "Pair Extraordinaire"]


def hex_points(cx, cy, r):
    return " ".join(f"{f1(cx + r * math.cos(math.radians(60 * k - 90)))},{f1(cy + r * math.sin(math.radians(60 * k - 90)))}" for k in range(6))


def card_achievements(D):
    ach = list(D.get("achievements") or [])
    locked = not ach
    show = (ach if ach else [(n, 0) for n in LOCKED])[:8]
    H = 330
    c = Card("09-achievements", W, H, "GitHub achievements as hexagon badges")
    c.add(tag(c, 28, 38, "// github achievements", MUTED))
    pal = [TANG, BUTTER, SAGE, BLUSH]
    n = len(show)
    slot = (W - 60) / max(n, 1)
    for i, (name, tier) in enumerate(show):
        cx, cy, r = 30 + slot * (i + .5), 150, 62
        col = pal[i % 4] if not locked else "#4A4D54"
        glyph_col = col if not locked else "#5E626A"
        c.d(f'<linearGradient id="hx{i}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{mix(col, BG, .55)}"/><stop offset="1" stop-color="{mix(col, BG, .85)}"/></linearGradient>')
        dash = ' stroke-dasharray="6 6"' if locked else ""
        c.add(f'<g class="hx" style="animation-delay:{f1(i * .35)}s">'
              f'<polygon points="{hex_points(cx, cy, r)}" fill="url(#hx{i})" stroke="{col}" stroke-width="3" stroke-linejoin="round"{dash}/>'
              f'<polygon points="{hex_points(cx, cy, r - 9)}" fill="none" stroke="{col}" stroke-opacity=".35"/>'
              f'<g transform="translate({f1(cx)} {f1(cy)})" style="color:{glyph_col}">{glyph(name)}</g>')
        if tier and tier > 1:
            cw = FONTS["b800"].w(f"x{tier}", 14) + 18
            c.add(f'<rect x="{f1(cx + r * .45)}" y="{f1(cy - r * .98)}" width="{f1(cw)}" height="24" rx="12" fill="{col}"/>'
                  + c.t(cx + r * .45 + cw / 2, cy - r * .98 + 17, f"x{tier}", "b800", 14, "#1A1208", "middle"))
        c.add("</g>")
        c.add(c.t(cx, cy + r + 36, name, "b700", 16, TEXT if not locked else MUTED, "middle"))
        if locked:
            c.add(c.t(cx, cy + r + 56, "not yet unlocked", "mono", 11, "#6F6A63", "middle"))
    c.css(".hx{transform-box:fill-box;transform-origin:center}")
    c.anim("@keyframes hxin{0%{transform:scale(0) rotate(-200deg);opacity:0}8%{transform:scale(1.12) rotate(0);opacity:1}11%{transform:scale(1) rotate(0);opacity:1}"
           "55%{transform:scaleX(1)}60%{transform:scaleX(0)}65%,100%{transform:scaleX(1);opacity:1}}.hx{animation:hxin 12s ease-out infinite both}")
    if locked:
        c.add(c.t(W - 28, 38, "0 unlocked · the badges I am aiming for", "mono", 13, MUTED, "end"))
    if D.get("sample"):
        c.add(tag(c, W - 24, H - 16, "SAMPLE DATA", BUTTER, "end"))
    return c


# ============================================================================= CARD 10: competitive programming
def next_milestone(v, ms):
    for m in ms:
        if v < m:
            return m
    return ms[-1]


def card_cp(D):
    H = 300
    c = Card("10-competitive-programming", W, H, "Competitive programming: LeetCode and CodeChef")
    c.add(tag(c, 28, 38, "// competitive programming", MUTED))
    L, K = P["leetcode"], P["codechef"]
    c.d(icon_defs(["leetcode", "codechef"]))
    c.d(f'<linearGradient id="shine" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".38"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>')
    DARK = "#1B1109"
    cw, ch, y0 = 600, 214, 62
    specs = [
        ("LeetCode", TANG, "leetcode", PROFILE["leetcode"], L, [
            ("Solved", L.get("solved")), ("Rating", L.get("rating")), ("Contests", L.get("contests"))], (50, 100, 250, 500, 1000), "solved"),
        ("CodeChef", BLUSH, "codechef", PROFILE["codechef"], K, [
            ("Rating", K.get("rating")), ("Solved", K.get("solved")), ("Contests", K.get("contests"))], (1400, 1600, 1800, 2000, 2200), "rating"),
    ]
    for i, (name, col, slug, url, data, metrics, ms, key) in enumerate(specs):
        x = 20 + i * (cw + 20)
        c.d(f'<clipPath id="cp{i}"><rect x="{x}" y="{y0}" width="{cw}" height="{ch}" rx="20"/></clipPath>')
        val = data.get(key)
        nxt = next_milestone(val or 0, ms)
        prog = min(1.0, (val or 0) / nxt)
        parts = [f'<g class="float" style="animation-delay:{i * .8}s"><rect x="{x}" y="{y0}" width="{cw}" height="{ch}" rx="20" fill="{col}"/>'
                 f'<g clip-path="url(#cp{i})"><g opacity=".2">{logo(slug, x + cw - 190, y0 + 20, 170, DARK)}</g>'
                 f'<rect class="shn" x="{x - 120}" y="{y0 - 10}" width="110" height="{ch + 20}" fill="url(#shine)" style="animation-delay:{i * 1.2}s"/></g>']
        parts.append(c.t(x + 28, y0 + 48, name, "b800", 30, DARK))
        parts.append(f'<a href="{esc(url)}">' + c.t(x + 28, y0 + 70, url.replace("https://", "").replace("www.", ""), "mono", 12, DARK, attrs='opacity=".7"') + "</a>")
        mx = x + 28
        for label, v in metrics:
            vtxt = "—" if v is None else f"{v:,}"
            parts.append(c.t(mx, y0 + 128, vtxt, "b800", 38, DARK) + c.t(mx, y0 + 148, label.lower(), "mono", 12, DARK, attrs='opacity=".7"'))
            mx += max(120, FONTS["b800"].w(vtxt, 38) + 40)
        parts.append(f'<rect x="{x + 28}" y="{y0 + 168}" width="{cw - 56}" height="9" rx="4.5" fill="{DARK}" opacity=".18"/>'
                     f'<rect class="pbar" x="{x + 28}" y="{y0 + 168}" width="{f1((cw - 56) * max(prog, .015))}" height="9" rx="4.5" fill="{DARK}"/>')
        note = f"{key} {val:,} → next milestone {nxt:,}" if val else f"add your {key} in profile/platforms.json"
        note += "" if data.get("live") else "  ·  snapshot"
        parts.append(c.t(x + 28, y0 + 197, note, "mono", 11, DARK, attrs='opacity=".75"'))
        parts.append("</g>")
        c.add("".join(parts))
    c.css(".float,.shn,.pbar{transform-box:fill-box}.pbar{transform-origin:left}")
    c.anim("@keyframes flt{0%,100%{transform:translateY(0)}50%{transform:translateY(-5px)}}@keyframes shn{0%{transform:translateX(0)}45%,100%{transform:translateX(860px)}}"
           "@keyframes pbk{from{transform:scaleX(0)}to{transform:scaleX(1)}}"
           ".float{animation:flt 5s ease-in-out infinite}.shn{animation:shn 6s ease-in-out infinite}.pbar{animation:pbk 1.4s ease-out both}")
    return c


# ============================================================================= CARD 11: project cards
PROJECT_CARDS = [
    ("AI-Content-Evaluation-Agent-and-WordPress-Publishing",
     "FastAPI app where an LLM scores documents against a rubric and approved ones are published to WordPress.",
     ["python", "fastapi", "openai", "postgresql", "wordpress"], TANG),
    ("Change-Data-Capture",
     "Real-time CDC pipeline streaming PostgreSQL changes into Neo4j knowledge graphs with Kafka and Debezium.",
     ["python", "postgresql", "apachekafka", "neo4j", "docker"], BUTTER),
    ("Broken-Rag",
     "RAG system with a chat interface for asking questions over your own documents.",
     ["python"], SAGE),
    ("Color-Detection-for-Color-Blindness-People",
     "Python project that detects colours to help people with colour blindness tell them apart.",
     ["python"], BLUSH),
]


def card_project(D, idx):
    name, desc, tech, col = PROJECT_CARDS[idx]
    letters = "abcd"[idx]
    H = 214
    c = Card(f"11{letters}-project", HALF, H, f"Project: {name}")
    DARK = "#1B1109"
    repo = next((r for r in D.get("repos", []) if r["name"].lower() == name.lower()), None)
    lang = (repo or {}).get("lang") or "Python"
    c.d(icon_defs(tech + ["github"]))
    c.d(f'<clipPath id="pc"><rect x="0" y="0" width="{HALF}" height="{H}" rx="18"/></clipPath>'
        '<linearGradient id="shine" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".38"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>')
    c.add(f'<g class="float" style="animation-delay:{idx * .7}s"><rect x="0.5" y="0.5" width="{HALF - 1}" height="{H - 1}" rx="18" fill="{col}"/>'
          f'<g clip-path="url(#pc)"><g opacity=".14">{logo("github", HALF - 150, 36, 130, DARK)}</g>'
          f'<rect class="shn" x="-120" y="0" width="100" height="{H}" fill="url(#shine)" style="animation-delay:{idx * 1.1}s"/></g>')
    size = min(24, 450 / FONTS["b800"].w(name, 1))
    c.add(c.t(26, 54, name, "b800", size, DARK))
    pw = FONTS["mono"].w("Public", 12) + 22
    c.add(f'<rect x="{HALF - 26 - pw}" y="28" width="{f1(pw)}" height="24" rx="12" fill="none" stroke="{DARK}" stroke-opacity=".6"/>'
          + c.t(HALF - 26 - pw / 2, 44, "Public", "mono", 12, DARK, "middle"))
    for j, line in enumerate(wrap(desc, FONTS["b500"], 17, HALF - 52)[:2]):
        c.add(c.t(26, 90 + j * 24, line, "b500", 17, DARK, attrs='opacity=".85"'))
    # language pill
    lw = FONTS["b700"].w(lang, 14) + 40
    c.add(f'<rect x="26" y="146" width="{f1(lw)}" height="32" rx="16" fill="{DARK}"/><circle cx="46" cy="162" r="5" fill="{col}"/>'
          + c.t(58, 167, lang, "b700", 14, TEXT))
    tx = 26 + lw + 14
    for sl in tech:
        c.add(f'<circle cx="{f1(tx + 16)}" cy="162" r="16" fill="{DARK}" fill-opacity=".12"/>{logo(sl, tx + 6, 152, 20, DARK)}')
        tx += 40
    c.add("</g>")
    c.css(".float,.shn{transform-box:fill-box}")
    c.anim("@keyframes flt{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}@keyframes shn{0%{transform:translateX(0)}45%,100%{transform:translateX(780px)}}"
           ".float{animation:flt 5s ease-in-out infinite}.shn{animation:shn 6s ease-in-out infinite}")
    return c


# ============================================================================= CARD 12: link buttons + footer
def icon_globe(x, y, size, col):
    k = size / 24
    return (f'<g transform="translate({f1(x)} {f1(y)}) scale({f1(k)})" fill="none" stroke="{col}" stroke-width="1.8" stroke-linecap="round">'
            f'<circle cx="12" cy="12" r="9.5"/><ellipse cx="12" cy="12" rx="4.2" ry="9.5"/><path d="M2.5 12h19M4 7h16M4 17h16"/></g>')


LINKS = [("email", "Email", "gmail", "mailto:" + PROFILE["email"], TANG),
         ("linkedin", "LinkedIn", "linkedin", PROFILE["linkedin"], BUTTER),
         ("portfolio", "Portfolio", None, PROFILE["portfolio"], SAGE),
         ("leetcode", "LeetCode", "leetcode", PROFILE["leetcode"], BLUSH),
         ("codechef", "CodeChef", "codechef", PROFILE["codechef"], TANG)]


def card_link(D, idx):
    key, label, slug, url, col = LINKS[idx]
    c = Card(f"12{'abcde'[idx]}-link-{key}", 232, 84, f"Link: {label}")
    if slug:
        c.d(icon_defs([slug]))
    c.d(f'<linearGradient id="glow" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{col}" stop-opacity="0"/><stop offset=".5" stop-color="{col}"/><stop offset="1" stop-color="{col}" stop-opacity="0"/></linearGradient>'
        f'<linearGradient id="glowb" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{col}" stop-opacity="0"/><stop offset=".5" stop-color="{col}" stop-opacity=".55"/><stop offset="1" stop-color="{col}" stop-opacity="0"/></linearGradient>')
    ic = logo(slug, 28, 22, 30, col) if slug else icon_globe(28, 22, 30, col)
    c.add(ic + c.t(74, 49, label, "b700", 19, TEXT))
    c.add(f'<rect class="gl" x="28" y="66" width="176" height="3" rx="1.5" fill="url(#glow)"/>'
          f'<rect class="gl" x="28" y="64" width="176" height="7" rx="3.5" fill="url(#glowb)" opacity=".5"/>')
    c.css(".gl{transform-box:fill-box;transform-origin:center}")
    c.anim("@keyframes glo{0%,100%{opacity:.45;transform:scaleX(.7)}50%{opacity:1;transform:scaleX(1)}}.gl{animation:glo 3.2s ease-in-out infinite}")
    return c


def card_footer(D):
    c = Card("12f-footer", W, 96, "Footer")
    msg = "Thanks for stopping by — let's build something that scales."
    mono = FONTS["mono"]
    size = 22
    wtxt = mono.w(msg, size)
    x0 = (W - wtxt) / 2
    n = len(msg)
    c.add(c.t(x0, 58, msg, "mono", size, TEXT))
    c.add(f'<rect class="fcov" x="{f1(x0 - 4)}" y="28" width="{f1(wtxt + 60)}" height="40" fill="{BG}"/>'
          f'<g class="fcur"><rect x="{f1(x0)}" y="32" width="12" height="30" fill="{TANG}"/></g>')
    c.css(".fcov{display:none}.fcur{display:none}")
    c.anim(f".fcov{{display:inline;animation:fty 10s linear infinite}}.fcur{{display:inline;animation:ftc 10s linear infinite}}"
           f"@keyframes fty{{0%{{transform:translateX(0);animation-timing-function:steps({n},end)}}55%{{transform:translateX({f1(wtxt)}px)}}"
           f"90%{{transform:translateX({f1(wtxt)}px);animation-timing-function:steps({n},end)}}98%,100%{{transform:translateX(0)}}}}"
           f"@keyframes ftc{{0%{{transform:translateX(0);animation-timing-function:steps({n},end)}}55%{{transform:translateX({f1(wtxt)}px)}}"
           f"90%{{transform:translateX({f1(wtxt)}px);animation-timing-function:steps({n},end)}}98%,100%{{transform:translateX(0)}}}}")
    return c


# ============================================================================= main
CARDS = ([card_header, card_about, card_tech, card_stats, card_langs, card_streak, card_tetris, card_ribbon,
          card_trophies, card_achievements, card_cp]
         + [lambda D, i=i: card_project(D, i) for i in range(4)]
         + [lambda D, i=i: card_link(D, i) for i in range(5)]
         + [card_footer])


def main():
    global D, P
    D = load_github()
    P = load_platforms()
    OUT.mkdir(parents=True, exist_ok=True)
    for fn in CARDS:
        card = fn(D)
        path = card.save()
        print(f"{path.name:28s} {path.stat().st_size / 1024:7.1f} KB")


if __name__ == "__main__":
    main()
