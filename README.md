# SEO Automation Tool

A Python command-line tool that audits a website for on-page SEO problems, scores every page out of 100, and uses Google Gemini to suggest better titles and meta descriptions for pages that fail. Every run can be saved to a database, so you can see what was fixed and what broke between audits.

The tool only **reports and suggests**. It never edits a website. AI suggestions are meant for human review.

## Features

- **Polite crawler**: stays on one domain, respects `robots.txt`, waits between requests, sends a custom User-Agent, and discovers pages through `sitemap.xml`.
- **On-page checks**: title, meta description, H1, image alt text, canonical tag, noindex, thin content, slow responses and redirect chains.
- **Site-wide checks**: duplicate titles, duplicate meta descriptions and broken internal links.
- **Scoring**: each page starts at 100 and loses 15 points per critical issue, 7 per warning and 3 per info issue. Pages that return an HTTP error score 0.
- **AI suggestions (Gemini)**: rewrites titles (30 to 60 characters) and meta descriptions (70 to 160 characters) for failing pages. Output is validated and retried once if the lengths are wrong. Only the fields that failed are changed.
- **Mock mode**: with no API key the tool still produces plausible suggestions offline, so it runs without credentials.
- **Run history**: results are stored with SQLAlchemy (SQLite by default). Each new run is compared with the previous one, showing the score change, new issues, resolved issues, and added or removed pages.
- **Reports**: JSON and CSV output, plus a console summary.
- **Tests**: unit tests cover the analyzer, the suggestion engine (with a fake Gemini client) and storage.

## Tech stack

| Purpose | Library |
|---|---|
| HTTP | `requests` |
| HTML parsing | `beautifulsoup4`, `lxml` |
| LLM | `google-genai` (Gemini) |
| Database | `SQLAlchemy` 2.0, SQLite |
| Config | `python-dotenv` |
| Tests | `pytest` |

## How it works

```
URL -> Crawler -> analyze_page (per page) -> analyze_site (cross-page)
    -> scored results -> SuggestionEngine (Gemini or mock)
    -> reports (JSON, CSV) and database (history, comparison)
```

## Project structure

```
seo-automation/
├── main.py              CLI entry point, report writers, run comparison output
├── crawler.py           fetching, robots.txt, sitemap, crawl loop
├── analyzer.py          SEO rules, scoring, data models
├── suggestions.py       Gemini suggestions with retry and mock mode
├── storage.py           SQLAlchemy models and history/comparison queries
├── requirements.txt
├── .env.example         template for the API key
└── tests/
    ├── test_analyzer.py
    ├── test_suggestions.py
    └── test_storage.py
```

## Setup

Requires Python 3.11 or newer.

```bash
cd seo-automation
python3 -m venv venv
venv\Scripts\activate          # Windows
pip install -r requirements.txt
copy .env.example .env              # Windows
```

To use real Gemini suggestions, open `.env` and set your key from Google AI Studio:

```
GEMINI_API_KEY=your-key-here
```

If the key is empty or missing, suggestions run in mock mode. Never commit `.env`; it is already in `.gitignore`.

`GEMINI_MODEL` is optional (default `gemini-3.5-flash-lite`). Check Google's documentation for the currently recommended model.

## Usage

Always include `http://` or `https://` in the URL.

```bash
# Basic audit
python main.py https://example.com --max-pages 20 --delay 1

# Audit with AI suggestions (Gemini if a key is set, otherwise mock)
python main.py https://example.com --max-pages 20 --suggest

# Force mock suggestions (no API call)
python main.py https://example.com --suggest --mock

# Limit Gemini calls to the 5 worst pages
python main.py https://example.com --suggest --max-suggestions 5

# Audit, save to the database, and compare with the previous run
python main.py https://example.com --max-pages 20 --suggest --save

# List saved runs for one site (no crawl)
python main.py https://example.com --history

# List all saved runs
python main.py --history

# Use a different database file or a SQLAlchemy URL
python main.py https://example.com --save --db data/other.db
```

### Options

| Flag | Default | Meaning |
|---|---|---|
| `url` | none | site to audit (optional with `--history`) |
| `--max-pages` | 25 | maximum pages to crawl |
| `--delay` | 1.0 | seconds between requests |
| `--ignore-robots` | off | skip `robots.txt` (only for sites you own) |
| `--suggest` | off | generate title and meta suggestions |
| `--mock` | off | force mock suggestions |
| `--max-suggestions` | 10 | cap on Gemini calls |
| `--save` | off | store the run and compare with the last one |
| `--db` | `data/seo.db` | database file path or SQLAlchemy URL |
| `--history` | off | list saved runs and exit |
| `--out` | `reports` | output folder |

### Output files

| File | Contents |
|---|---|
| `reports/report.json` | full detail for every page |
| `reports/report.csv` | one row per page, opens in Excel |
| `reports/suggestions.json` | AI suggestions (only with `--suggest`) |
| `data/seo.db` | run history (only with `--save`) |

## Checks and scoring

| Code | Severity | Trigger |
|---|---|---|
| `http_error` | critical | status 400 or above (page score is 0) |
| `fetch_failed` | critical | timeout or connection error |
| `title_missing` | critical | no title |
| `title_short` / `title_long` | warning | under 30 or over 60 characters |
| `title_duplicate` | warning | same title on another page |
| `meta_missing` | critical | no meta description |
| `meta_short` / `meta_long` | warning | under 70 or over 160 characters |
| `meta_duplicate` | warning | same description on another page |
| `h1_missing` | critical | no H1 |
| `h1_multiple` | warning | more than one H1 |
| `img_alt_missing` | warning | image with empty or missing alt |
| `canonical_missing` | info | no canonical link |
| `noindex` | warning | robots meta contains noindex |
| `thin_content` | info | under 300 visible words |
| `slow_response` | warning | response over 2 seconds |
| `redirect_chain` | warning | more than 1 redirect hop |
| `broken_links` | critical | internal link to a page with status 400 or above |

## Running the tests

```bash
python -m pytest -v
```

The tests need no internet connection or API key.

## Design decisions

- **Analysis is separate from fetching.** `analyzer.py` never touches the network, so it is fast to test and reusable by any future interface.
- **The score is computed, not stored.** Issues added later by site-wide checks automatically change it.
- **Broken links come from crawled data**, so no extra requests are made.
- **AI output is validated.** Lengths are checked and retried once, and API failures are recorded instead of crashing the run.
- **Page content is treated as untrusted** in the prompt to reduce prompt-injection risk.
- **Storage returns plain dictionaries**, so interfaces do not depend on SQLAlchemy sessions, and the database backend can change through a URL.

## Limitations

- No JavaScript rendering, so single-page apps may appear empty.
- Pages are crawled one at a time, which is slow but polite.
- External links are not checked.
- Title and meta limits are character-based. Search engines truncate by pixel width, so these are approximations.
- AI suggestions can be wrong and must be reviewed.
- A database created before the SQLAlchemy migration should be deleted and recreated.