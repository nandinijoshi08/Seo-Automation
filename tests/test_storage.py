import sys, pathlib
import pytest
from sqlalchemy.exc import IntegrityError
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import storage
from analyzer import analyze_page, analyze_site
from suggestions import SuggestionEngine

SITE = "https://x.com"
BAD = "<html><head><title>Hi</title></head><body><h1>Wallets</h1><p>" + "leather " * 50 + "</p></body></html>"
GOOD = ("<html><head><title>A well sized page title for SEO testing</title>"
        "<meta name='description' content='" + "d" * 100 + "'><link rel='canonical' href='/a'></head>"
        "<body><h1>Hello</h1>" + "word " * 400 + "</body></html>")

@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "t.db")

def crawl(html):  # a fake 'crawl' of two pages
    return analyze_site([analyze_page(f"{SITE}/a", html, 200), analyze_page(f"{SITE}/b", GOOD.replace("testing", "other"), 200)])

def test_save_and_read_back(db):
    pages = crawl(BAD)
    sugg = SuggestionEngine(mock=True).suggest_all(pages)
    run_id = storage.save_run(pages, SITE, sugg, db_path=db)
    run = storage.list_runs(SITE, db_path=db)[0]
    assert run["id"] == run_id and run["page_count"] == 2
    assert len(storage.get_run_pages(run_id, db)) == 2
    assert {i["code"] for i in storage.get_run_issues(run_id, db)} >= {"title_short", "meta_missing"}
    assert len(storage.get_suggestions(run_id, db)) == 1

def test_compare_runs_detects_fixed_and_new(db):
    r1 = storage.save_run(crawl(BAD), SITE, db_path=db)
    r2 = storage.save_run(crawl(GOOD), SITE, db_path=db)
    diff = storage.compare_runs(r1, r2, db_path=db)
    assert diff["score_delta"] > 0
    assert any(i["code"] == "meta_missing" for i in diff["resolved_issues"])
    assert diff["new_issues"] == [] or all(i["url"] for i in diff["new_issues"])

def test_history_and_latest(db):
    storage.save_run(crawl(BAD), SITE, db_path=db)
    r2 = storage.save_run(crawl(GOOD), SITE, db_path=db)
    assert storage.get_latest_run(SITE, db)["id"] == r2
    assert [h["id"] for h in storage.score_history(SITE, db)] == [1, 2]
    assert storage.get_latest_run("https://other.com", db) is None

def test_review_status_validation(db):
    pages = crawl(BAD)
    run_id = storage.save_run(pages, SITE, SuggestionEngine(mock=True).suggest_all(pages), db_path=db)
    sid = storage.get_suggestions(run_id, db)[0]["id"]
    storage.set_suggestion_status(sid, "approved", db)
    assert storage.get_suggestions(run_id, db)[0]["review_status"] == "approved"
    with pytest.raises(ValueError):
        storage.set_suggestion_status(sid, "maybe", db)

def test_failed_save_rolls_back(db):
    storage.init_db(db)
    class Boom:  # object that breaks halfway through saving
        url, status_code, score = "u", 200, 1
        title = meta_description = ""
        h1_count = word_count = 0
        response_time = 0.0
        @property
        def issues(self): return []
    bad_sugg = [object()]  # missing attributes -> AttributeError inside the transaction
    with pytest.raises(AttributeError):
        storage.save_run([Boom()], SITE, bad_sugg, db_path=db)
    assert storage.list_runs(db_path=db) == []  # run row was rolled back

def test_foreign_keys_enforced(db):
    with pytest.raises(IntegrityError):
        with storage.session_scope(db) as s:
            s.add(storage.PageRecord(run_id=999, url="u", status_code=200, score=1))

def test_delete_run_cascades(db):
    pages = crawl(BAD)
    run_id = storage.save_run(pages, SITE, SuggestionEngine(mock=True).suggest_all(pages), db_path=db)
    assert storage.delete_run(run_id, db) is True
    assert storage.get_run_pages(run_id, db) == []
    assert storage.get_run_issues(run_id, db) == []
    assert storage.get_suggestions(run_id, db) == []
    assert storage.delete_run(run_id, db) is False

def test_compare_unknown_run_raises(db):
    r1 = storage.save_run(crawl(BAD), SITE, db_path=db)
    with pytest.raises(ValueError):
        storage.compare_runs(r1, 999, db_path=db)

def test_sqlalchemy_url_accepted(tmp_path):
    url = f"sqlite:///{tmp_path / 'u.db'}"
    run_id = storage.save_run(crawl(GOOD), SITE, db_path=url)
    assert storage.get_run(run_id, url)["page_count"] == 2