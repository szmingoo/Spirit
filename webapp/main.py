"""FastAPI backend for the Spirit AI Company announcement board."""

from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg2
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from psycopg2.extras import Json, RealDictCursor

from .agent_graph import run_agent_event
from .agent_runner import DepartmentOutputBlocked, DepartmentUnavailable
from .seed_data import ANNOUNCEMENTS, DEFAULT_MESSAGES
from .reply_queue import ReplyWorker
from .market_scheduler import BEIJING, DailyMarketResearchScheduler

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/spirit_company"

@asynccontextmanager
async def lifespan(application: FastAPI):
    conn = connection()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(SCHEMA.read_text(encoding="utf-8"))
    finally:
        conn.close()
    worker = ReplyWorker(connection, run_agent_event, agent_reply_text)
    scheduler = DailyMarketResearchScheduler(
        connection,
        run_daily_market_research_batch,
        hour=int(os.getenv("MARKET_RESEARCH_HOUR", "8")),
        minute=int(os.getenv("MARKET_RESEARCH_MINUTE", "0")),
    )
    application.state.reply_worker = worker
    application.state.market_scheduler = scheduler
    worker.start()
    scheduler.start()
    try:
        yield
    finally:
        worker.stop()
        scheduler.stop()


app = FastAPI(title="Spirit AI Company Board", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4174",
        "http://127.0.0.1:4174",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class MessageCreate(BaseModel):
    role: str = Field(pattern="^(市场部|研发部|老板)$")
    target_role: str | None = Field(default=None, pattern="^(市场部|研发部|老板)$")
    text: str = Field(min_length=1, max_length=4000)


class ApprovalCreate(BaseModel):
    approved_by: str = Field(default="老板", min_length=1, max_length=100)
    note: str = Field(default="", max_length=4000)


class MarketResearchRequest(BaseModel):
    topic: str = Field(min_length=2, max_length=200)
    category: str = Field(default="综合", min_length=1, max_length=50)
    constraints: str = Field(default="", max_length=2000)


def mentioned_role(text: str) -> str | None:
    match = re.search(r"@(市场部|研发部|老板)", text)
    return match.group(1) if match else None


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def connection():
    return psycopg2.connect(database_url())


def close_connection(conn) -> None:
    if conn is not None:
        conn.close()


def agent_reply_text(result: dict[str, Any]) -> str:
    response = result.get("response", "")
    links = [f"{item.get('title', '公开来源')}：{item['url']}" for item in result.get("sources", [])[:3]
             if item.get("url", "").startswith(("https://", "http://")) and item["url"] not in response]
    if links:
        response = response[:2800] + "\n\n来源：\n" + "\n".join(links)
    return response[:4000]


def announcement_row(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["date"] = data.pop("report_date").isoformat()
    return data


def record_workflow(event: str, result: dict[str, Any], announcement_id: str | None = None) -> str:
    run_id = f"WF-{uuid4().hex[:16].upper()}"
    conn = connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO workflow_runs (id, announcement_id, event, status, current_node, state)
                VALUES (%s,%s,%s,%s,%s,%s)
                """,
                (run_id, announcement_id, event, result.get("status", "completed"), event, Json(result)),
            )
        conn.commit()
    finally:
        close_connection(conn)
    return run_id


def run_workflow(event: str, announcement_id: str | None = None, **payload: Any) -> tuple[str, dict[str, Any]]:
    try:
        result = run_agent_event(event, announcement_id=announcement_id, **payload)
    except DepartmentOutputBlocked as exc:
        record_workflow(event, {"status": "validation_failed", "guardrails": exc.audit}, announcement_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except DepartmentUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return record_workflow(event, result, announcement_id), result


def generated_announcement_record(result: dict[str, Any]) -> dict[str, Any]:
    announcement = result["announcement"]
    research = announcement.get("research", {})
    sources = research.get("sources", [])
    source_cards = [
        {"title": item.get("title", "公开来源"), "text": item.get("snippet", ""), "source": item.get("title", "公开来源"), "href": item.get("url", "")}
        for item in sources[:3]
        if item.get("url")
    ]
    return {
        "id": announcement["id"],
        "category": announcement.get("category", "综合"),
        "accent": "#2e7556",
        "title": announcement.get("title", "市场机会调研"),
        "summary": announcement.get("summary", "市场部已完成初步调研。"),
        "report_date": date.today().isoformat(),
        "stats": [[research.get("market_size") or "待核实", "可服务市场"], ["查看详情", "盈利判断"]],
        "recommendation": announcement.get("recommendation", "待老板审批"),
        "lede": f"调研主题：{research.get('topic', '')}。方法：{research.get('method', '')}。",
        "evidence": [
            {"title": "调研内容", "text": f"目标购买者：{research.get('buyer', '')}"},
            {"title": "大致消费人数", "text": research.get("market_size", "待核实")},
            {"title": "市场判断", "text": research.get("market_verdict", "待核实")},
            {"title": "能否赚钱", "text": research.get("profitability", "待核实")},
            {"title": "软件赋能方案", "text": research.get("software_solution", "待核实")},
            {"title": "研发可行性", "text": research.get("development_feasibility", "待核实")},
            {"title": "竞争对手", "text": research.get("competitors", "待核实")},
            {"title": "关键风险", "text": research.get("risks", "待核实")},
        ] + source_cards,
    }


def insert_generated_announcement(record: dict[str, Any]) -> None:
    conn = connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO announcements
                    (id, category, accent, title, summary, report_date, stats, recommendation, lede, evidence)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    record["id"], record["category"], record["accent"], record["title"], record["summary"],
                    record["report_date"], Json(record["stats"]), record["recommendation"], record["lede"], Json(record["evidence"]),
                ),
            )
        conn.commit()
    finally:
        close_connection(conn)


def seed_database() -> None:
    conn = connection()
    try:
        with conn.cursor() as cur:
            cur.execute(SCHEMA.read_text(encoding="utf-8"))
            for item in ANNOUNCEMENTS:
                cur.execute(
                    """
                    INSERT INTO announcements
                        (id, category, accent, title, summary, report_date, stats, recommendation, lede, evidence)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        category=EXCLUDED.category, accent=EXCLUDED.accent, title=EXCLUDED.title,
                        summary=EXCLUDED.summary, report_date=EXCLUDED.report_date, stats=EXCLUDED.stats,
                        recommendation=EXCLUDED.recommendation, lede=EXCLUDED.lede, evidence=EXCLUDED.evidence,
                        updated_at=NOW()
                    """,
                    (
                        item["id"], item["category"], item["accent"], item["title"], item["summary"],
                        item["report_date"], Json(item["stats"]), item["recommendation"], item["lede"], Json(item["evidence"]),
                    ),
                )
                for role, body in DEFAULT_MESSAGES[item["id"]]:
                    cur.execute(
                        """
                        INSERT INTO discussion_messages (announcement_id, role, body)
                        SELECT %s, %s, %s
                        WHERE NOT EXISTS (
                            SELECT 1 FROM discussion_messages
                            WHERE announcement_id=%s AND role=%s AND body=%s
                        )
                        """,
                        (item["id"], role, body, item["id"], role, body),
                    )
        conn.commit()
    finally:
        close_connection(conn)


@app.get("/api/health")
def health() -> dict[str, Any]:
    conn = None
    try:
        conn = connection()
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return {"ok": True, "database": "postgresql"}
    except psycopg2.Error as exc:
        print(f"database error: {exc}")
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    finally:
        close_connection(conn)


@app.post("/api/workflows/market-research", status_code=202)
def start_market_research(payload: MarketResearchRequest) -> dict[str, Any]:
    report_id = f"MR-{date.today().strftime('%Y%m%d')}-{uuid4().hex[:4].upper()}"
    run_id, result = run_workflow(
        "market_research",
        announcement_id=report_id,
        topic=payload.topic,
        category=payload.category,
        constraints=payload.constraints,
    )
    record = generated_announcement_record(result)
    insert_generated_announcement(record)
    ensure_market_brief(record["id"])
    return {"run_id": run_id, "announcement": record, "status": result.get("status", "announcement_ready")}


SEGMENT_ACCENTS = {"2C": "#c46b3a", "2B": "#2e7556", "2G": "#3d6ea8"}
MARKET_TOPIC_POOL = {
    "2C": [
        ("家庭临期食材与一周备餐提醒", "食"),
        ("租房报修进度与押金扣费留痕", "住"),
        ("个人通勤停车与充电找位", "行"),
        ("个人闲置衣物转卖与回收预约", "衣"),
        ("家长课后托管接送与请假协调", "教育"),
        ("个人慢病用药与复诊提醒", "健康"),
    ],
    "2B": [
        ("餐饮门店备货与食材损耗", "食"),
        ("非标制造业来图报价与工艺助手", "制造业"),
        ("跨境电商 SKU 合规资料助手", "跨境电商"),
        ("物流回单核对与运费对账", "物流运输"),
        ("连锁零售库存周转与补货", "零售"),
        ("家政公司排班与工单履约", "家政"),
        ("维修门店配件库存与服务工单", "维修服务"),
        ("小型批发商订单与应收账款", "批发"),
    ],
    "2G": [
        ("社区养老服务调度与家属协同", "养老服务"),
        ("街道公共停车与充电资源调度", "城市治理"),
        ("社区垃圾分类回收台账", "环境卫生"),
        ("基层政务热线工单分派", "政务服务"),
        ("校园课后服务名额与安全接送", "教育公共服务"),
        ("农业合作社补贴申报与订单台账", "农业"),
        ("市政设施巡检与报修闭环", "市政"),
    ],
}


def daily_market_topics(run_date: date) -> list[tuple[str, str, str]]:
    """One 2C, one 2B, and one 2G topic for the given Beijing date."""
    ordinal = run_date.toordinal()
    picks: list[tuple[str, str, str]] = []
    for segment in ("2C", "2B", "2G"):
        pool = MARKET_TOPIC_POOL[segment]
        topic, industry = pool[ordinal % len(pool)]
        picks.append((segment, topic, industry))
    return picks


def announcement_exists(report_id: str) -> bool:
    conn = connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM announcements WHERE id=%s", (report_id,))
            return cur.fetchone() is not None
    finally:
        conn.close()


def run_daily_market_research_batch(run_date: date) -> list[str]:
    report_ids: list[str] = []
    errors: list[str] = []
    for segment, topic, industry in daily_market_topics(run_date):
        report_id = f"MR-{run_date.strftime('%Y%m%d')}-{segment}"
        try:
            if announcement_exists(report_id):
                ensure_market_brief(report_id)
                report_ids.append(report_id)
                continue
            _, result = run_workflow(
                "market_research",
                announcement_id=report_id,
                topic=topic,
                category=segment,
                constraints=(
                    f"这是每天 08:00 定时调研的一项，客户类型必须是 {segment}（2C 消费者 / 2B 企业 / 2G 政府与公共服务）。"
                    f"行业场景：{industry}。主题：{topic}。"
                    "必须判断软件赋能、谁使用、谁决策、谁付费或采购、市场规模、付费可能、竞品、研发可行性与盈利假设，并附公开来源。"
                ),
            )
            record = generated_announcement_record(result)
            record["id"] = report_id
            record["category"] = segment
            record["accent"] = SEGMENT_ACCENTS[segment]
            record["report_date"] = run_date.isoformat()
            insert_generated_announcement(record)
            ensure_market_brief(report_id)
            report_ids.append(report_id)
        except Exception as exc:
            print(f"daily market research failed: {segment} {topic}: {exc}")
            errors.append(f"{segment} {topic}: {exc}")
    if len(report_ids) < 3 or errors:
        raise RuntimeError("；".join(errors) or "三项市场调研均未生成公告")
    return report_ids


@app.post("/api/workflows/daily-market-research", status_code=202)
def daily_market_research(request: Request) -> dict[str, Any]:
    """Queue today's three scans; the scheduler performs them in the background."""
    scheduler = getattr(request.app.state, "market_scheduler", None)
    if scheduler is None:
        raise HTTPException(status_code=503, detail="market_scheduler_unavailable")
    return scheduler.trigger(force=True)


@app.get("/api/workflows/daily-market-research/status")
def daily_market_research_status(request: Request) -> dict[str, Any]:
    scheduler = getattr(request.app.state, "market_scheduler", None)
    if scheduler is None:
        raise HTTPException(status_code=503, detail="market_scheduler_unavailable")
    target = datetime.now(BEIJING).date()
    return {
        "run_date": target.isoformat(),
        "status": scheduler.status(target),
        "schedule": "每天 08:00 Asia/Shanghai",
        "segments": ["2C", "2B", "2G"],
    }


def announcement_workflow_status(approved: bool, handed_to_rd: bool) -> str:
    if approved:
        return "已审核"
    if handed_to_rd:
        return "已交研发"
    return "待老板确认"


@app.get("/api/announcements")
def list_announcements() -> list[dict[str, Any]]:
    conn = None
    try:
        conn = connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM announcements ORDER BY report_date DESC, id")
            rows = [announcement_row(row) for row in cur.fetchall()]
            cur.execute("SELECT announcement_id, rd_id FROM approvals")
            approvals = {row["announcement_id"]: row["rd_id"] for row in cur.fetchall()}
            cur.execute("""
                SELECT DISTINCT announcement_id FROM agent_reply_jobs WHERE target_role='研发部'
                UNION
                SELECT DISTINCT announcement_id FROM discussion_messages
                WHERE role='老板' AND body LIKE %s
            """, ("%@研发部%",))
            handed_to_rd = {row["announcement_id"] for row in cur.fetchall()}
        for row in rows:
            row["approval"] = approvals.get(row["id"])
            row["workflow_status"] = announcement_workflow_status(bool(row["approval"]), row["id"] in handed_to_rd)
        return rows
    except psycopg2.Error as exc:
        print(f"database error: {exc}")
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    finally:
        close_connection(conn)


@app.get("/api/announcements/{announcement_id}")
def get_announcement(announcement_id: str) -> dict[str, Any]:
    conn = None
    try:
        conn = connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM announcements WHERE id=%s", (announcement_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="not_found")
            cur.execute("SELECT rd_id, approved_by, note, rd_plan, approved_at FROM approvals WHERE announcement_id=%s", (announcement_id,))
            approval = cur.fetchone()
        data = announcement_row(row)
        data["approval"] = dict(approval) if approval else None
        return data
    except HTTPException:
        raise
    except psycopg2.Error as exc:
        print(f"database error: {exc}")
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    finally:
        close_connection(conn)


@app.get("/api/announcements/{announcement_id}/messages")
def list_messages(announcement_id: str) -> list[dict[str, Any]]:
    conn = None
    try:
        conn = connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT 1 FROM announcements WHERE id=%s", (announcement_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="not_found")
            cur.execute(
                "SELECT id, role, body AS text, reply_to_message_id, created_at FROM discussion_messages WHERE announcement_id=%s ORDER BY created_at, id",
                (announcement_id,),
            )
            return [dict(row) for row in cur.fetchall()]
    except HTTPException:
        raise
    except psycopg2.Error as exc:
        print(f"database error: {exc}")
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    finally:
        close_connection(conn)


@app.post("/api/announcements/{announcement_id}/brief", status_code=201)
def ensure_market_brief(announcement_id: str) -> dict[str, Any]:
    """Summarize the existing report once, without inventing new research."""
    conn = connection()
    try:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT title,summary,category,evidence FROM announcements WHERE id=%s FOR UPDATE", (announcement_id,))
            report = cur.fetchone()
            if not report:
                raise HTTPException(status_code=404, detail="not_found")
            cur.execute("SELECT id,role,body AS text,created_at FROM discussion_messages WHERE announcement_id=%s ORDER BY created_at,id LIMIT 1", (announcement_id,))
            first = cur.fetchone()
            if first:
                return dict(first)
            evidence = report["evidence"] or []
            category = report.get("category") or "综合"
            verdict = next((item.get("text", "") for item in evidence if any(word in item.get("title", "") for word in ("赚钱", "盈利"))), "")
            body = f"@老板，市场部今日简报（{category}）：{report['title']}。{report['summary'][:140]}"
            if verdict:
                body += "\n" + verdict[:120]
            source = next((item for item in evidence if item.get("href", "").startswith(("https://", "http://"))), None)
            if source:
                body += f"\n来源：{source.get('source', '公开来源')} {source['href']}"
            cur.execute("INSERT INTO discussion_messages (announcement_id,role,body) VALUES (%s,'市场部',%s) RETURNING id,role,body AS text,created_at", (announcement_id, body[:4000]))
            return dict(cur.fetchone())
    finally:
        conn.close()


@app.post("/api/announcements/{announcement_id}/messages", status_code=201)
def create_message(announcement_id: str, payload: MessageCreate, request: Request) -> dict[str, Any]:
    target_role = payload.target_role or mentioned_role(payload.text)
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    conn = None
    try:
        conn = connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT 1 FROM announcements WHERE id=%s", (announcement_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="not_found")
            cur.execute(
                "INSERT INTO discussion_messages (announcement_id, role, body) VALUES (%s,%s,%s) RETURNING id, role, body AS text, created_at",
                (announcement_id, payload.role, text),
            )
            owner_row = dict(cur.fetchone())
            job = None
            if payload.role == "老板" and target_role in {"市场部", "研发部"}:
                cur.execute(
                    """INSERT INTO agent_reply_jobs (id,announcement_id,owner_message_id,target_role)
                       VALUES (%s,%s,%s,%s) RETURNING id,owner_message_id,target_role,status,error,created_at""",
                    ("RJ-" + uuid4().hex[:16].upper(), announcement_id, owner_row["id"], target_role),
                )
                job = dict(cur.fetchone())
        conn.commit()
        worker = getattr(request.app.state, "reply_worker", None)
        if job and worker:
            worker.notify()
        return {"created": owner_row, "agent_reply": None, "reply_job": job}
    except HTTPException:
        raise
    except psycopg2.Error as exc:
        if conn:
            conn.rollback()
        print(f"database error: {exc}")
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    finally:
        close_connection(conn)


@app.get("/api/announcements/{announcement_id}/reply-jobs")
def list_reply_jobs(announcement_id: str) -> list[dict[str, Any]]:
    conn = connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""SELECT id,owner_message_id,target_role,status,error,created_at,updated_at
                FROM agent_reply_jobs WHERE announcement_id=%s AND status IN ('queued','running','failed')
                ORDER BY created_at,id""", (announcement_id,))
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


@app.post("/api/announcements/{announcement_id}/reply-jobs/{job_id}/retry")
def retry_reply(announcement_id: str, job_id: str, request: Request) -> dict[str, Any]:
    conn = connection()
    try:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("UPDATE agent_reply_jobs SET status='queued',error='',updated_at=NOW() WHERE id=%s AND announcement_id=%s AND status='failed' RETURNING id,status", (job_id, announcement_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=409, detail="任务不存在或无需重试")
        worker = getattr(request.app.state, "reply_worker", None)
        if worker:
            worker.notify()
        return dict(row)
    finally:
        conn.close()


@app.post("/api/announcements/{announcement_id}/approve", status_code=201)
def approve_announcement(announcement_id: str, payload: ApprovalCreate) -> dict[str, Any]:
    title_conn = connection()
    try:
        with title_conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT title, summary, lede, evidence FROM announcements WHERE id=%s", (announcement_id,))
            title_row = cur.fetchone()
            if not title_row:
                raise HTTPException(status_code=404, detail="not_found")
            cur.execute("SELECT * FROM approvals WHERE announcement_id=%s", (announcement_id,))
            existing = cur.fetchone()
            if existing:
                return dict(existing)
    finally:
        close_connection(title_conn)
    run_id, agent_result = run_workflow(
        "owner_approval",
        announcement_id=announcement_id,
        announcement_title=title_row["title"],
        announcement_context=dict(title_row),
        owner_message=payload.note or "老板已批准研发，请给出执行计划",
        approval={"approved_by": payload.approved_by, "note": payload.note},
    )
    conn = None
    try:
        conn = connection()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT 1 FROM announcements WHERE id=%s", (announcement_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="not_found")
            rd_id = "RD-" + announcement_id.removeprefix("MR-")
            cur.execute(
                """
                INSERT INTO approvals (announcement_id, rd_id, approved_by, note, rd_plan)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (announcement_id) DO UPDATE SET note=EXCLUDED.note, rd_plan=EXCLUDED.rd_plan
                RETURNING announcement_id, rd_id, approved_by, note, rd_plan, approved_at
                """,
                (
                    announcement_id,
                    rd_id,
                    payload.approved_by,
                    payload.note,
                    Json(agent_result.get("rd_plan", {})),
                ),
            )
            row = dict(cur.fetchone())
            cur.execute(
                "INSERT INTO discussion_messages (announcement_id, role, body) VALUES (%s,%s,%s)",
                (announcement_id, "研发部", agent_reply_text(agent_result)),
            )
        conn.commit()
        row["run_id"] = run_id
        return row
    except HTTPException:
        raise
    except psycopg2.Error as exc:
        if conn:
            conn.rollback()
        print(f"database error: {exc}")
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    finally:
        close_connection(conn)


if DIST.exists():
    assets = DIST / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")


@app.get("/{path:path}")
def frontend(path: str):
    if path.startswith("api/"):
        raise HTTPException(status_code=404, detail="not_found")
    index = DIST / "index.html"
    if not index.exists():
        raise HTTPException(status_code=503, detail="frontend_not_built")
    return FileResponse(index)

