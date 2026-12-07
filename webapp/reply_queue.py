"""PostgreSQL reply queue: owner messages commit before any model work begins."""
from __future__ import annotations

import logging
from contextlib import closing
from threading import Event, Thread
from uuid import uuid4

from psycopg2.extras import Json, RealDictCursor

from .agent_runner import DepartmentOutputBlocked, DepartmentUnavailable

logger = logging.getLogger(__name__)
WORKER_LOCK = 883904152


class ReplyWorker:
    def __init__(self, connect, run_event, format_reply):
        self.connect, self.run_event, self.format_reply = connect, run_event, format_reply
        self.stop_event = Event()
        self.wake_event = Event()
        self.thread = Thread(target=self._loop, name="department-replies", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()
        self.thread.join(timeout=1)

    def notify(self):
        self.wake_event.set()

    def _loop(self):
        while not self.stop_event.is_set():
            try:
                # A session lock makes one worker responsible for recovery.
                # A replacement process cannot reset jobs while the old worker
                # still owns this lock. PostgreSQL releases it on disconnect.
                with closing(self.connect()) as lock_conn:
                    lock_conn.autocommit = True
                    with lock_conn.cursor() as cur:
                        cur.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,))
                        acquired = cur.fetchone()[0]
                    if acquired:
                        try:
                            with lock_conn.cursor() as cur:
                                cur.execute("UPDATE agent_reply_jobs SET status='queued',worker_token=NULL,updated_at=NOW() WHERE status='running'")
                            while not self.stop_event.is_set():
                                if not self.process_one():
                                    self.wake_event.wait(0.75)
                                    self.wake_event.clear()
                        finally:
                            with lock_conn.cursor() as cur:
                                cur.execute("SELECT pg_advisory_unlock(%s)", (WORKER_LOCK,))
            except Exception:
                logger.exception("Reply queue worker will retry")
            self.stop_event.wait(1)

    def process_one(self) -> bool:
        conn = self.connect()
        try:
            with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT * FROM agent_reply_jobs WHERE status='queued' ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1")
                job = cur.fetchone()
                if not job:
                    return False
                token = uuid4().hex
                cur.execute("UPDATE agent_reply_jobs SET status='running',worker_token=%s,error='',updated_at=NOW() WHERE id=%s", (token, job["id"]))
        finally:
            conn.close()
        try:
            payload = self._context(job)
            result = self.run_event("discussion_rd" if job["target_role"] == "研发部" else "discussion_market", **payload)
            self._finish(job, token, result)
        except DepartmentOutputBlocked as exc:
            self._fail(job, token, str(exc), {"guardrails": exc.audit})
        except DepartmentUnavailable as exc:
            self._fail(job, token, str(exc))
        except Exception:
            logger.exception("Department reply failed for job %s", job["id"])
            self._fail(job, token, "部门回复暂时失败，你的消息已保存，可以重试")
        return True

    def _context(self, job):
        conn = self.connect()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT title,summary,lede,evidence FROM announcements WHERE id=%s", (job["announcement_id"],))
                announcement = cur.fetchone()
                cur.execute("SELECT body FROM discussion_messages WHERE id=%s", (job["owner_message_id"],))
                question = cur.fetchone()
                if not announcement or not question:
                    raise DepartmentUnavailable("公告或消息已不存在")
                cur.execute("SELECT rd_id,approved_by,note,rd_plan FROM approvals WHERE announcement_id=%s", (job["announcement_id"],))
                approval = cur.fetchone()
                cur.execute("""SELECT role,body AS text FROM discussion_messages
                    WHERE announcement_id=%s AND (id<%s OR reply_to_message_id<%s)
                    ORDER BY created_at DESC,id DESC LIMIT 12""",
                    (job["announcement_id"], job["owner_message_id"], job["owner_message_id"]))
                conversation = [dict(row) for row in reversed(cur.fetchall())]
            return {"announcement_id": job["announcement_id"], "target_role": job["target_role"],
                    "owner_message": question["body"], "announcement_title": announcement["title"],
                    "announcement_context": dict(announcement), "conversation": conversation,
                    "approval": dict(approval) if approval else {}}
        finally:
            conn.close()

    def _finish(self, job, token, result):
        conn = self.connect()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT id FROM agent_reply_jobs WHERE id=%s AND status='running' AND worker_token=%s FOR UPDATE", (job["id"], token))
                if not cur.fetchone():
                    return
                cur.execute("""INSERT INTO discussion_messages (announcement_id,role,body,reply_to_message_id)
                    VALUES (%s,%s,%s,%s) RETURNING id""",
                    (job["announcement_id"], job["target_role"], self.format_reply(result), job["owner_message_id"]))
                result["reply_message_id"] = cur.fetchone()[0]
                cur.execute("UPDATE agent_reply_jobs SET status='completed',result=%s,updated_at=NOW() WHERE id=%s", (Json(result), job["id"]))
                self._record(cur, job, result.get("status", "completed"), result)
        finally:
            conn.close()

    def _fail(self, job, token, error, result=None):
        conn = self.connect()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("UPDATE agent_reply_jobs SET status='failed',error=%s,result=%s,updated_at=NOW() WHERE id=%s AND worker_token=%s AND status='running' RETURNING id", (error, Json(result or {}), job["id"], token))
                if cur.fetchone():
                    self._record(cur, job, "validation_failed" if result else "failed", result or {"error": error})
        finally:
            conn.close()

    @staticmethod
    def _record(cur, job, status, result):
        event = "discussion_rd" if job["target_role"] == "研发部" else "discussion_market"
        cur.execute("INSERT INTO workflow_runs (id,announcement_id,event,status,current_node,state) VALUES (%s,%s,%s,%s,%s,%s)",
                    ("WF-" + uuid4().hex[:16].upper(), job["announcement_id"], event, status, event, Json({**result,"reply_job_id":job["id"]})))
