#!/usr/bin/env python3
"""Rebuild README.md with today's top trending GitHub repositories.

Python standard library only. Source order:
  1. github.com/trending (daily, weekly, monthly) - the real trending page
  2. GitHub Search API fallback (newest repos with the most stars) if the
     page can't be read or its layout changes.

Usage:  python scripts/update_trending.py [--limit 25] [--source auto|page|api]
Set GITHUB_TOKEN to raise the Search API rate limit (GitHub Actions does this).
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")
UA = "trending-repos-readme-bot"
# (trending-page key, label, API fallback window in days, API fallback minimum stars)
# Skip repos whose name or description matches these (adult content).
BLOCK_WORDS = re.compile(
    r"\b(adult|nsfw|porn\w*|hentai|xxx|sex\w*|erotic\w*|onlyfans|r18|jav|nude\w*|18\+)"
    r"|成人|色情|黄色|里番|エロ|アダルト",
    re.I,
)
PERIODS = [("daily", "Today", 3, 20), ("weekly", "This week", 7, 50), ("monthly", "This month", 30, 200)]


def fetch(url, accept="text/html"):
    headers = {"User-Agent": UA, "Accept": accept}
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace")


def clean(text):
    text = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def to_int(text):
    digits = re.sub(r"[^0-9]", "", text or "")
    return int(digits) if digits else 0


def is_blocked(repo):
    return bool(BLOCK_WORDS.search(f"{repo['name']} {repo['description']}"))


def is_english(repo):
    """True when at most 20% of the description's letters are non-Latin."""
    letters = [c for c in repo["description"] if c.isalpha()]
    if not letters:
        return True
    return sum(1 for c in letters if ord(c) > 0x24F) / len(letters) <= 0.2


def keep(repos, limit):
    return [r for r in repos if is_english(r) and not is_blocked(r)][:limit]


def from_page(since, limit):
    page = fetch(f"https://github.com/trending?since={since}&spoken_language_code=en")
    repos = []
    for block in re.findall(r'<article class="Box-row">(.*?)</article>', page, re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="/([^"/]+/[^"/]+)"', block, re.S)
        if not m:
            continue
        name = m.group(1)
        desc = re.search(r'<p class="col-9[^"]*">(.*?)</p>', block, re.S)
        lang = re.search(r'itemprop="programmingLanguage">(.*?)</span>', block, re.S)
        stars = re.search(r'href="/%s/stargazers"[^>]*>(.*?)</a>' % re.escape(name), block, re.S)
        gained = re.search(r'([\d,]+)\s+stars?\s+(today|this week|this month)', block)
        repos.append({
            "name": name,
            "url": f"https://github.com/{name}",
            "description": clean(desc.group(1)) if desc else "",
            "language": clean(lang.group(1)) if lang else "",
            "stars": to_int(clean(stars.group(1))) if stars else 0,
            "gained": to_int(gained.group(1)) if gained else None,
        })
    return keep(repos, limit)


def from_api(days, min_stars, limit):
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    q = urllib.parse.urlencode({"q": f"created:>{since} stars:>={min_stars}", "sort": "stars",
                                "order": "desc", "per_page": min(100, limit * 3)})
    data = json.loads(fetch(f"https://api.github.com/search/repositories?{q}",
                            accept="application/vnd.github+json"))
    return keep([{
        "name": r["full_name"],
        "url": r["html_url"],
        "description": (r.get("description") or "").strip(),
        "language": r.get("language") or "",
        "stars": r.get("stargazers_count", 0),
        "gained": None,
    } for r in data.get("items", [])], limit)


def collect(source, limit):
    results, used = {}, set()
    for since, _label, days, min_stars in PERIODS:
        repos = []
        if source in ("auto", "page"):
            try:
                repos = from_page(since, limit)
                if repos:
                    used.add("page")
            except Exception as exc:  # network error or blocked
                print(f"trending page ({since}) failed: {exc}", file=sys.stderr)
        if not repos and source in ("auto", "api"):
            repos = from_api(days, min_stars, limit)
            used.add("api")
        results[since] = repos
    return results, used


def cell(text, width=140):
    text = (text or "").replace("|", "\\|")
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def render(results, used):
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    source = ("the [GitHub trending page](https://github.com/trending)" if used == {"page"}
              else "the GitHub Search API (newest repositories with the most stars)" if used == {"api"}
              else "the GitHub trending page, with the Search API as a fallback")
    out = [
        '<a name="top"></a>',
        "",
        "# Top Trending GitHub Repositories",
        "",
        "A daily updated list of the GitHub repositories everyone is starring right now: "
        "today, this week and this month. A GitHub Action rebuilds this page every day, "
        "so it stays current without anyone editing it by hand. The list shows English "
        "repositories only and leaves out adult content.",
        "",
        f"**Last updated:** {now}  ",
        f"**Source:** {source}",
        "",
        "## Table of Contents",
        "",
    ]
    for i, (since, label, *_rest) in enumerate(PERIODS, 1):
        out.append(f"{i}. [Trending {label.lower()}](#trending-{label.lower().replace(' ', '-')})")
    out += [f"{len(PERIODS) + 1}. [How it works](#how-it-works)", ""]

    for since, label, *_rest in PERIODS:
        repos = results.get(since, [])
        show_gained = any(r["gained"] is not None for r in repos)
        out += [f"## Trending {label.lower()}", ""]
        if not repos:
            out += ["_No data this run._", ""]
        else:
            head = "| # | Repository | Description | Language | Stars |"
            sep = "|---|---|---|---|---:|"
            if show_gained:
                head += f" Stars {label.lower()} |"
                sep += "---:|"
            out += [head, sep]
            for n, r in enumerate(repos, 1):
                row = (f"| {n} | [{cell(r['name'], 60)}]({r['url']}) | {cell(r['description'])} "
                       f"| {cell(r['language'], 30) or '-'} | {r['stars']:,} |")
                if show_gained:
                    row += f" {r['gained']:,} |" if r["gained"] is not None else " - |"
                out.append(row)
            out.append("")
        out += ["**[⬆ Back To Top](#top)**", ""]

    out += [
        "## How it works",
        "",
        "- `scripts/update_trending.py` reads the trending lists and rewrites this README. "
        "It uses only the Python standard library.",
        "- `.github/workflows/update-trending.yml` runs it every day at 00:30 UTC and commits the change.",
        "- Run it yourself: `python scripts/update_trending.py --limit 25`",
        "",
        "**[⬆ Back To Top](#top)**",
        "",
        "## License",
        "",
        "[MIT](LICENSE)",
        "",
    ]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--source", choices=["auto", "page", "api"], default="auto")
    args = ap.parse_args()
    results, used = collect(args.source, args.limit)
    if not any(results.values()):
        sys.exit("No repositories found; README left unchanged.")
    with open(README, "w", encoding="utf-8") as fh:
        fh.write(render(results, used))
    print(f"README.md updated ({', '.join(sorted(used))}): "
          + ", ".join(f"{k}={len(v)}" for k, v in results.items()))


if __name__ == "__main__":
    main()
