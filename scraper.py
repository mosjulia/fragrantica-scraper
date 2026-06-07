"""
Fragrantica batch perfume scraper (cloudscraper edition).

For every perfume URL in a text file, extracts:
  - brand, perfume name
  - fragrance notes (top / middle / base pyramid)
  - main accords WITH their percentage strength
...and writes one grouped CSV row per perfume.

WHAT THE "%" ACTUALLY IS:
  Individual notes (Bergamot, Pepper, ...) have NO percentage on Fragrantica;
  they are only grouped into top/middle/base. Only the "main accords"
  (Fresh Spicy, Amber, ...) carry a percentage — the inline width of each
  colored bar (e.g. style="width: 84.2%"). That is what we capture.

WHY A COOKIE IS NEEDED:
  Fragrantica serves Cloudflare's INTERACTIVE JS challenge ("Just a moment..."),
  which cloudscraper cannot solve on its own. The workaround is to reuse a
  `cf_clearance` cookie you obtain once in a normal browser:

    1. Open any fragrantica.com perfume page in Chrome/Safari; let it fully load.
    2. DevTools (Cmd+Opt+I) -> Application -> Cookies -> https://www.fragrantica.com
       -> copy the value of  cf_clearance.
    3. DevTools Console: type  navigator.userAgent  and copy that string.
    4. Run this script; it will PROMPT you to paste both.

  The cookie + User-Agent must come from the SAME browser session, and the
  cookie expires after ~30 min (then re-copy it).

SETUP:
    pip install cloudscraper beautifulsoup4

USAGE:
    python scraper.py                  # reads links.txt, writes perfumes.csv
    python scraper.py my_links.txt out.csv

LINKS FILE FORMAT (links.txt):
    One URL per line. Blank lines and lines starting with # are ignored.
        https://www.fragrantica.com/perfume/Dior/Sauvage-31861.html
        https://www.fragrantica.com/perfume/Chanel/Bleu-de-Chanel-9099.html
"""

import os
import re
import csv
import sys
import json
import time

import cloudscraper
from bs4 import BeautifulSoup

DEFAULT_LINKS_FILE = "links.txt"
DEFAULT_OUTPUT_CSV = "perfumes.csv"
DELAY_BETWEEN_REQUESTS = 2.0  # seconds, be polite to the server

_CHALLENGE_MARKERS = ("just a moment", "cf-chl", "enable javascript", "/cdn-cgi/challenge")
_DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def _looks_like_challenge(html: str) -> bool:
    low = html.lower()
    return any(m in low for m in _CHALLENGE_MARKERS) or "/notes/" not in low


# --------------------------------------------------------------------------- #
# Inputs (prompted)
# --------------------------------------------------------------------------- #
def prompt_credentials() -> tuple[str, str]:
    """Ask for the cf_clearance cookie and User-Agent (env vars override)."""
    cookie = os.environ.get("CF_CLEARANCE", "").strip()
    if not cookie:
        cookie = input("Paste your cf_clearance cookie value: ").strip()
    if not cookie:
        sys.exit("[!] No cf_clearance cookie given — cannot get past Cloudflare. Aborting.")

    ua = os.environ.get("USER_AGENT", "").strip()
    if not ua:
        entered = input(
            "Paste your browser User-Agent (navigator.userAgent),\n"
            "or press Enter to use a default: "
        ).strip()
        ua = entered or _DEFAULT_UA
    return cookie, ua


def read_links(path: str) -> list[str]:
    if not os.path.exists(path):
        sys.exit(f"[!] Links file not found: {path}\n    Create it with one URL per line.")
    links = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                links.append(line)
    if not links:
        sys.exit(f"[!] No URLs found in {path}.")
    return links


# --------------------------------------------------------------------------- #
# Fetch
# --------------------------------------------------------------------------- #
def make_scraper():
    return cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "darwin", "mobile": False}
    )


