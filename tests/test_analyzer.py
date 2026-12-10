import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from analyzer import analyze_page, analyze_site

GOOD = """<html><head><title>A well sized page title for SEO testing</title>
<meta name="description" content="{}"><link rel="canonical" href="https://x.com/a"></head>
<body><h1>Hello</h1><img src="a.png" alt="a">{}</body></html>""".format("d" * 100, "word " * 400)

def codes(p): return {i.code for i in p.issues}

def test_clean_page_scores_100():
    p = analyze_page("https://x.com/a", GOOD, 200, 0.2)
    assert p.issues == [] and p.score == 100

def test_bad_page_flags_issues():
    p = analyze_page("https://x.com/b", "<html><body><h1>a</h1><h1>b</h1><img src='x'></body></html>", 200)
    assert {"title_missing", "meta_missing", "h1_multiple", "img_alt_missing", "thin_content"} <= codes(p)
    assert p.score <= 50

def test_http_error():
    p = analyze_page("https://x.com/gone", "", 404)
    assert codes(p) == {"http_error"}

def test_duplicates_and_broken_links():
    a = analyze_page("https://x.com/a", GOOD.replace("</body>", '<a href="/gone">x</a></body>'), 200)
    b = analyze_page("https://x.com/b", GOOD, 200)
    gone = analyze_page("https://x.com/gone", "", 404)
    analyze_site([a, b, gone])
    assert "title_duplicate" in codes(a) and "title_duplicate" in codes(b)
    assert "broken_links" in codes(a)


def test_start_url_normalisation():
    from crawler import Crawler
    n = Crawler.normalize_start_url
    assert n("example.com") == "https://example.com"
    assert n("localhost:8765") == "https://localhost:8765"
    assert n("http://a.com/x#top") == "http://a.com/x"
