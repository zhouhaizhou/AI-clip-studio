import time
from typing import Optional

TERMINAL = ("succeeded", "failed", "cancelled")


def claim_next(conn, owner: str, lease_seconds: int = 600) -> Optional[dict]:
    now = time.time()
    cur = conn.execute(
        """UPDATE acs_tasks
           SET status='running', lease_owner=?, lease_expires_at=?, heartbeat_at=?,
               attempts=attempts+1, phase='probing', updated_at=?
           WHERE id = (SELECT id FROM acs_tasks WHERE status='queued'
                       ORDER BY created_at LIMIT 1)
             AND status='queued'""",
        (owner, now + lease_seconds, now, now))
    conn.commit()
    if cur.rowcount != 1:
        return None
    r = conn.execute("SELECT * FROM acs_tasks WHERE lease_owner=? AND status='running' "
                     "ORDER BY updated_at DESC LIMIT 1", (owner,)).fetchone()
    return dict(r) if r else None


def heartbeat(conn, task_id, owner) -> bool:
    now = time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET heartbeat_at=?, updated_at=? WHERE id=? AND lease_owner=? AND status='running'",
        (now, now, task_id, owner))
    conn.commit()
    return cur.rowcount == 1


def finish(conn, task_id, status, error_type=None, error_message=None) -> bool:
    assert status in TERMINAL
    now = time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET status=?, error_type=?, error_message=?, updated_at=? "
        "WHERE id=? AND status='running'",
        (status, error_type, error_message, now, task_id))
    conn.commit()
    return cur.rowcount == 1


def request_cancel(conn, task_id) -> bool:
    now = time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET status='cancelled', updated_at=? WHERE id=? AND status='queued'",
        (now, task_id))
    if cur.rowcount == 1:
        conn.commit()
        return True
    cur = conn.execute(
        "UPDATE acs_tasks SET phase='cancel_requested', updated_at=? WHERE id=? AND status='running'",
        (now, task_id))
    conn.commit()
    return cur.rowcount == 1


def is_cancelled(conn, task_id) -> bool:
    r = conn.execute("SELECT status, phase FROM acs_tasks WHERE id=?", (task_id,)).fetchone()
    if not r:
        return False
    return r["status"] == "cancelled" or r["phase"] == "cancel_requested"


def reclaim_expired(conn, now=None, max_attempts: int = 3) -> dict:
    now = now if now is not None else time.time()
    expired = conn.execute(
        "SELECT id, attempts FROM acs_tasks "
        "WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
        (now,)).fetchall()
    requeued = deadlettered = 0
    for row in expired:
        if row["attempts"] >= max_attempts:
            conn.execute(
                "UPDATE acs_tasks SET status='failed', error_type='LEASE_EXPIRED', "
                "error_message='lease expired, max attempts reached', "
                "lease_owner=NULL, lease_expires_at=NULL, updated_at=? "
                "WHERE id=? AND status='running'", (now, row["id"]))
            deadlettered += 1
        else:
            conn.execute(
                "UPDATE acs_tasks SET status='queued', lease_owner=NULL, "
                "lease_expires_at=NULL, updated_at=? WHERE id=? AND status='running'",
                (now, row["id"]))
            requeued += 1
    conn.commit()
    return {"requeued": requeued, "deadlettered": deadlettered}