def fetch_html(scraper, url: str, cookie: str, ua: str) -> str | None:
    """Return HTML, or None if Cloudflare blocked the request."""
    headers = {"User-Agent": ua}
    cookies = {"cf_clearance": cookie}
    try:
        resp = scraper.get(url, headers=headers, cookies=cookies, timeout=60)
    except Exception as e:
        print(f"    request error: {e}", file=sys.stderr)
        return None
    if resp.status_code != 200 or _looks_like_challenge(resp.text):
        print(f"    blocked (HTTP {resp.status_code})", file=sys.stderr)
        return None
    return resp.text


# --------------------------------------------------------------------------- #
# Robustness helpers
# --------------------------------------------------------------------------- #
def first_text(soup, selectors):
    for sel in selectors:
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            return el.get_text(strip=True)
    return ""


def load_jsonld(soup) -> dict:
    for tag in soup.find_all("script", type="application/ld+json"):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = data if isinstance(data, list) else data.get("@graph", [data])
        for obj in candidates if isinstance(candidates, list) else [candidates]:
            if isinstance(obj, dict) and "name" in obj:
                return obj
    return {}


# --------------------------------------------------------------------------- #
# Extractors
# --------------------------------------------------------------------------- #
def extract_brand_name(soup) -> tuple[str, str, str]:
    ld = load_jsonld(soup)

    name = ld.get("name", "") if isinstance(ld.get("name"), str) else ""
    brand = ""
    brand_field = ld.get("brand")
    if isinstance(brand_field, dict):
        brand = brand_field.get("name", "")
    elif isinstance(brand_field, str):
        brand = brand_field

    if not brand:
        brand = first_text(soup, ['[itemprop="brand"]', 'span[itemprop="name"]'])
    if not name:
        name = first_text(soup, ["h1"])

    full_title = first_text(soup, ["h1"]) or name
    if brand and brand in name:
        name = name.replace(brand, "").strip()
    name = re.sub(r"\bfor (men|women).*$", "", name, flags=re.I).strip()
    return brand, name, full_title


def find_pyramid(soup):
    pyramid = soup.select_one("#pyramid")
    if pyramid:
        return pyramid
    heading = soup.find(string=re.compile(r"(top|middle|heart|base)\s+notes", re.I))
    if heading:
        node = heading
        for _ in range(6):
            node = node.parent
            if node and node.select("a[href*='/notes/']"):
                return node
    containers = {}
    for a in soup.select("a[href*='/notes/']"):
        parent = a.find_parent()
        if parent:
            containers[parent] = containers.get(parent, 0) + 1
    if containers:
        return max(containers, key=containers.get).find_parent() or soup
    return None


def extract_notes(soup) -> dict:
    pyramid = find_pyramid(soup)
    if not pyramid:
        return {}
    notes = {"top": [], "middle": [], "base": [], "unspecified": []}
    current = "unspecified"
    for el in pyramid.find_all(["h3", "h4", "b", "a"]):
        text = el.get_text(strip=True)
        if not text:
            continue
        low = text.lower()
        if el.name in ("h3", "h4", "b") and "note" in low:
            if "top" in low:
                current = "top"
            elif "middle" in low or "heart" in low:
                current = "middle"
            elif "base" in low:
                current = "base"
            continue
        href = el.get("href", "") if el.name == "a" else ""
        if "/notes/" in href and text and text not in notes[current]:
            notes[current].append(text)
    return {k: v for k, v in notes.items() if v}


def extract_accords(soup) -> list:
    seen = {}
    for el in soup.find_all(style=re.compile(r"width:\s*[\d.]+\s*%")):
        m = re.search(r"width:\s*([\d.]+)\s*%", el.get("style", ""))
        if not m:
            continue
        label = el.get_text(strip=True)
        if not label or len(label) > 30 or any(c.isdigit() for c in label):
            continue
        pct = float(m.group(1))
        if label not in seen or pct > seen[label]:
            seen[label] = pct
    accords = [{"accord": k, "percent": v} for k, v in seen.items()]
    return sorted(accords, key=lambda a: -a["percent"])


