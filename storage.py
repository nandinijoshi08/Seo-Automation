from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint, create_engine, event, select)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

DEFAULT_DB = "data/seo.db"
REVIEW_STATUSES = ("pending", "approved", "rejected")
URL_LEN = 2048


class Base(DeclarativeBase):
    pass


class Run(Base):
    """One audit of one site at one point in time."""
    __tablename__ = "runs"
    __table_args__ = (Index("idx_runs_url", "start_url", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    start_url: Mapped[str] = mapped_column(String(URL_LEN))
    page_count: Mapped[int] = mapped_column(Integer)
    avg_score: Mapped[float] = mapped_column(Float)
    issue_count: Mapped[int] = mapped_column(Integer)
    critical_count: Mapped[int] = mapped_column(Integer)

    # passive_deletes: the database's ON DELETE CASCADE removes children, so deleting a run
    # does not first load thousands of child rows into memory.
    pages: Mapped[list["PageRecord"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True)
    issues: Mapped[list["IssueRecord"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True)
    suggestions: Mapped[list["SuggestionRecord"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True)


class PageRecord(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("run_id", "url"), Index("idx_pages_run", "run_id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(URL_LEN))
    status_code: Mapped[int] = mapped_column(Integer)
    score: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(Text)
    meta_description: Mapped[str | None] = mapped_column(Text)
    h1_count: Mapped[int | None] = mapped_column(Integer)
    word_count: Mapped[int | None] = mapped_column(Integer)
    response_time: Mapped[float | None] = mapped_column(Float)

    run: Mapped[Run] = relationship(back_populates="pages")


class IssueRecord(Base):
    __tablename__ = "issues"
    __table_args__ = (Index("idx_issues_run", "run_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(URL_LEN))
    code: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)

    run: Mapped[Run] = relationship(back_populates="issues")


class SuggestionRecord(Base):
    __tablename__ = "suggestions"
    __table_args__ = (
        CheckConstraint("review_status IN ('pending', 'approved', 'rejected')",
                        name="ck_suggestion_review_status"),
        Index("idx_sugg_run", "run_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(URL_LEN))
    current_title: Mapped[str | None] = mapped_column(Text)
    suggested_title: Mapped[str | None] = mapped_column(Text)
    current_meta: Mapped[str | None] = mapped_column(Text)
    suggested_meta: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(16))
    within_limits: Mapped[bool | None] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")

    run: Mapped[Run] = relationship(back_populates="suggestions")


# ---- engine and session handling ------------------------------------------------
_ENGINES: dict[str, Engine] = {}
_INITIALISED: set[str] = set()


def _to_url(db: str) -> str:
    return db if "://" in db else f"sqlite:///{db}"


def get_engine(db_path: str = DEFAULT_DB) -> Engine:
    """One cached engine per database. SQLite gets foreign-key enforcement switched on."""
    url = _to_url(db_path)
    if url not in _ENGINES:
        if url.startswith("sqlite:///") and ":memory:" not in url:
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url)
        if engine.dialect.name == "sqlite":
            @event.listens_for(engine, "connect")
            def _enable_foreign_keys(dbapi_conn, _record):  # SQLite ignores FKs unless asked
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys = ON")
                cur.close()
        _ENGINES[url] = engine
    return _ENGINES[url]


def init_db(db_path: str = DEFAULT_DB) -> None:
    """Create tables if they do not exist (safe to call repeatedly)."""
    engine = get_engine(db_path)
    key = str(engine.url)
    if key not in _INITIALISED:
        Base.metadata.create_all(engine)
        _INITIALISED.add(key)


@contextmanager
def session_scope(db_path: str = DEFAULT_DB) -> Iterator[Session]:
    """Commit on success, roll back on any error, always close."""
    init_db(db_path)
    with Session(get_engine(db_path), expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def _to_dict(obj) -> dict:
    """ORM row -> plain dict. Datetimes become ISO strings (UTC) for easy printing and JSON."""
    out = {}
    for col in obj.__table__.columns:
        value = getattr(obj, col.name)
        out[col.name] = value.isoformat(timespec="seconds") if isinstance(value, datetime) else value
    return out


# ---- writing ---------------------------------------------------------------
def save_run(pages, start_url: str, suggestions=None, db_path: str = DEFAULT_DB) -> int:
    """Store one audit (pages, issues, suggestions) in a single transaction. Returns run id."""
    suggestions = suggestions or []
    pages = list({p.url: p for p in pages}.values())  # one row per URL (last wins)
    all_issues = [(p.url, i) for p in pages for i in p.issues]
    avg = sum(p.score for p in pages) / len(pages) if pages else 0.0

    with session_scope(db_path) as s:
        run = Run(
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),  # Store UTC as a naive datetime because the column uses DateTime without timezone.
            start_url=start_url,
            page_count=len(pages),
            avg_score=round(avg, 2),
            issue_count=len(all_issues),
            critical_count=sum(1 for _, i in all_issues if i.severity == "critical"),
        )
        run.pages = [PageRecord(url=p.url, status_code=p.status_code, score=p.score, title=p.title,
                                meta_description=p.meta_description, h1_count=p.h1_count,
                                word_count=p.word_count, response_time=p.response_time)
                     for p in pages]
        run.issues = [IssueRecord(url=url, code=i.code, severity=i.severity, message=i.message)
                      for url, i in all_issues]
        run.suggestions = [SuggestionRecord(url=x.url, current_title=x.current_title,
                                            suggested_title=x.suggested_title,
                                            current_meta=x.current_meta, suggested_meta=x.suggested_meta,
                                            source=x.source, within_limits=bool(x.within_limits),
                                            error=x.error)
                           for x in suggestions]
        s.add(run)
        s.flush()  # assigns run.id; the commit happens when the with-block exits
        run_id = run.id
    return run_id


def set_suggestion_status(suggestion_id: int, status: str, db_path: str = DEFAULT_DB) -> bool:
    """Record a human review decision. Returns False if the suggestion id does not exist."""
    if status not in REVIEW_STATUSES:
        raise ValueError(f"status must be one of {REVIEW_STATUSES}")
    with session_scope(db_path) as s:
        row = s.get(SuggestionRecord, suggestion_id)
        if row is None:
            return False
        row.review_status = status
        return True


def delete_run(run_id: int, db_path: str = DEFAULT_DB) -> bool:
    """Delete a run and (via cascade) its pages, issues and suggestions."""
    with session_scope(db_path) as s:
        run = s.get(Run, run_id)
        if run is None:
            return False
        s.delete(run)
        return True


# ---- reading ---------------------------------------------------------------
def list_runs(start_url: str | None = None, limit: int = 50, db_path: str = DEFAULT_DB) -> list[dict]:
    """Newest first. Optionally filter to one site."""
    stmt = select(Run).order_by(Run.id.desc()).limit(limit)
    if start_url:
        stmt = stmt.where(Run.start_url == start_url)
    with session_scope(db_path) as s:
        return [_to_dict(r) for r in s.scalars(stmt)]


def get_run(run_id: int, db_path: str = DEFAULT_DB) -> dict | None:
    with session_scope(db_path) as s:
        run = s.get(Run, run_id)
        return _to_dict(run) if run else None


def get_latest_run(start_url: str, db_path: str = DEFAULT_DB) -> dict | None:
    runs = list_runs(start_url, limit=1, db_path=db_path)
    return runs[0] if runs else None


def get_run_pages(run_id: int, db_path: str = DEFAULT_DB) -> list[dict]:
    stmt = select(PageRecord).where(PageRecord.run_id == run_id).order_by(PageRecord.score, PageRecord.url)
    with session_scope(db_path) as s:
        return [_to_dict(r) for r in s.scalars(stmt)]


def get_run_issues(run_id: int, db_path: str = DEFAULT_DB) -> list[dict]:
    stmt = select(IssueRecord).where(IssueRecord.run_id == run_id).order_by(IssueRecord.url, IssueRecord.severity)
    with session_scope(db_path) as s:
        return [_to_dict(r) for r in s.scalars(stmt)]


def get_suggestions(run_id: int, db_path: str = DEFAULT_DB) -> list[dict]:
    stmt = select(SuggestionRecord).where(SuggestionRecord.run_id == run_id).order_by(SuggestionRecord.id)
    with session_scope(db_path) as s:
        return [_to_dict(r) for r in s.scalars(stmt)]


def score_history(start_url: str, db_path: str = DEFAULT_DB) -> list[dict]:
    """Oldest first, ready for a line chart: run id, time, average score, issue counts."""
    keep = ("id", "started_at", "avg_score", "issue_count", "critical_count")
    stmt = select(Run).where(Run.start_url == start_url).order_by(Run.id)
    with session_scope(db_path) as s:
        return [{k: _to_dict(r)[k] for k in keep} for r in s.scalars(stmt)]


# ---- comparison ------------------------------------------------------------
def compare_runs(old_run_id: int, new_run_id: int, db_path: str = DEFAULT_DB) -> dict:
    """Diff two runs. An issue is identified by (url, code), so a changed message is not 'new'."""
    old_run, new_run = get_run(old_run_id, db_path), get_run(new_run_id, db_path)
    if old_run is None or new_run is None:
        raise ValueError("Both run ids must exist")

    old_issues = {(r["url"], r["code"]): r for r in get_run_issues(old_run_id, db_path)}
    new_issues = {(r["url"], r["code"]): r for r in get_run_issues(new_run_id, db_path)}
    old_urls = {p["url"] for p in get_run_pages(old_run_id, db_path)}
    new_urls = {p["url"] for p in get_run_pages(new_run_id, db_path)}

    return {
        "old_run": old_run_id,
        "new_run": new_run_id,
        "score_delta": round(new_run["avg_score"] - old_run["avg_score"], 2),
        "new_issues": [new_issues[k] for k in sorted(new_issues.keys() - old_issues.keys())],
        "resolved_issues": [old_issues[k] for k in sorted(old_issues.keys() - new_issues.keys())],
        "new_pages": sorted(new_urls - old_urls),
        "removed_pages": sorted(old_urls - new_urls),
    }