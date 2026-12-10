from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup

# Points deducted from a perfect 100 per issue.
PENALTY = {"critical": 15, "warning": 7, "info": 3}

TITLE_RANGE = (30, 60)
META_RANGE = (70, 160)
MIN_WORDS = 300
SLOW_RESPONSE_SECONDS = 2.0

@dataclass
class Issue:
    code: str
    severity: str  # critical | warning | info
    message: str

@dataclass
class PageResult:
    url: str
    status_code: int
    response_time: float = 0.0
    redirect_hops: int = 0
    title: str = ""
    meta_description: str = ""
    h1_count: int = 0
    h1_text: str = ""
    content_excerpt: str = ""
    word_count: int = 0
    images_total: int = 0
    images_missing_alt: int = 0
    canonical: str = ""
    noindex: bool = False
    internal_links: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def score(self) -> int:
        if self.status_code >= 400:
            return 0
        return max(0, 100 - sum(PENALTY[i.severity] for i in self.issues))

    def add(self, code: str, severity: str, message: str) -> None:
        self.issues.append(Issue(code, severity, message))


def _normalize(url: str) -> str:
    return urldefrag(url)[0]


def analyze_page(url: str, html: str, status_code: int,
                 response_time: float = 0.0, redirect_hops: int = 0) -> PageResult:
    """Run all single-page checks."""
    page = PageResult(url=url, status_code=status_code,
                      response_time=response_time, redirect_hops=redirect_hops)

    if status_code >= 400:
        page.add("http_error", "critical", f"Page returned HTTP {status_code}")
        return page

    soup = BeautifulSoup(html, "lxml")

    # Title
    title_tag = soup.find("title")
    page.title = title_tag.get_text(strip=True) if title_tag else ""
    if not page.title:
        page.add("title_missing", "critical", "Missing <title> tag")
    elif len(page.title) < TITLE_RANGE[0]:
        page.add("title_short", "warning", f"Title too short ({len(page.title)} chars, aim {TITLE_RANGE[0]}-{TITLE_RANGE[1]})")
    elif len(page.title) > TITLE_RANGE[1]:
        page.add("title_long", "warning", f"Title too long ({len(page.title)} chars, aim {TITLE_RANGE[0]}-{TITLE_RANGE[1]})")

    # Meta description
    meta = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "description"})
    page.meta_description = (meta.get("content") or "").strip() if meta else ""
    if not page.meta_description:
        page.add("meta_missing", "critical", "Missing meta description")
    elif len(page.meta_description) < META_RANGE[0]:
        page.add("meta_short", "warning", f"Meta description too short ({len(page.meta_description)} chars)")
    elif len(page.meta_description) > META_RANGE[1]:
        page.add("meta_long", "warning", f"Meta description too long ({len(page.meta_description)} chars)")

    # Headings
    h1_tags = soup.find_all("h1")
    page.h1_count = len(h1_tags)
    page.h1_text = h1_tags[0].get_text(strip=True) if h1_tags else ""
    if page.h1_count == 0:
        page.add("h1_missing", "critical", "Missing <h1>")
    elif page.h1_count > 1:
        page.add("h1_multiple", "warning", f"Multiple <h1> tags ({page.h1_count})")

    # Images
    images = soup.find_all("img")
    page.images_total = len(images)
    page.images_missing_alt = sum(1 for img in images if not (img.get("alt") or "").strip())
    if page.images_missing_alt:
        page.add("img_alt_missing", "warning",
                 f"{page.images_missing_alt}/{page.images_total} images missing alt text")

    # Canonical and robots meta
    canon = soup.find("link", rel="canonical")
    page.canonical = (canon.get("href") or "").strip() if canon else ""
    if not page.canonical:
        page.add("canonical_missing", "info", "No canonical tag")

    robots = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "robots"})
    if robots and "noindex" in (robots.get("content") or "").lower():
        page.noindex = True
        page.add("noindex", "warning", "Page is set to noindex")

    # Content length (strip scripts/styles first)
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    words = soup.get_text(separator=" ").split()
    page.word_count = len(words)
    page.content_excerpt = " ".join(words[:250])
    if page.word_count < MIN_WORDS:
        page.add("thin_content", "info", f"Thin content ({page.word_count} words, aim {MIN_WORDS}+)")

    # Performance and redirects
    if response_time > SLOW_RESPONSE_SECONDS:
        page.add("slow_response", "warning", f"Slow response ({response_time:.2f}s)")
    if redirect_hops > 1:
        page.add("redirect_chain", "warning", f"Redirect chain with {redirect_hops} hops")

    # Collect internal links for the site-level broken-link check
    host = urlparse(url).netloc
    seen = set()
    for a in BeautifulSoup(html, "lxml").find_all("a", href=True):
        link = _normalize(urljoin(url, a["href"]))
        if urlparse(link).scheme in ("http", "https") and urlparse(link).netloc == host:
            seen.add(link)
    page.internal_links = sorted(seen)
    return page


def analyze_site(pages: list[PageResult]) -> list[PageResult]:
    ok_pages = [p for p in pages if p.status_code < 400]

    for attr, code, label in (("title", "title_duplicate", "title"),
                              ("meta_description", "meta_duplicate", "meta description")):
        groups = defaultdict(list)
        for p in ok_pages:
            value = getattr(p, attr)
            if value:
                groups[value.lower()].append(p)
        for group in groups.values():
            if len(group) > 1:
                for p in group:
                    p.add(code, "warning", f"Duplicate {label} shared with {len(group) - 1} other page(s)")

    status = {p.url: p.status_code for p in pages}
    for p in ok_pages:
        broken = [l for l in p.internal_links if status.get(l, 200) >= 400]
        if broken:
            p.add("broken_links", "critical", f"{len(broken)} broken internal link(s): {', '.join(broken[:3])}")
    return pages