def parse(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    brand, name, full_title = extract_brand_name(soup)
    return {
        "brand": brand,
        "name": name,
        "full_title": full_title,
        "main_accords": extract_accords(soup),
        "notes": extract_notes(soup),
    }


# --------------------------------------------------------------------------- #
# CSV row building (long / tidy format — one row per (perfume, feature))
# --------------------------------------------------------------------------- #
# Each perfume contributes several rows: one per accord and one per note. The
# header is FIXED, so it never grows as you add perfumes or encounter new
# accords/notes — you just get more rows. Pivot to a wide matrix on demand
# (see README) when you actually want to compare perfumes.
#
#   kind     : "accord" or "note"
#   feature  : the accord or note name
#   layer    : "" for accords; "top"/"middle"/"base" for notes
#   strength : 0-100 for accords; "" for notes (presence is implied by the row)
CSV_COLUMNS = ["brand", "name", "url", "status", "kind", "feature", "layer", "strength"]


def to_rows(url: str, data: dict | None, status: str) -> list[dict]:
    """Return one tidy row per accord and per note for this perfume."""
    base = {
        "brand": data["brand"] if data else "",
        "name": data["name"] if data else "",
        "url": url,
        "status": status,
    }
    # No data (BLOCKED/empty): still emit a single placeholder row so the
    # perfume shows up in the output.
    if not data or (not data["main_accords"] and not data["notes"]):
        return [base | {"kind": "", "feature": "", "layer": "", "strength": ""}]

    rows = []
    for a in data["main_accords"]:
        rows.append(base | {
            "kind": "accord",
            "feature": a["accord"],
            "layer": "",
            "strength": round(a["percent"], 1),
        })
    for layer, names in data["notes"].items():
        for note in names:
            rows.append(base | {
                "kind": "note",
                "feature": note,
                "layer": layer,
                "strength": "",
            })
    return rows


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    links_file = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_LINKS_FILE
    out_csv = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUTPUT_CSV

    links = read_links(links_file)
    cookie, ua = prompt_credentials()
    scraper = make_scraper()

    print(f"\nScraping {len(links)} perfume(s)...\n", file=sys.stderr)
    rows = []
    ok_count = 0
    for i, url in enumerate(links, 1):
        print(f"[{i}/{len(links)}] {url}", file=sys.stderr)
        html = fetch_html(scraper, url, cookie, ua)
        if html is None:
            rows.extend(to_rows(url, None, "BLOCKED"))
        else:
            data = parse(html)
            ok = bool(data["brand"] or data["notes"] or data["main_accords"])
            ok_count += ok
            rows.extend(to_rows(url, data, "OK" if ok else "NO_DATA"))
            tag = data["brand"] or "?"
            print(f"      -> {tag} {data['name']}  "
                  f"({len(data['main_accords'])} accords)", file=sys.stderr)
        if i < len(links):
            time.sleep(DELAY_BETWEEN_REQUESTS)

    # Group rows reasonably: by brand, then name, then accords before notes.
    kind_order = {"accord": 0, "note": 1, "": 2}
    rows.sort(key=lambda r: (r["brand"].lower(), r["name"].lower(),
                             kind_order.get(r["kind"], 3)))

    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, restval="")
        writer.writeheader()
        writer.writerows(rows)

    n_perfumes = len({r["url"] for r in rows})
    ok = ok_count
    print(f"\nDone. {ok}/{n_perfumes} succeeded. Wrote {out_csv}", file=sys.stderr)
    if ok < len(rows):
        print("Blocked/empty rows usually mean an expired cf_clearance cookie — "
              "re-copy it and re-run.", file=sys.stderr)


if __name__ == "__main__":
    main()
