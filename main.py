import os
import json
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
from dotenv import load_dotenv

from db.state_store import (
    init_db, get_all_tasks, mark_task_complete,
    mark_task_in_progress, reset_database
)
from agents.tools import update_trello_card_status
from agents.graph import run_escalation_only

load_dotenv()
init_db()

app = FastAPI(title="Meeting Intelligence API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

pipeline_logs = []
pipeline_running = False


# ─────────────────────────────────────────
# SERVE DASHBOARD
# ─────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def dashboard():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()


# ─────────────────────────────────────────
# PIPELINE API
# ─────────────────────────────────────────

@app.post("/api/extract")
async def extract_only(request: Request):
    """Phase 1 — extract and assign tasks but DO NOT execute yet. HITL gate."""
    global pipeline_logs
    pipeline_logs = []

    body = await request.json()
    transcript = body.get("transcript", "").strip()
    if not transcript:
        return JSONResponse({"error": "No transcript provided"}, status_code=400)

    def log(msg):
        pipeline_logs.append(msg)

    from agents.extraction_agent import process_meeting
    from db.state_store import save_meeting, save_tasks, get_tasks_with_dependencies

    result = process_meeting(transcript, log_callback=log)

    meeting_id = save_meeting(
        title=result.get("meeting_title", "Untitled"),
        transcript=transcript,
        decisions=result.get("decisions", []),
        summary=result.get("summary", [])
    )

    assigned = result.get("assigned_tasks", [])
    if assigned:
        save_tasks(meeting_id, assigned)

    new_tasks = get_tasks_with_dependencies(meeting_id)

    return JSONResponse({
        "meeting_id": meeting_id,
        "meeting_title": result.get("meeting_title", "Untitled"),
        "decisions": result.get("decisions", []),
        "summary": result.get("summary", []),
        "tasks": new_tasks,
        "logs": pipeline_logs
    })


@app.post("/api/execute/{meeting_id}")
def execute_meeting(meeting_id: int):
    """Phase 2 — user approved. Now fire Trello + Slack + Email."""
    global pipeline_logs, pipeline_running
    pipeline_running = True

    from agents.tools import create_trello_card, slack_assignment
    from agents.email_agent import send_assignment_email
    from db.state_store import get_all_tasks

    all_tasks = get_all_tasks()
    new_tasks = [t for t in all_tasks if t["meeting_id"] == meeting_id]

    executed = 0
    for task in new_tasks:
        log_msg = f">> [Execute] {task['action']} → {task['assignee']}"
        pipeline_logs.append(log_msg)

        create_trello_card(
            task_db_id=task["id"],
            action=task["action"],
            assignee=task["assignee"],
            deadline_date=task.get("deadline_date"),
            context=task.get("context", ""),
            priority=task.get("priority", "medium")
        )

        slack_assignment(
            assignee=task["assignee"],
            action=task["action"],
            deadline_text=task.get("deadline_text", ""),
            reason=task.get("assignment_reason", "Best skill match"),
            priority=task.get("priority", "medium")
        )

        send_assignment_email(
            task_db_id=task["id"],
            assignee=task["assignee"],
            action=task["action"],
            deadline_text=task.get("deadline_text", ""),
            deadline_date=task.get("deadline_date", ""),
            reason=task.get("assignment_reason", "Best skill match"),
            context=task.get("context", ""),
            priority=task.get("priority", "medium")
        )

        executed += 1

    pipeline_logs.append(f">> [Execute] Done — {executed} tasks sent to Trello + Slack + Email")
    pipeline_running = False

    return JSONResponse({"executed": executed, "logs": pipeline_logs})


@app.post("/api/simulate")
async def simulate_days(request: Request):
    """Run escalation check with simulated days."""
    global pipeline_logs
    pipeline_logs = []

    body = await request.json()
    days = int(body.get("days", 3))

    state = run_escalation_only(simulated_days=days)

    return JSONResponse({
        "simulated_days": days,
        "logs": state.get("logs", [])
    })


@app.get("/api/tasks")
def get_tasks():
    tasks = get_all_tasks()
    return JSONResponse({"tasks": tasks})


@app.get("/api/logs")
def get_logs():
    return JSONResponse({"logs": pipeline_logs})


@app.post("/api/reset")
def reset():
    from agents.tools import delete_all_trello_cards

    pipeline_logs.clear()
    trello_deleted = delete_all_trello_cards()
    reset_database()

    msg = f"Reset complete — {trello_deleted} Trello cards deleted, database cleared"
    return JSONResponse({"status": msg, "trello_deleted": trello_deleted})


# ─────────────────────────────────────────
# WEBHOOK — email button clicks
# ─────────────────────────────────────────

@app.get("/mark/{task_id}/{status}")
def mark_task(task_id: int, status: str):
    from db.state_store import get_connection

    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
    task = c.fetchone()
    conn.close()

    if not task:
        return HTMLResponse("Task not found", status_code=404)

    task = dict(task)

    def blocked_response(blocker_action: str, requested: str):
        action_word = "complete" if requested == "done" else "start"
        return HTMLResponse(content=f"""
        <html><body style="font-family:Arial,sans-serif;display:flex;
                     align-items:center;justify-content:center;
                     height:100vh;margin:0;background:#fffbeb">
          <div style="text-align:center;padding:40px 48px;background:white;
                      border-radius:16px;max-width:420px;
                      box-shadow:0 4px 24px rgba(0,0,0,0.08)">
            <div style="font-size:52px;margin-bottom:16px">🔒</div>
            <h2 style="color:#d97706;margin:0 0 10px;font-size:20px">
              Cannot {action_word} this task yet
            </h2>
            <div style="background:#fef9c3;border:1px solid #fde047;
                        border-radius:10px;padding:14px 16px;margin:16px 0;text-align:left">
              <div style="font-size:12px;color:#854d0e;font-weight:600;margin-bottom:4px">Blocked by</div>
              <div style="font-size:14px;color:#78350f;font-weight:500">{blocker_action}</div>
            </div>
            <p style="color:#666;font-size:13px;line-height:1.6;margin:0">
              This task depends on the above task being completed first.
            </p>
            <div style="margin-top:20px;padding-top:20px;border-top:1px solid #f0f0f0;font-size:12px;color:#999">
              Meeting Intelligence Agent
            </div>
          </div>
        </body></html>""")

    def get_blocker_action(task: dict):
        if not task.get("is_blocked") or not task.get("blocked_by_task_id"):
            return None
        conn2 = get_connection()
        c2 = conn2.cursor()
        c2.execute("SELECT action, status FROM tasks WHERE task_id = ? AND meeting_id = ?",
                   (task["blocked_by_task_id"], task["meeting_id"]))
        blocker = c2.fetchone()
        conn2.close()
        if blocker:
            blocker = dict(blocker)
            if blocker["status"] != "completed":
                return blocker["action"]
        return None

    if status == "in_progress":
        blocker = get_blocker_action(task)
        if blocker:
            return blocked_response(blocker, "in_progress")
        mark_task_in_progress(task_id)
        update_trello_card_status(task_id, "In Progress")
        return HTMLResponse(content=f"""
        <html><body style="font-family:Arial,sans-serif;display:flex;align-items:center;
                     justify-content:center;height:100vh;margin:0;background:#f0f4ff">
          <div style="text-align:center;padding:40px 48px;background:white;
                      border-radius:16px;max-width:380px;
                      box-shadow:0 4px 24px rgba(0,0,0,0.08)">
            <div style="font-size:52px;margin-bottom:16px">⚡</div>
            <h2 style="color:#2563eb;margin:0 0 8px">Marked as In Progress!</h2>
            <p style="color:#555;font-size:13px;margin:0">
              <strong>{task['action']}</strong><br><br>
              Trello updated. Your team has been notified.
            </p>
            <div style="margin-top:20px;padding-top:20px;border-top:1px solid #f0f0f0;font-size:12px;color:#999">
              Meeting Intelligence Agent
            </div>
          </div>
        </body></html>""")

    elif status == "done":
        blocker = get_blocker_action(task)
        if blocker:
            return blocked_response(blocker, "done")
        mark_task_complete(task_id)
        update_trello_card_status(task_id, "Done")
        return HTMLResponse(content=f"""
        <html><body style="font-family:Arial,sans-serif;display:flex;align-items:center;
                     justify-content:center;height:100vh;margin:0;background:#f0fff4">
          <div style="text-align:center;padding:40px 48px;background:white;
                      border-radius:16px;max-width:380px;
                      box-shadow:0 4px 24px rgba(0,0,0,0.08)">
            <div style="font-size:52px;margin-bottom:16px">✅</div>
            <h2 style="color:#16a34a;margin:0 0 8px">Task Completed!</h2>
            <p style="color:#555;font-size:13px;margin:0">
              <strong>{task['action']}</strong><br><br>
              Trello updated. Any blocked tasks are now unblocked.
            </p>
            <div style="margin-top:20px;padding-top:20px;border-top:1px solid #f0f0f0;font-size:12px;color:#999">
              Meeting Intelligence Agent
            </div>
          </div>
        </body></html>""")

    return HTMLResponse("Unknown status", status_code=400)


@app.post("/api/task/{task_id}/complete")
def complete_task_api(task_id: int):
    from db.state_store import get_connection

    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
    task = c.fetchone()
    conn.close()

    if not task:
        return JSONResponse({"error": "Task not found"}, status_code=404)

    task = dict(task)

    if task.get("is_blocked"):
        conn2 = get_connection()
        c2 = conn2.cursor()
        c2.execute("SELECT status FROM tasks WHERE task_id = ? AND meeting_id = ?",
                   (task["blocked_by_task_id"], task["meeting_id"]))
        blocker = c2.fetchone()
        conn2.close()

        if blocker and dict(blocker)["status"] != "completed":
            return JSONResponse({"error": "blocked",
                                  "message": "This task is blocked. Complete the blocker first."},
                                 status_code=400)

    mark_task_complete(task_id)
    update_trello_card_status(task_id, "Done")
    return JSONResponse({"status": "completed", "task_id": task_id})


@app.post("/api/task/{task_id}/reject")
def reject_task(task_id: int):
    from db.state_store import mark_task_rejected
    mark_task_rejected(task_id)
    pipeline_logs.append(f">> [HITL] Task {task_id} rejected by manager")
    return JSONResponse({"status": "rejected", "task_id": task_id})


@app.post("/api/task/{task_id}/reassign")
async def reassign_task_endpoint(task_id: int, request: Request):
    from db.state_store import reassign_task
    body = await request.json()
    new_assignee = body.get("assignee", "").strip()
    if not new_assignee:
        return JSONResponse({"error": "No assignee provided"}, status_code=400)
    reassign_task(task_id, new_assignee)
    pipeline_logs.append(f">> [HITL] Task {task_id} reassigned to {new_assignee}")
    return JSONResponse({"status": "reassigned", "task_id": task_id, "new_assignee": new_assignee})


@app.post("/api/execute/tasks/selective")
async def execute_selective(request: Request):
    """Execute only the task IDs passed in — skips rejected ones."""
    global pipeline_logs, pipeline_running
    pipeline_running = True

    from agents.tools import create_trello_card, slack_assignment
    from agents.email_agent import send_assignment_email
    from db.state_store import get_all_tasks

    body = await request.json()
    approved_ids = body.get("task_ids", [])

    all_tasks = get_all_tasks()
    tasks_to_execute = [t for t in all_tasks if t["id"] in approved_ids]

    executed = 0
    for task in tasks_to_execute:
        msg = f">> [Execute] {task['action']} → {task['assignee']}"
        pipeline_logs.append(msg)

        create_trello_card(
            task_db_id=task["id"],
            action=task["action"],
            assignee=task["assignee"],
            deadline_date=task.get("deadline_date"),
            context=task.get("context", ""),
            priority=task.get("priority", "medium")
        )

        slack_assignment(
            assignee=task["assignee"],
            action=task["action"],
            deadline_text=task.get("deadline_text", ""),
            reason=task.get("assignment_reason", "Best skill match"),
            priority=task.get("priority", "medium")
        )

        send_assignment_email(
            task_db_id=task["id"],
            assignee=task["assignee"],
            action=task["action"],
            deadline_text=task.get("deadline_text", ""),
            deadline_date=task.get("deadline_date", ""),
            reason=task.get("assignment_reason", "Best skill match"),
            context=task.get("context", ""),
            priority=task.get("priority", "medium")
        )

        executed += 1

    pipeline_logs.append(
        f">> [Execute] Done — {executed} approved, "
        f"{len(approved_ids) - executed} skipped"
    )
    pipeline_running = False

    return JSONResponse({"executed": executed, "logs": pipeline_logs})


@app.get("/health")
def health():
    return {"status": "running", "timestamp": datetime.now().isoformat()}


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8000))
    print(f"\n Meeting Intelligence Server")
    print(f" Dashboard → http://localhost:{port}")
    print(" Press Ctrl+C to stop\n")
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
