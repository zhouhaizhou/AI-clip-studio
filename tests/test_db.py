from app.core import db, config


def test_load_config_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("ACS_ASR_PROVIDER", raising=False)
    cfg = config.load_config()
    assert cfg.asr_provider == "mock"
    assert cfg.allowed_exts == (".mp4", ".mov")


def test_migrate_creates_tables(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    names = {r["name"] for r in rows}
    for t in ["acs_tasks", "acs_segments", "acs_assets", "acs_prompt_runs",
              "acs_step_runs", "acs_asset_metrics", "acs_audit_logs"]:
        assert t in names


def test_migrate_is_idempotent(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    db.migrate(conn)
