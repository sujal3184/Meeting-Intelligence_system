import sqlite3
import json
from datetime import datetime

DB_PATH = "db/tasks.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables if they don't exist."""
    conn = get_connection()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS meetings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            transcript TEXT,
            decisions TEXT,
            summary TEXT,
            processed_at TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            meeting_id INTEGER,
            action TEXT,
            assignee TEXT,
            assignment_reason TEXT,
            deadline_date TEXT,
            deadline_text TEXT,
            priority TEXT,
            context TEXT,
            confidence REAL,
            status TEXT DEFAULT 'pending',
            trello_card_id TEXT,
            slack_notified INTEGER DEFAULT 0,
            nudge_sent INTEGER DEFAULT 0,
            escalated INTEGER DEFAULT 0,
            completed_at TEXT,
            created_at TEXT,
            simulated_day INTEGER DEFAULT 0,
            blocks_task_id TEXT,
            blocked_by_task_id TEXT,
            is_blocked INTEGER DEFAULT 0,
            FOREIGN KEY (meeting_id) REFERENCES meetings(id)
        )
    """)

    conn.commit()
    conn.close()
    print("[DB] Database initialized")

def save_meeting(title: str, transcript: str, decisions: list, summary: list) -> int:
    """Save meeting metadata, return meeting_id."""
    conn = get_connection()
    c = conn.cursor()
    c.execute("""
        INSERT INTO meetings (title, transcript, decisions, summary, processed_at)
        VALUES (?, ?, ?, ?, ?)
    """, (
        title,
        transcript,
        json.dumps(decisions),
        json.dumps(summary),
        datetime.now().isoformat()
    ))
    meeting_id = c.lastrowid
    conn.commit()
    conn.close()
    return meeting_id


def save_tasks(meeting_id: int, assigned_tasks: list):
    conn = get_connection()
    c = conn.cursor()

    for task in assigned_tasks:
        c.execute("""
            INSERT INTO tasks (
                task_id, meeting_id, action, assignee, assignment_reason,
                deadline_date, deadline_text, priority, context,
                confidence, status, created_at,
                blocks_task_id, blocked_by_task_id, is_blocked
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            task.get("task_id", ""),
            meeting_id,
            task.get("action", ""),
            task.get("assignee", ""),
            task.get("assignment_reason", ""),
            task.get("deadline_date"),
            task.get("deadline_text", ""),
            task.get("priority", "medium"),
            task.get("context", ""),
            task.get("confidence", 0.0),
            "pending",
            datetime.now().isoformat(),
            task.get("blocks_task_id"),
            task.get("blocked_by_task_id"),
            1 if task.get("blocked_by_task_id") else 0
        ))

    conn.commit()
    conn.close()
    print(f"[DB] Saved {len(assigned_tasks)} tasks for meeting {meeting_id}")


def get_all_tasks() -> list:
    conn = get_connection()
    c = conn.cursor()
    c.execute("""
        SELECT t.*, m.title as meeting_title
        FROM tasks t
        LEFT JOIN meetings m ON t.meeting_id = m.id
        ORDER BY t.created_at DESC
    """)
    rows = [dict(row) for row in c.fetchall()]
    conn.close()
    return rows


def get_pending_tasks() -> list:
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM tasks WHERE status = 'pending'")
    rows = [dict(row) for row in c.fetchall()]
    conn.close()
    return rows


def mark_task_complete(task_db_id: int):
    conn = get_connection()
    c = conn.cursor()

    c.execute("SELECT task_id, meeting_id FROM tasks WHERE id = ?",
              (task_db_id,))
    row = c.fetchone()

    c.execute("""
        UPDATE tasks SET status = 'completed', completed_at = ?
        WHERE id = ?
    """, (datetime.now().isoformat(), task_db_id))

    # unblock any tasks waiting on this one
    if row:
        c.execute("""
            UPDATE tasks
            SET is_blocked = 0
            WHERE blocked_by_task_id = ?
            AND meeting_id = ?
        """, (row["task_id"], row["meeting_id"]))
        unblocked = c.rowcount
        if unblocked:
            print(f"[DB] Unblocked {unblocked} task(s) "
                  f"waiting on {row['task_id']}")

    conn.commit()
    conn.close()


