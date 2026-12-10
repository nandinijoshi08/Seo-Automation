from __future__ import annotations

import logging 
import time
import xml.etree.ElementTree as ET
from collections import deque
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from analyzer import PageResult, analyze_page, analyze_site

log = logging.getLogger("seo.crawler")

SKIP_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".css", ".js",
                   ".zip", ".mp4", ".mp3", ".ico", ".xml", ".json")

class Crawler:
    @staticmethod
    def normalize_start_url(url: str) -> str:
        if "://" not in url:  # note: urlparse('host:8080').scheme is 'host', so test for '://'
            url = "https://" + url
        return urldefrag(url)[0]

    def __init__(self, start_url: str, max_pages: int = 50, delay: float = 1.0,
                 timeout: int = 10, respect_robots: bool = True,
                 user_agent: str = "SEOAuditBot/1.0 (+seo-automation)"):
        self.start_url = self.normalize_start_url(start_url)
        self.host = urlparse(self.start_url).netloc
        self.max_pages = max_pages
        self.delay = delay
        self.timeout = timeout
        self.respect_robots = respect_robots
        self.session = requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self.user_agent = user_agent
        self.robots = self._load_robots() if respect_robots else None


    # ---- setup helpers -------------------------------------------------
    def _origin(self) -> str:
        p = urlparse(self.start_url)
        return f"{p.scheme}://{p.netloc}"

    def _load_robots(self) -> RobotFileParser | None:
        rp = RobotFileParser()
        try:
            r = self.session.get(self._origin() + "/robots.txt", timeout=self.timeout)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
                return rp
        except requests.RequestException as e:
            log.warning("Could not read robots.txt: %s", e)
        return None  # missing or unreachable -> allow all

    def _allowed(self, url: str) -> bool:
        return self.robots is None or self.robots.can_fetch(self.user_agent, url)

    def _sitemap_urls(self, url: str | None = None, depth: int = 0) -> list[str]:
        """Read /sitemap.xml (follows one level of sitemap index)."""
        url = url or self._origin() + "/sitemap.xml"
        try:
            r = self.session.get(url, timeout=self.timeout)
            if r.status_code != 200:
                return []
            root = ET.fromstring(r.content)
        except (requests.RequestException, ET.ParseError):
            return []
        locs = [el.text.strip() for el in root.iter() if el.tag.endswith("loc") and el.text]
        if root.tag.endswith("sitemapindex") and depth < 1:
            return [u for sm in locs for u in self._sitemap_urls(sm, depth + 1)]
        return locs

    def _crawlable(self, url: str) -> bool:
        parsed = urlparse(url)
        return (parsed.scheme in ("http", "https") and parsed.netloc == self.host
                and not parsed.path.lower().endswith(SKIP_EXTENSIONS))


    # ---- main loop -----------------------------------------------------
    def crawl(self) -> list[PageResult]:
        queue = deque([self.start_url])
        queue.extend(u for u in self._sitemap_urls() if self._crawlable(u))
        seen: set[str] = set()
        results: list[PageResult] = []

        while queue and len(results) < self.max_pages:
            url = urldefrag(queue.popleft())[0]
            if url in seen or not self._crawlable(url):
                continue
            seen.add(url)
            if not self._allowed(url):
                log.info("Blocked by robots.txt: %s", url)
                continue

            page = self._fetch(url)
            if page is None:
                continue
            results.append(page)
            log.info("[%d/%d] %s -> %s", len(results), self.max_pages, url, page.status_code)
            queue.extend(l for l in page.internal_links if l not in seen)
            time.sleep(self.delay)

        return analyze_site(results)

    def _fetch(self, url: str) -> PageResult | None:
        try:
            resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
        except requests.RequestException as e:
            log.warning("Request failed for %s: %s", url, e)
            page = PageResult(url=url, status_code=599)
            page.add("fetch_failed", "critical", f"Request failed: {type(e).__name__}")
            return page

        if "html" not in resp.headers.get("Content-Type", "").lower() and resp.status_code < 400:
            return None  # skip non-HTML (images, PDFs served without extension, etc.)

        return analyze_page(url=url, html=resp.text, status_code=resp.status_code,
                            response_time=resp.elapsed.total_seconds(),
                            redirect_hops=len(resp.history))