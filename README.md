# Fragrantica Perfume Scraper

A small Python scraper that, for each Fragrantica perfume URL you give it, extracts:

- **Brand** and **perfume name**
- **Fragrance notes** grouped into the top / middle / base pyramid
- **Main accords** with their percentage strength (e.g. `Fresh Spicy=84.2%`)

It writes one row per perfume to a CSV.

> **Note on the percentages:** individual notes (Bergamot, Pepper, …) carry no percentage on Fragrantica — they're only grouped into top/middle/base. Only the *main accords* have a strength, taken from the width of each colored bar on the page. That's what the `accords_with_percent` column captures.

## Requirements

- Python 3.10+ (the code uses `str | None` type hints)
- A few minutes to grab a Cloudflare cookie from your browser (see below)

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install cloudscraper beautifulsoup4
```

## Get past Cloudflare (required)

Fragrantica serves Cloudflare's interactive "Just a moment…" JS challenge, which the scraper can't solve on its own. The workaround is to reuse a `cf_clearance` cookie from a real browser session:

1. Open any `fragrantica.com` perfume page in Chrome or Safari and let it fully load.
2. Open DevTools (`Cmd+Opt+I`) → **Application** → **Cookies** → `https://www.fragrantica.com` → copy the value of **`cf_clearance`**.
3. In the DevTools **Console**, type `navigator.userAgent` and copy that string.
4. Run the scraper — it will prompt you to paste both.

> The cookie and User-Agent must come from the **same** browser session, and the cookie expires after ~30 minutes. If rows come back `BLOCKED`, re-copy the cookie and run again.

## Configure the links

Put one perfume URL per line in `links.txt`. Blank lines and lines starting with `#` are ignored.

```text
https://www.fragrantica.com/perfume/Dior/Sauvage-31861.html
https://www.fragrantica.com/perfume/Chanel/Bleu-de-Chanel-9099.html
```

## Run

```bash
python scraper.py                      # reads links.txt, writes perfumes.csv
python scraper.py my_links.txt out.csv # custom input/output paths
```

You'll be prompted for the `cf_clearance` cookie and User-Agent. To skip the prompts (e.g. in scripts), set them as environment variables instead:

```bash
export CF_CLEARANCE="paste-cookie-value"
export USER_AGENT="paste-navigator.userAgent"
python scraper.py
```

The scraper waits 2 seconds between requests to be polite to the server.

## Output

A **long / tidy** CSV (default `perfumes.csv`): one row per `(perfume, feature)`, where a feature is either an accord or a note. The header is **fixed** — adding more perfumes (or hitting new accords/notes) just adds rows, never columns — so it scales to any number of perfumes:

| Column | Description |
| --- | --- |
| `brand` | Perfume brand |
| `name` | Perfume name |
| `url` | Source URL |
| `status` | `OK`, `NO_DATA`, or `BLOCKED` |
| `kind` | `accord` or `note` |
| `feature` | The accord or note name |
| `layer` | `top` / `middle` / `base` for notes; empty for accords |
| `strength` | Accord strength on a **0–100 scale** (the `%` dropped); empty for notes |

So one perfume spans several rows — e.g. `accord, fresh spicy, , 100.0` then `note, Bergamot, top,`. Blocked/empty perfumes still get a single placeholder row so they're not silently dropped.

The accord `strength` is the width of each colored bar on the page, where the strongest accord is 100 — so the values describe each perfume's accord *profile*, comparable across perfumes.

Rows are grouped by brand, then name (accords before notes). A summary (`N/total succeeded`) prints to stderr when done.

### Comparing perfumes

Long format is the storage shape; **pivot to a wide matrix on demand** for comparison. In pandas:

```python
import pandas as pd
df = pd.read_csv("perfumes.csv")

# --- compare by accord strength ---
accords = (df[df.kind == "accord"]
           .pivot_table(index="name", columns="feature", values="strength",
                        fill_value=0))
from sklearn.metrics.pairwise import cosine_similarity
acc_sim = pd.DataFrame(cosine_similarity(accords),
                       index=accords.index, columns=accords.index)

# --- compare by shared notes (presence/absence one-hot) ---
notes = (df[df.kind == "note"]
         .assign(present=1)
         .pivot_table(index="name", columns="feature", values="present",
                      fill_value=0))
note_sim = pd.DataFrame(cosine_similarity(notes),
                        index=notes.index, columns=notes.index)
```

You get the wide feature matrix only in memory, when you need it — the file on disk stays compact and append-friendly.
