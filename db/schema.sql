CREATE TABLE IF NOT EXISTS acs_tasks (
  id TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'queued',
  phase TEXT,
  source_path TEXT,
  title TEXT,
  category TEXT,
  target_durations_json TEXT NOT NULL DEFAULT '[30]',
  target_aspects_json TEXT NOT NULL DEFAULT '["9:16"]',
  target_languages_json TEXT NOT NULL DEFAULT '["zh-CN"]',
  clip_count INTEGER NOT NULL DEFAULT 8,
  growth_template TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  lease_owner TEXT,
  lease_expires_at REAL,
  heartbeat_at REAL,
  error_type TEXT,
  error_message TEXT,
  cost_json TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_segments (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  start_ms INTEGER NOT NULL,
  end_ms INTEGER NOT NULL,
  title TEXT,
  hook TEXT,
  transcript_text TEXT,
  score REAL,
  reason TEXT,
  type TEXT,
  tags_json TEXT,
  risks_json TEXT,
  status TEXT NOT NULL DEFAULT 'candidate',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_assets (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  segment_id TEXT NOT NULL,
  duration INTEGER NOT NULL,
  aspect TEXT NOT NULL,
  language TEXT NOT NULL,
  variant INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'candidate',
  preview_path TEXT,
  final_path TEXT,
  cover_path TEXT,
  subtitle_path TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_prompt_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  step TEXT NOT NULL,
  provider TEXT, model TEXT, prompt_version TEXT,
  input_hash TEXT, input_tokens INTEGER, output_tokens INTEGER, cost REAL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_step_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  step TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at REAL, finished_at REAL, duration_ms INTEGER,
  error_type TEXT, error_message TEXT,
  artifacts_json TEXT, metrics_json TEXT
);
CREATE TABLE IF NOT EXISTS acs_asset_metrics (
  id TEXT PRIMARY KEY,
  task_id TEXT, segment_id TEXT, asset_id TEXT,
  event TEXT NOT NULL, payload_json TEXT,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_audit_logs (
  id TEXT PRIMARY KEY,
  task_id TEXT, action TEXT NOT NULL, payload_json TEXT,
  created_at REAL NOT NULL
);