def update_trello_id(task_db_id: int, trello_card_id: str):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE tasks SET trello_card_id = ? WHERE id = ?",
              (trello_card_id, task_db_id))
    conn.commit()
    conn.close()


def set_nudge_sent(task_db_id: int):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE tasks SET nudge_sent = 1 WHERE id = ?", (task_db_id,))
    conn.commit()
    conn.close()


def set_escalated(task_db_id: int):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE tasks SET escalated = 1, status = 'escalated' WHERE id = ?",
              (task_db_id,))
    conn.commit()
    conn.close()


def reset_database():
    """Wipe all data — useful for demo resets."""
    conn = get_connection()
    c = conn.cursor()
    c.execute("DELETE FROM tasks")
    c.execute("DELETE FROM meetings")
    conn.commit()
    conn.close()
    print("[DB] Database reset complete")

def mark_task_in_progress(task_db_id: int):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE tasks SET status = 'in_progress' WHERE id = ?", (task_db_id,))
    conn.commit()
    conn.close()


def get_tasks_for_reminder(days_left: int, simulated_days: int = 0) -> list:
    """Get pending/in_progress tasks with exactly N days left."""
    from datetime import datetime, timedelta
    today = datetime.now() + timedelta(days=simulated_days)
    target_date = (today + timedelta(days=days_left)).strftime("%Y-%m-%d")

    conn = get_connection()
    c = conn.cursor()
    c.execute("""
        SELECT * FROM tasks
        WHERE status IN ('pending', 'in_progress')
        AND deadline_date = ?
        AND nudge_sent = 0
    """, (target_date,))
    rows = [dict(row) for row in c.fetchall()]
    conn.close()
    return rows

def mark_task_rejected(task_db_id: int):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE tasks SET status = 'rejected' WHERE id = ?", (task_db_id,))
    conn.commit()
    conn.close()


def reassign_task(task_db_id: int, new_assignee: str):
    conn = get_connection()
    c = conn.cursor()
    c.execute("""
        UPDATE tasks
        SET assignee = ?,
            assignment_reason = 'Manually reassigned by manager'
        WHERE id = ?
    """, (new_assignee, task_db_id))
    conn.commit()
    conn.close()

def get_tasks_with_dependencies(meeting_id: int) -> list:
    """
    Returns tasks with resolved dependency info —
    replaces task_id strings with actual task actions for display.
    """
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM tasks WHERE meeting_id = ?", (meeting_id,))
    rows = [dict(row) for row in c.fetchall()]
    conn.close()

    # build task_id → action map for this meeting
    id_to_action = {t["task_id"]: t["action"] for t in rows}

    for t in rows:
        if t.get("blocked_by_task_id"):
            blocker_action = id_to_action.get(t["blocked_by_task_id"], "unknown task")
            t["blocked_by_action"] = blocker_action
        else:
            t["blocked_by_action"] = None

        if t.get("blocks_task_id"):
            blocks_action = id_to_action.get(t["blocks_task_id"], "unknown task")
            t["blocks_action"] = blocks_action
        else:
            t["blocks_action"] = None

    return rows


def unblock_dependents(completed_task_id: str, meeting_id: int):
    """
    When a blocker task is completed, unblock all tasks waiting on it.
    """
    conn = get_connection()
    c = conn.cursor()
    c.execute("""
        UPDATE tasks
        SET is_blocked = 0
        WHERE blocked_by_task_id = ?
        AND meeting_id = ?
    """, (completed_task_id, meeting_id))
    affected = c.rowcount
    conn.commit()
    conn.close()
    if affected:
        print(f"[DB] Unblocked {affected} task(s) that were waiting on {completed_task_id}")
    return affected

if __name__ == "__main__":
    init_db()
    print("[DB] All tables ready")