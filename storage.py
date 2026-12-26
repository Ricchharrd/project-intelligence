from __future__ import annotations

from pathlib import Path
from typing import Any
import time

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from seed_data import NEWS, PROJECTS
from november_updates import ARTICLES
from december_updates import ARTICLES as DECEMBER_ARTICLES
from december_updates import (
    ARTICLES_DEC_02, ARTICLES_DEC_10, IZMIR_ARTICLE_DEC_27, PHUOC_HOA_ARTICLE_DEC_26,
    SUBIC_ARTICLE_DEC_03, SUBIC_ARTICLE_DEC_16,
)
from project_scope import migrate_moravia


def create_database(database_url: str | None) -> tuple[Engine, bool]:
    persistent = bool(database_url)
    if not database_url:
        data_dir = Path(__file__).resolve().parent / "data"
        data_dir.mkdir(exist_ok=True)
        database_url = f"sqlite:///{data_dir / 'dashboard.db'}"
    elif database_url.startswith(("postgres://", "postgresql://")):
        database_url = "postgresql+psycopg://" + database_url.split("://", 1)[1]
    engine = create_engine(database_url, pool_pre_ping=True)
    bootstrap(engine)
    migrate_moravia(engine)
    return engine, persistent


def bootstrap(engine: Engine) -> None:
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(8092701)"))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                country TEXT NOT NULL,
                aliases TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS news_items (
                id INTEGER PRIMARY KEY,
                project_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                published_at TEXT NOT NULL,
                event_date TEXT NOT NULL DEFAULT '',
                topic TEXT NOT NULL DEFAULT '사업동향',
                source_type TEXT NOT NULL,
                source_quality TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'Watch',
                context TEXT NOT NULL DEFAULT '',
                verified_at TEXT NOT NULL,
                approved INTEGER NOT NULL DEFAULT 0
            )
        """))
        count = conn.execute(text("SELECT COUNT(*) FROM projects")).scalar_one()
        conn.execute(text('''CREATE TABLE IF NOT EXISTS manual_update_gate (
            id INTEGER PRIMARY KEY, started_at DOUBLE PRECISION NOT NULL
        )'''))
        conn.execute(text('''INSERT INTO manual_update_gate (id, started_at) VALUES (1, 0)
            ON CONFLICT (id) DO NOTHING'''))
        conn.execute(text('''CREATE TABLE IF NOT EXISTS daily_runs (
            run_date TEXT NOT NULL, project_id INTEGER NOT NULL,
            status TEXT NOT NULL, finished_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (run_date, project_id)
        )'''))
        if count == 0:
            conn.execute(
                text("INSERT INTO projects (id,name,country) VALUES (:id,:name,:country)"),
                [{"id": p[0], "name": p[1], "country": p[2]} for p in PROJECTS],
            )
        count = conn.execute(text("SELECT COUNT(*) FROM news_items")).scalar_one()
        if count == 0:
            columns = ("id","project_id","title","summary","source_name","source_url","published_at","event_date","topic","source_type","source_quality","severity","context")
            rows = [dict(zip(columns, item)) | {"verified_at": "2026-09-22"} for item in NEWS]
            conn.execute(text("""
                INSERT INTO news_items
                (id,project_id,title,summary,source_name,source_url,published_at,event_date,topic,source_type,source_quality,severity,context,verified_at)
                VALUES (:id,:project_id,:title,:summary,:source_name,:source_url,:published_at,:event_date,:topic,:source_type,:source_quality,:severity,:context,:verified_at)
            """), rows)

        conn.execute(text("CREATE TABLE IF NOT EXISTS article_backfills (name TEXT PRIMARY KEY)"))
        subic_lookup = text("""
            SELECT id FROM projects WHERE country='필리핀'
              AND (LOWER(name) IN ('수빅 공항', '수빅 국제공항', '수빅 공항 PPP',
                                   'subic airport', 'subic international airport', 'subic bay international airport')
                   OR LOWER(aliases) LIKE '%subic bay international airport%')
            ORDER BY active DESC, id LIMIT 1
        """)
        portfolio_update = conn.execute(text("""
            INSERT INTO article_backfills (name) VALUES ('portfolio-subic-airport')
            ON CONFLICT (name) DO NOTHING
        """))
        if portfolio_update.rowcount:
            if engine.dialect.name == "postgresql":
                conn.execute(text("LOCK TABLE projects, news_items IN EXCLUSIVE MODE"))
            conn.execute(text("""
                UPDATE projects SET active=0
                WHERE (id=1006 AND country='페루') OR (id=1015 AND country='콜롬비아')
            """))
            subic_id = conn.execute(subic_lookup).scalar_one_or_none()
            if subic_id is None:
                subic_id = conn.execute(text("SELECT COALESCE(MAX(id), 1000)+1 FROM projects")).scalar_one()
                conn.execute(text("""
                    INSERT INTO projects (id, name, country, aliases, active)
                    VALUES (:id, '수빅 공항', '필리핀',
                            'Subic International Airport; Subic Bay International Airport; SBIA; SBMA airport PPP', 1)
                """), {"id": subic_id})
            else:
                conn.execute(text("UPDATE projects SET active=1 WHERE id=:id"), {"id": subic_id})
            conn.execute(text("""
                INSERT INTO news_items
                (id, project_id, title, summary, source_name, source_url, published_at, event_date,
                 topic, source_type, source_quality, severity, context, verified_at)
                SELECT (SELECT COALESCE(MAX(id), 2000)+1 FROM news_items),
                       :id, '수빅 국제공항 PPP 경쟁 제안서 제출 마감, 11월 26일로 변경',
                       '수빅만 개발청(SBMA)은 공항 개량·확장·운영·유지관리 PPP의 경쟁 제안서 제출 마감과 개찰을 11월 26일로 안내했다.',
                       'SBMA 입찰 공고', :url, '2026-10-27', '2026-11-26',
                       '입찰·계약', '정부·발주처 공식', 'High', 'Material',
                       '10월 27일자 입찰 공지 제9호에 따른 일정이다. 제출 현황과 낙찰 결과는 후속 공고 확인이 필요하다.',
                       '2026-11-29'
                WHERE NOT EXISTS (SELECT 1 FROM news_items WHERE project_id=:id AND source_url=:url)
            """), {"id": subic_id, "url": "https://www.mysubicbay.com.ph/bids?year=2026"})

        article_batches = [
            ("2026-11-29", ARTICLES), ("2026-12-01", DECEMBER_ARTICLES), ("2026-12-02", ARTICLES_DEC_02),
            ("2026-12-10", ARTICLES_DEC_10),
        ]
        subic_id = conn.execute(subic_lookup).scalar_one_or_none()
        if subic_id is not None:
            subic_active = conn.execute(text("SELECT active FROM projects WHERE id=:id"), {"id": subic_id}).scalar_one()
            if subic_active:
                article_batches.append(("2026-12-03", [(subic_id, *SUBIC_ARTICLE_DEC_03)]))
                article_batches.append(("2026-12-16", [(subic_id, *SUBIC_ARTICLE_DEC_16)]))
        phuoc_hoa_id = conn.execute(text("SELECT id FROM projects WHERE id=1001 AND active=1")).scalar_one_or_none()
        if phuoc_hoa_id is not None:
            article_batches.append(("2026-12-26", [(phuoc_hoa_id, *PHUOC_HOA_ARTICLE_DEC_26)]))
        izmir_id = conn.execute(text("SELECT id FROM projects WHERE id=1002 AND active=1")).scalar_one_or_none()
        if izmir_id is not None:
            article_batches.append(("2026-12-27", [(izmir_id, *IZMIR_ARTICLE_DEC_27)]))
        for verified_at, articles in article_batches:
            applied = conn.execute(text("""
                INSERT INTO article_backfills (name) VALUES (:verified_at)
                ON CONFLICT (name) DO NOTHING
            """), {"verified_at": verified_at})
            if not applied.rowcount:
                continue
            if engine.dialect.name == "postgresql":
                conn.execute(text("LOCK TABLE news_items IN EXCLUSIVE MODE"))
            columns = ("project_id", "published_at", "title", "summary", "source_name",
                       "source_url", "topic", "source_type", "source_quality", "context")
            conn.execute(text("""
                INSERT INTO news_items
                (id, project_id, title, summary, source_name, source_url, published_at, topic,
                 source_type, source_quality, severity, context, verified_at)
                SELECT (SELECT COALESCE(MAX(id), 2000) + 1 FROM news_items),
                       :project_id, :title, :summary, :source_name, :source_url, :published_at, :topic,
                       :source_type, :source_quality, 'Material', :context, :verified_at
                WHERE EXISTS (SELECT 1 FROM projects WHERE id=:project_id)
                  AND NOT EXISTS (SELECT 1 FROM news_items WHERE project_id=:project_id
                    AND REPLACE(RTRIM(source_url, '/'), '://www.', '://')
                      = REPLACE(RTRIM(:source_url, '/'), '://www.', '://'))
            """), [dict(zip(columns, article), verified_at=verified_at) for article in articles])


def projects_frame(engine: Engine) -> pd.DataFrame:
    return pd.read_sql(text("""
        SELECT p.*, COUNT(n.id) AS news_count
        FROM projects p LEFT JOIN news_items n ON n.project_id=p.id
        GROUP BY p.id ORDER BY p.active DESC, p.name
    """), engine)


def news_frame(engine: Engine) -> pd.DataFrame:
    return pd.read_sql(text("""
        SELECT n.*, p.name AS project_name, p.country
        FROM news_items n JOIN projects p ON p.id=n.project_id
        ORDER BY n.published_at DESC, n.id DESC
    """), engine)


def save_project(engine: Engine, values: dict[str, Any], project_id: int | None = None) -> None:
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("LOCK TABLE projects IN EXCLUSIVE MODE"))
        if project_id:
            conn.execute(text("UPDATE projects SET name=:name,country=:country,aliases=:aliases,active=:active WHERE id=:id"), values | {"id": project_id})
        else:
            next_id = conn.execute(text("SELECT COALESCE(MAX(id),1000)+1 FROM projects")).scalar_one()
            conn.execute(text("INSERT INTO projects (id,name,country,aliases,active) VALUES (:id,:name,:country,:aliases,:active)"), values | {"id": next_id})


def save_news(engine: Engine, values: dict[str, Any], news_id: int | None = None) -> None:
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("LOCK TABLE news_items IN EXCLUSIVE MODE"))
        if news_id:
            assignments = ",".join(f"{key}=:{key}" for key in values)
            conn.execute(text(f"UPDATE news_items SET {assignments} WHERE id=:id"), values | {"id": news_id})
        else:
            existing = conn.execute(text("SELECT id FROM news_items WHERE project_id=:project_id AND source_url=:source_url"), values).first()
            if existing:
                raise ValueError("이 사업에 같은 원문 URL이 이미 등록되어 있습니다.")
            next_id = conn.execute(text("SELECT COALESCE(MAX(id),2000)+1 FROM news_items")).scalar_one()
            columns = ",".join(["id", *values.keys()])
            binds = ",".join([":id", *(f":{key}" for key in values)])
            conn.execute(text(f"INSERT INTO news_items ({columns}) VALUES ({binds})"), values | {"id": next_id})


def save_approvals(engine: Engine, approvals: dict[int, bool]) -> None:
    if not approvals:
        return
    with engine.begin() as conn:
        conn.execute(text("UPDATE news_items SET approved=:approved WHERE id=:id"), [
            {"id": item_id, "approved": 1 if approved else 0} for item_id, approved in approvals.items()
        ])


def ensure_manual_update_gate(engine: Engine) -> None:
    """Upgrade an already-cached connection without resetting an existing cooldown."""
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(8092701)"))
        conn.execute(text('''CREATE TABLE IF NOT EXISTS manual_update_gate (
            id INTEGER PRIMARY KEY, started_at DOUBLE PRECISION NOT NULL
        )'''))
        conn.execute(text('''INSERT INTO manual_update_gate (id, started_at) VALUES (1, 0)
            ON CONFLICT (id) DO NOTHING'''))


def manual_update_remaining(engine: Engine, now: float | None = None) -> int:
    ensure_manual_update_gate(engine)
    now = time.time() if now is None else now
    with engine.connect() as conn:
        started = conn.execute(text("SELECT started_at FROM manual_update_gate WHERE id=1")).scalar_one()
    return max(0, int(started + 3600 - now + 0.999))


def claim_manual_update(engine: Engine, now: float | None = None, *, override_password: str = '', configured_password: str = '') -> bool:
    """One atomic claim shared by every user and app instance using this DB."""
    ensure_manual_update_gate(engine)
    now = time.time() if now is None else now
    import hmac
    override = bool(configured_password) and hmac.compare_digest(override_password.encode(), configured_password.encode())
    with engine.begin() as conn:
        result = conn.execute(text('''UPDATE manual_update_gate SET started_at=:now
            WHERE id=1 AND (started_at <= :cutoff OR :override)'''), {'now': now, 'cutoff': now - 3600, 'override': override})
        return result.rowcount == 1
