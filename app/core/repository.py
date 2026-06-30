import json
import time
from typing import Optional
from app.core import ids
from app.core.schemas import HighlightCandidate


def _now() -> float:
    return time.time()


class Repo:
    def __init__(self, conn):
        self.conn = conn

    # ---- tasks ----
    def create_task(self, source_path, title=None, category=None, clip_count=8,
                    target_durations=(30,), target_aspects=("9:16",),
                    target_languages=("zh-CN",), growth_template=None) -> str:
        tid = ids.new_task_id()
        now = _now()
        self.conn.execute(
            """INSERT INTO acs_tasks
               (id,status,phase,source_path,title,category,target_durations_json,
                target_aspects_json,target_languages_json,clip_count,growth_template,
                created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (tid, "queued", "queued", source_path, title, category,
             json.dumps(list(target_durations)), json.dumps(list(target_aspects)),
             json.dumps(list(target_languages)), clip_count, growth_template, now, now))
        self.conn.commit()
        return tid

    def get_task(self, task_id) -> Optional[dict]:
        r = self.conn.execute("SELECT * FROM acs_tasks WHERE id=?", (task_id,)).fetchone()
        return dict(r) if r else None

    def list_tasks(self):
        rows = self.conn.execute("SELECT * FROM acs_tasks ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def set_phase(self, task_id, phase):
        self.conn.execute("UPDATE acs_tasks SET phase=?, updated_at=? WHERE id=?",
                          (phase, _now(), task_id))
        self.conn.commit()

    def set_task_status(self, task_id, status, error_type=None, error_message=None):
        self.conn.execute(
            "UPDATE acs_tasks SET status=?, error_type=?, error_message=?, updated_at=? WHERE id=?",
            (status, error_type, error_message, _now(), task_id))
        self.conn.commit()

    def set_cost(self, task_id, cost_json):
        self.conn.execute("UPDATE acs_tasks SET cost_json=?, updated_at=? WHERE id=?",
                          (json.dumps(cost_json), _now(), task_id))
        self.conn.commit()

    # ---- segments ----
    def create_segment(self, task_id, hc: HighlightCandidate) -> str:
        sid = ids.new_segment_id()
        now = _now()
        self.conn.execute(
            """INSERT INTO acs_segments
               (id,task_id,start_ms,end_ms,title,hook,transcript_text,score,reason,type,
                tags_json,risks_json,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, task_id, hc.start_ms, hc.end_ms, hc.title, hc.hook, hc.transcript_text,
             hc.score, hc.reason, hc.type, json.dumps(hc.tags, ensure_ascii=False),
             json.dumps(hc.risks, ensure_ascii=False), "candidate", now, now))
        self.conn.commit()
        return sid

    def list_segments(self, task_id):
        rows = self.conn.execute(
            "SELECT * FROM acs_segments WHERE task_id=? ORDER BY score DESC", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_segment(self, seg_id):
        r = self.conn.execute("SELECT * FROM acs_segments WHERE id=?", (seg_id,)).fetchone()
        return dict(r) if r else None

    def set_segment_status(self, seg_id, status):
        self.conn.execute("UPDATE acs_segments SET status=?, updated_at=? WHERE id=?",
                          (status, _now(), seg_id))
        self.conn.commit()

    def update_segment_fields(self, seg_id, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE acs_segments SET {cols}, updated_at=? WHERE id=?",
                          (*fields.values(), _now(), seg_id))
        self.conn.commit()

    # ---- assets ----
    def create_asset(self, task_id, segment_id, duration, aspect, language, variant=0) -> str:
        aid = ids.new_asset_id()
        now = _now()
        self.conn.execute(
            """INSERT INTO acs_assets
               (id,task_id,segment_id,duration,aspect,language,variant,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (aid, task_id, segment_id, duration, aspect, language, variant, "candidate", now, now))
        self.conn.commit()
        return aid

    def list_assets(self, task_id):
        rows = self.conn.execute(
            "SELECT * FROM acs_assets WHERE task_id=? ORDER BY created_at", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_asset(self, asset_id):
        r = self.conn.execute("SELECT * FROM acs_assets WHERE id=?", (asset_id,)).fetchone()
        return dict(r) if r else None

    def update_asset(self, asset_id, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE acs_assets SET {cols}, updated_at=? WHERE id=?",
                          (*fields.values(), _now(), asset_id))
        self.conn.commit()

    # ---- step / prompt runs ----
    def record_step_run(self, task_id, step, status, started_at, finished_at,
                        error_type=None, error_message=None, artifacts=None, metrics=None):
        dur = int((finished_at - started_at) * 1000) if (started_at and finished_at) else None
        self.conn.execute(
            """INSERT INTO acs_step_runs
               (id,task_id,step,status,started_at,finished_at,duration_ms,
                error_type,error_message,artifacts_json,metrics_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ids.new_id("step"), task_id, step, status, started_at, finished_at, dur,
             error_type, error_message,
             json.dumps(artifacts, ensure_ascii=False) if artifacts else None,
             json.dumps(metrics, ensure_ascii=False) if metrics else None))
        self.conn.commit()

    def record_prompt_run(self, task_id, step, provider, model, prompt_version,
                          input_hash, input_tokens, output_tokens, cost):
        self.conn.execute(
            """INSERT INTO acs_prompt_runs
               (id,task_id,step,provider,model,prompt_version,input_hash,
                input_tokens,output_tokens,cost,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ids.new_id("prun"), task_id, step, provider, model, prompt_version,
             input_hash, input_tokens, output_tokens, cost, _now()))
        self.conn.commit()

    # ---- metrics / audit ----
    def record_event(self, event, task_id=None, segment_id=None, asset_id=None, payload=None):
        self.conn.execute(
            """INSERT INTO acs_asset_metrics
               (id,task_id,segment_id,asset_id,event,payload_json,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (ids.new_id("ev"), task_id, segment_id, asset_id, event,
             json.dumps(payload, ensure_ascii=False) if payload else None, _now()))
        self.conn.commit()

    def record_audit(self, action, task_id=None, payload=None):
        self.conn.execute(
            "INSERT INTO acs_audit_logs (id,task_id,action,payload_json,created_at) VALUES (?,?,?,?,?)",
            (ids.new_id("aud"), task_id, action,
             json.dumps(payload, ensure_ascii=False) if payload else None, _now()))
        self.conn.commit()
