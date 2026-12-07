CREATE TABLE IF NOT EXISTS announcements (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    accent TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    report_date DATE NOT NULL,
    stats JSONB NOT NULL,
    recommendation TEXT NOT NULL,
    lede TEXT NOT NULL,
    evidence JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS discussion_messages (
    id BIGSERIAL PRIMARY KEY,
    announcement_id TEXT NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('市场部', '研发部', '老板')),
    body TEXT NOT NULL CHECK (char_length(body) BETWEEN 1 AND 4000),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS approvals (
    announcement_id TEXT PRIMARY KEY REFERENCES announcements(id) ON DELETE CASCADE,
    rd_id TEXT NOT NULL UNIQUE,
    approved_by TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    rd_plan JSONB NOT NULL DEFAULT '{}'::jsonb,
    approved_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE approvals ADD COLUMN IF NOT EXISTS rd_plan JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS workflow_runs (
    id TEXT PRIMARY KEY,
    announcement_id TEXT,
    event TEXT NOT NULL,
    status TEXT NOT NULL,
    current_node TEXT NOT NULL DEFAULT '',
    state JSONB NOT NULL DEFAULT '{}'::jsonb,
    trace_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_announcement_time
    ON workflow_runs (announcement_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_discussion_messages_announcement_time
    ON discussion_messages (announcement_id, created_at, id);

ALTER TABLE discussion_messages ADD COLUMN IF NOT EXISTS reply_to_message_id BIGINT
    REFERENCES discussion_messages(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS agent_reply_jobs (
    id TEXT PRIMARY KEY,
    announcement_id TEXT NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    owner_message_id BIGINT NOT NULL UNIQUE REFERENCES discussion_messages(id) ON DELETE CASCADE,
    target_role TEXT NOT NULL CHECK (target_role IN ('市场部','研发部')),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed')),
    worker_token TEXT,
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_reply_jobs_queue ON agent_reply_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_reply_jobs_announcement ON agent_reply_jobs (announcement_id, created_at);

CREATE TABLE IF NOT EXISTS market_research_runs (
    run_date DATE PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running','completed','failed')),
    report_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

