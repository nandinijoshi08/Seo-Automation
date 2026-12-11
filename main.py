from __future__ import annotations

import argparse
import csv
import json
import logging
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from crawler import Crawler
import storage
from suggestions import SuggestionEngine


def save_json(pages, path: Path) -> None:
    data = [{**asdict(p), "score": p.score} for p in pages]
    path.write_text(json.dumps(data, indent=2))


def save_csv(pages, path: Path) -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["url", "status", "score", "title", "title_len", "meta_len",
                    "h1_count", "words", "response_s", "issue_count", "issues"])
        for p in pages:
            w.writerow([p.url, p.status_code, p.score, p.title, len(p.title),
                        len(p.meta_description), p.h1_count, p.word_count,
                        f"{p.response_time:.2f}", len(p.issues),
                        " | ".join(f"[{i.severity}] {i.message}" for i in p.issues)])


def save_suggestions(suggestions, path: Path) -> None:
    data = [{**asdict(s), "title_len": s.title_len, "meta_len": s.meta_len} for s in suggestions]
    path.write_text(json.dumps(data, indent=2))


def print_suggestions(suggestions) -> None:
    print(f"\nAI suggestions ({len(suggestions)} pages, review before applying):")
    for s in suggestions:
        print(f"\n  {s.url}  [{s.source}]")
        if s.error:
            print(f"    ERROR: {s.error}")
            continue
        print(f"    title: {s.current_title!r}\n        -> {s.suggested_title!r} ({s.title_len} chars)")
        print(f"    meta : {s.current_meta[:60]!r}\n        -> {s.suggested_meta!r} ({s.meta_len} chars)")


def print_history(runs) -> None:
    if not runs:
        print("No saved runs yet. Use --save when auditing.")
        return
    print(f"{'run':>4}  {'when (UTC)':<20} {'pages':>5} {'avg':>6} {'issues':>6} {'crit':>5}  site")
    for r in runs:
        print(f"{r['id']:>4}  {r['started_at'][:19]:<20} {r['page_count']:>5} {r['avg_score']:>6.1f} "
              f"{r['issue_count']:>6} {r['critical_count']:>5}  {r['start_url']}")


def print_comparison(diff: dict) -> None:
    sign = "+" if diff["score_delta"] >= 0 else ""
    print(f"\nChanges since run #{diff['old_run']}: average score {sign}{diff['score_delta']}")
    print(f"  New issues: {len(diff['new_issues'])} | Resolved: {len(diff['resolved_issues'])} | "
          f"New pages: {len(diff['new_pages'])} | Removed pages: {len(diff['removed_pages'])}")
    for i in diff["new_issues"][:5]:
        print(f"    + [{i['severity']}] {i['url']}: {i['message']}")
    for i in diff["resolved_issues"][:5]:
        print(f"    - fixed {i['code']} on {i['url']}")


def print_summary(pages) -> None:
    if not pages:
        print("No pages crawled.")
        return
    avg = sum(p.score for p in pages) / len(pages)
    counts = Counter(i.code for p in pages for i in p.issues)
    print(f"\nPages crawled: {len(pages)} | Average score: {avg:.1f}/100")
    print("\nTop issues:")
    for code, n in counts.most_common(8):
        print(f"  {n:>4}  {code}")
    print("\nLowest scoring pages:")
    for p in sorted(pages, key=lambda x: x.score)[:5]:
        print(f"  {p.score:>3}  {p.url}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Simple SEO audit crawler")
    ap.add_argument("url", nargs="?", help="site to audit (optional with --history)")
    ap.add_argument("--max-pages", type=int, default=25)
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    ap.add_argument("--ignore-robots", action="store_true")
    ap.add_argument("--suggest", action="store_true", help="generate AI title/meta suggestions")
    ap.add_argument("--mock", action="store_true", help="force mock suggestions (no API call)")
    ap.add_argument("--max-suggestions", type=int, default=10, help="cap on LLM calls")
    ap.add_argument("--out", default="reports", help="output directory")
    ap.add_argument("--save", action="store_true", help="store this run in SQLite and compare with the last one")
    ap.add_argument("--db", default=storage.DEFAULT_DB, help="SQLite file path, or any SQLAlchemy URL (default: data/seo.db)")
    ap.add_argument("--history", action="store_true", help="list saved runs and exit (no crawl)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.history:
        site = Crawler.normalize_start_url(args.url) if args.url else None
        print_history(storage.list_runs(site, db_path=args.db))
        return
    if not args.url:
        ap.error("url is required unless --history is used")

    crawler = Crawler(args.url, max_pages=args.max_pages, delay=args.delay,
                      respect_robots=not args.ignore_robots)
    pages = crawler.crawl()

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    save_json(pages, out / "report.json")
    save_csv(pages, out / "report.csv")
    print_summary(pages)
    suggestions = []
    if args.suggest:
        engine = SuggestionEngine(mock=True if args.mock else None)
        suggestions = engine.suggest_all(pages, limit=args.max_suggestions)
        save_suggestions(suggestions, out / "suggestions.json")
        print_suggestions(suggestions)

    if args.save:
        previous = storage.get_latest_run(crawler.start_url, db_path=args.db)
        run_id = storage.save_run(pages, crawler.start_url, suggestions, db_path=args.db)
        print(f"\nSaved as run #{run_id} in {args.db}")
        if previous:
            print_comparison(storage.compare_runs(previous["id"], run_id, db_path=args.db))
        else:
            print("First saved run for this site; nothing to compare yet.")

    print(f"\nReports saved to {out}/report.json and {out}/report.csv")


if __name__ == "__main__":
    main()