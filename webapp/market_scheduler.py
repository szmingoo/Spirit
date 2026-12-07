"""Daily 08:00 Asia/Shanghai market research scheduler."""
from __future__ import annotations

import logging
from contextlib import closing
from datetime import date, datetime, time, timedelta
from threading import Event, Thread
from typing import Callable
from zoneinfo import ZoneInfo

from psycopg2.extras import Json, RealDictCursor

logger = logging.getLogger(__name__)
BEIJING = ZoneInfo("Asia/Shanghai")
SCHEDULER_LOCK = 883904153
FAILED_RETRY_AFTER = timedelta(minutes=15)
STALE_RUNNING_AFTER = timedelta(hours=2)


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=BEIJING)


def claim_decision(
    status: str | None,
    started_at: datetime | None,
    updated_at: datetime | None,
    now: datetime,
    *,
    force: bool = False,
) -> str:
    """Decide whether a date can start: insert, reclaim, or skip."""
    if status is None:
        return "insert"
    if status == "completed":
        return "skip"
    if status == "running":
        moment = _aware(started_at or updated_at)
        if moment is not None and now - moment < STALE_RUNNING_AFTER:
            return "skip"
        return "reclaim"
    if status == "failed" and not force:
        moment = _aware(updated_at)
        if moment is not None and now - moment < FAILED_RETRY_AFTER:
            return "skip"
    return "reclaim"


class DailyMarketResearchScheduler:
    def __init__(self, connect: Callable, run_batch: Callable[[date], list[str]], hour: int = 8, minute: int = 0):
        self.connect = connect
        self.run_batch = run_batch
        self.hour = hour
        self.minute = minute
        self.stop_event = Event()
        self.thread = Thread(target=self._loop, name="daily-market-research", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=2)

    def trigger(self, run_date: date | None = None, *, force: bool = False) -> dict:
        target = run_date or datetime.now(BEIJING).date()
        claimed = self._claim(target, force=force)
        if not claimed:
            return {"started": False, "run_date": target.isoformat(), "status": self.status(target)}
        Thread(target=self._run_claimed, args=(target,), name=f"market-research-{target.isoformat()}", daemon=True).start()
        return {"started": True, "run_date": target.isoformat(), "status": "running"}

    def status(self, run_date: date | None = None) -> str:
        target = run_date or datetime.now(BEIJING).date()
        conn = self.connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM market_research_runs WHERE run_date=%s", (target,))
                row = cur.fetchone()
            return row[0] if row else "not_started"
        finally:
            conn.close()

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                with closing(self.connect()) as lock_conn:
                    lock_conn.autocommit = True
                    with lock_conn.cursor() as cur:
                        cur.execute("SELECT pg_try_advisory_lock(%s)", (SCHEDULER_LOCK,))
                        acquired = cur.fetchone()[0]
                    if not acquired:
                        self.stop_event.wait(5)
                        continue
                    try:
                        self._release_orphan_running()
                        self._wait_and_trigger()
                    finally:
                        with lock_conn.cursor() as cur:
                            cur.execute("SELECT pg_advisory_unlock(%s)", (SCHEDULER_LOCK,))
            except Exception:
                logger.exception("Daily market research scheduler will retry")
                self.stop_event.wait(5)

    def _wait_and_trigger(self) -> None:
        while not self.stop_event.is_set():
            now = datetime.now(BEIJING)
            due = datetime.combine(now.date(), time(self.hour, self.minute), tzinfo=BEIJING)
            if now >= due:
                self.trigger(now.date())
                due = datetime.combine(now.date() + timedelta(days=1), time(self.hour, self.minute), tzinfo=BEIJING)
            remaining = (due - datetime.now(BEIJING)).total_seconds()
            if self.stop_event.wait(min(max(remaining, 1), 60)):
                return

    def _release_orphan_running(self) -> None:
        """A running row left by a dead process cannot still hold this lock."""
        conn = self.connect()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    """UPDATE market_research_runs
                       SET status='failed', error='上次调研进程已退出，等待重试',
                           updated_at=NOW() - INTERVAL '16 minutes'
                       WHERE status='running'"""
                )
        finally:
            conn.close()

    def _claim(self, run_date: date, *, force: bool = False) -> bool:
        conn = self.connect()
        try:
            with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """INSERT INTO market_research_runs (run_date,status)
                       VALUES (%s,'running') ON CONFLICT (run_date) DO NOTHING
                       RETURNING run_date""",
                    (run_date,),
                )
                if cur.fetchone():
                    return True
                cur.execute(
                    "SELECT status, started_at, updated_at FROM market_research_runs WHERE run_date=%s FOR UPDATE",
                    (run_date,),
                )
                row = cur.fetchone()
                decision = claim_decision(
                    row["status"] if row else None,
                    row["started_at"] if row else None,
                    row["updated_at"] if row else None,
                    datetime.now(BEIJING),
                    force=force,
                )
                if decision != "reclaim":
                    return False
                cur.execute(
                    """UPDATE market_research_runs
                       SET status='running', error='', started_at=NOW(), updated_at=NOW()
                       WHERE run_date=%s""",
                    (run_date,),
                )
                return True
        finally:
            conn.close()

    def _run_claimed(self, run_date: date) -> None:
        try:
            report_ids = self.run_batch(run_date)
            conn = self.connect()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(
                        "UPDATE market_research_runs SET status='completed',report_ids=%s,finished_at=NOW(),updated_at=NOW() WHERE run_date=%s",
                        (Json(report_ids), run_date),
                    )
            finally:
                conn.close()
        except Exception as exc:
            logger.exception("Daily market research failed for %s", run_date)
            conn = self.connect()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(
                        "UPDATE market_research_runs SET status='failed',error=%s,finished_at=NOW(),updated_at=NOW() WHERE run_date=%s",
                        (str(exc)[:4000], run_date),
                    )
            finally:
                conn.close()
