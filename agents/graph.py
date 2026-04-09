import json
import os
from datetime import datetime, timedelta
from typing import TypedDict, Annotated
import operator

from langgraph.graph import StateGraph, END
from langchain_groq import ChatGroq
from dotenv import load_dotenv

from agents.prompts import EXTRACTION_PROMPT, ASSIGNMENT_PROMPT
from agents.tools import (
    create_trello_card, check_trello_card_status,
    slack_assignment, slack_nudge, slack_escalate
)
from db.state_store import (
    init_db, save_meeting, save_tasks,
    get_pending_tasks, mark_task_complete
)

load_dotenv()

llm = ChatGroq(
    api_key=os.getenv("GROQ_API_KEY"),
    model="llama-3.3-70b-versatile",
    temperature=0.1
)


# ─────────────────────────────────────────
# SHARED STATE
# Every node reads and writes this object
# ─────────────────────────────────────────

class GraphState(TypedDict):
    transcript: str
    roster: dict
    meeting_title: str
    decisions: list
    summary: list
    raw_tasks: list
    assigned_tasks: list
    meeting_id: int
    saved_tasks: list          # tasks from DB after saving
    executed_tasks: list       # tasks after Trello+Slack
    simulated_days: int        # for escalation demo
    logs: Annotated[list, operator.add]   # audit log — auto-appends


# ─────────────────────────────────────────
# HELPER
# ─────────────────────────────────────────

def clean_json(raw: str) -> str:
    if raw.startswith("```"):
        lines = raw.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        raw = "\n".join(lines)
    return raw.strip()


def load_roster() -> dict:
    with open("data/team_roster.json", "r") as f:
        return json.load(f)


# ─────────────────────────────────────────
# NODE 1 — extract_node
# ─────────────────────────────────────────

def extract_node(state: GraphState) -> dict:
    logs = ["\n>> [Extract Node] Reading transcript..."]

    prompt = EXTRACTION_PROMPT.replace("{transcript}", state["transcript"])
    response = llm.invoke(prompt)
    raw = clean_json(response.content)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as e:
        logs.append(f">> [Extract Node] JSON error: {e}")
        result = {"meeting_title": "Unknown", "decisions": [],
                  "raw_tasks": [], "summary": []}

    raw_tasks = result.get("raw_tasks", [])
    logs.append(f">> [Extract Node] Found {len(raw_tasks)} tasks, "
                f"{len(result.get('decisions', []))} decisions")

    for t in raw_tasks:
        logs.append(f"   - {t['action']} "
                    f"(mentioned: {t.get('mentioned_owner','none')}, "
                    f"due: {t.get('deadline_date','?')})")

    return {
        "meeting_title": result.get("meeting_title", "Untitled"),
        "decisions": result.get("decisions", []),
        "summary": result.get("summary", []),
        "raw_tasks": raw_tasks,
        "logs": logs
    }


# ─────────────────────────────────────────
# NODE 2 — assign_node
# ─────────────────────────────────────────

def assign_node(state: GraphState) -> dict:
    logs = ["\n>> [Assign Node] Analyzing team workload and assigning tasks..."]

    roster = load_roster()
    prompt = ASSIGNMENT_PROMPT.format(
        team_roster=json.dumps(roster["team"], indent=2),
        raw_tasks=json.dumps(state["raw_tasks"], indent=2)
    )

    response = llm.invoke(prompt)
    raw = clean_json(response.content)

    try:
        assigned = json.loads(raw)
    except json.JSONDecodeError as e:
        logs.append(f">> [Assign Node] JSON error: {e}")
        assigned = []

    logs.append(f">> [Assign Node] Assigned {len(assigned)} tasks")
    for t in assigned:
        logs.append(f"   - [{t.get('priority','?').upper()}] "
                    f"{t['action']} → {t['assignee']} "
                    f"| Reason: {t.get('assignment_reason','')}")

    return {
        "assigned_tasks": assigned,
        "roster": roster,
        "logs": logs
    }


# ─────────────────────────────────────────
# NODE 3 — save_node
# ─────────────────────────────────────────

def save_node(state: GraphState) -> dict:
    logs = ["\n>> [Save Node] Writing to database..."]

    init_db()

    meeting_id = save_meeting(
        title=state["meeting_title"],
        transcript=state["transcript"],
        decisions=state["decisions"],
        summary=state["summary"]
    )

    save_tasks(meeting_id, state["assigned_tasks"])

    saved = get_pending_tasks()
    # only tasks from this meeting
    saved = [t for t in saved if t["meeting_id"] == meeting_id]

    logs.append(f">> [Save Node] Meeting ID {meeting_id} saved")
    logs.append(f">> [Save Node] {len(saved)} tasks stored in SQLite")

    return {
        "meeting_id": meeting_id,
        "saved_tasks": saved,
        "logs": logs
    }


# ─────────────────────────────────────────
# NODE 4 — execute_node
# ─────────────────────────────────────────

def execute_node(state: GraphState) -> dict:
    logs = ["\n>> [Escalate Node] Checking for overdue tasks..."]

    from agents.email_agent import send_escalation_email

    sim_days   = state.get("simulated_days", 0)
    today      = datetime.now() + timedelta(days=sim_days)
    manager_email = os.getenv("SENDER_EMAIL")
    pending    = get_pending_tasks()
    escalated  = 0
    skipped    = 0

    for task in pending:
        if not task.get("deadline_date") or task.get("escalated"):
            continue

        # skip blocked tasks — escalate the blocker instead
        if task.get("is_blocked"):
            logs.append(f"   - SKIPPED (blocked): {task['action']} "
                        f"waiting on task {task.get('blocked_by_task_id')}")
            skipped += 1
            continue

        deadline     = datetime.strptime(task["deadline_date"], "%Y-%m-%d")
        days_until   = (deadline - today).days

        if days_until < 0:
            days_overdue = abs(days_until)

            slack_escalate(
                assignee=task["assignee"],
                action=task["action"],
                deadline_date=task["deadline_date"],
                days_overdue=days_overdue,
                context=task.get("context", ""),
                task_db_id=task["id"]
            )

            send_escalation_email(
                task_db_id=task["id"],
                assignee=task["assignee"],
                action=task["action"],
                deadline_date=task["deadline_date"],
                days_overdue=days_overdue,
                context=task.get("context", ""),
                manager_email=manager_email
            )

            logs.append(f"   - ESCALATED: {task['action']} "
                        f"({task['assignee']}, {days_overdue}d overdue)")
            escalated += 1

    logs.append(f">> [Escalate Node] {escalated} escalated, "
                f"{skipped} skipped (blocked)")
    return {"logs": logs}

# ─────────────────────────────────────────
# NODE 5 — monitor_node
# Checks Trello status + decides routing
# ─────────────────────────────────────────

def monitor_node(state: GraphState) -> dict:
    logs = ["\n>> [Monitor Node] Checking task statuses..."]

    sim_days = state.get("simulated_days", 0)
    today = datetime.now() + timedelta(days=sim_days)

    if sim_days > 0:
        logs.append(f">> [Monitor Node] Simulated date: {today.strftime('%Y-%m-%d')} (+{sim_days} days)")

    pending = get_pending_tasks()
    logs.append(f">> [Monitor Node] {len(pending)} pending tasks found")

    for task in pending:
        # Check if Trello card moved to Done
        if task.get("trello_card_id"):
            trello_status = check_trello_card_status(task["trello_card_id"])
            if trello_status == "completed":
                mark_task_complete(task["id"])
                logs.append(f"   - COMPLETED (via Trello): {task['action']}")
                continue

        if not task.get("deadline_date"):
            continue

        deadline = datetime.strptime(task["deadline_date"], "%Y-%m-%d")
        days_until = (deadline - today).days
        created = datetime.fromisoformat(task["created_at"])
        total_days = max((deadline - created).days, 1)
        pct_elapsed = 1 - (days_until / total_days)

        logs.append(f"   - {task['action']} → {task['assignee']} | "
                    f"{days_until}d left | {int(pct_elapsed*100)}% elapsed")

    return {"logs": logs}


# ─────────────────────────────────────────
# NODE 6 — nudge_node
# ─────────────────────────────────────────

def nudge_node(state: GraphState) -> dict:
    logs = ["\n>> [Nudge Node] Sending 2-day reminders..."]

    from agents.email_agent import send_reminder_email

    sim_days = state.get("simulated_days", 0)
    from db.state_store import get_tasks_for_reminder
    tasks = get_tasks_for_reminder(days_left=2, simulated_days=sim_days)

    for task in tasks:
        slack_nudge(
            assignee=task["assignee"],
            action=task["action"],
            deadline_date=task["deadline_date"],
            days_left=2,
            task_db_id=task["id"]
        )

        send_reminder_email(
            task_db_id=task["id"],
            assignee=task["assignee"],
            action=task["action"],
            deadline_date=task["deadline_date"],
            days_left=2
        )

        logs.append(f"   - Reminded {task['assignee']}: {task['action']}")

    logs.append(f">> [Nudge Node] {len(tasks)} reminders sent")
    return {"logs": logs}

# ─────────────────────────────────────────
# NODE 7 — escalate_node
# ─────────────────────────────────────────

def escalate_node(state: GraphState) -> dict:
    logs = ["\n>> [Escalate Node] Checking for overdue tasks..."]

    from agents.email_agent import send_escalation_email

    sim_days = state.get("simulated_days", 0)
    today = datetime.now() + timedelta(days=sim_days)

    manager_email = os.getenv("SENDER_EMAIL")  # escalate to sender/manager
    pending = get_pending_tasks()
    escalated = 0

    for task in pending:
        if not task.get("deadline_date") or task.get("escalated"):
            continue

        deadline = datetime.strptime(task["deadline_date"], "%Y-%m-%d")
        days_until = (deadline - today).days

        if days_until < 0:
            days_overdue = abs(days_until)

            slack_escalate(
                assignee=task["assignee"],
                action=task["action"],
                deadline_date=task["deadline_date"],
                days_overdue=days_overdue,
                context=task.get("context", ""),
                task_db_id=task["id"]
            )

            send_escalation_email(
                task_db_id=task["id"],
                assignee=task["assignee"],
                action=task["action"],
                deadline_date=task["deadline_date"],
                days_overdue=days_overdue,
                context=task.get("context", ""),
                manager_email=manager_email
            )

            logs.append(f"   - ESCALATED: {task['action']} "
                        f"({task['assignee']}, {days_overdue}d overdue)")
            escalated += 1

    logs.append(f">> [Escalate Node] {escalated} tasks escalated")
    return {"logs": logs}


# ─────────────────────────────────────────
# CONDITIONAL EDGE
# Decides what happens after monitor_node
# ─────────────────────────────────────────

def route_after_monitor(state: GraphState) -> str:
    sim_days = state.get("simulated_days", 0)
    today = datetime.now() + timedelta(days=sim_days)

    pending = get_pending_tasks()

    for task in pending:
        if not task.get("deadline_date"):
            continue

        deadline = datetime.strptime(task["deadline_date"], "%Y-%m-%d")
        days_until = (deadline - today).days
        created = datetime.fromisoformat(task["created_at"])
        total_days = max((deadline - created).days, 1)
        pct_elapsed = 1 - (days_until / total_days)

        # Any overdue task → escalate first
        if days_until < 0 and not task.get("escalated"):
            return "escalate"

        # Any task at 70%+ elapsed → nudge
        if pct_elapsed >= 0.7 and not task.get("nudge_sent") and days_until >= 0:
            return "nudge"

    return "end"


# ─────────────────────────────────────────
# BUILD THE GRAPH
# ─────────────────────────────────────────

def build_graph():
    g = StateGraph(GraphState)

    # Register all nodes
    g.add_node("extract_node",  extract_node)
    g.add_node("assign_node",   assign_node)
    g.add_node("save_node",     save_node)
    g.add_node("execute_node",  execute_node)
    g.add_node("monitor_node",  monitor_node)
    g.add_node("nudge_node",    nudge_node)
    g.add_node("escalate_node", escalate_node)

    # Linear edges
    g.set_entry_point("extract_node")
    g.add_edge("extract_node",  "assign_node")
    g.add_edge("assign_node",   "save_node")
    g.add_edge("save_node",     "execute_node")
    g.add_edge("execute_node",  "monitor_node")

    # Conditional edge — the intelligence
    g.add_conditional_edges(
        "monitor_node",
        route_after_monitor,
        {
            "nudge":    "nudge_node",
            "escalate": "escalate_node",
            "end":      END
        }
    )

    # Both nudge and escalate go to END after running
    g.add_edge("nudge_node",    END)
    g.add_edge("escalate_node", END)

    return g.compile()


# ─────────────────────────────────────────
# PUBLIC RUNNER FUNCTIONS
# ─────────────────────────────────────────

def run_meeting_pipeline(transcript: str, simulated_days: int = 0) -> GraphState:
    """Full pipeline: extract → assign → save → execute → monitor → route."""
    graph = build_graph()

    initial_state = GraphState(
        transcript=transcript,
        roster={},
        meeting_title="",
        decisions=[],
        summary=[],
        raw_tasks=[],
        assigned_tasks=[],
        meeting_id=0,
        saved_tasks=[],
        executed_tasks=[],
        simulated_days=simulated_days,
        logs=[]
    )

    final_state = graph.invoke(initial_state)
    return final_state


def run_escalation_only(simulated_days: int = 0) -> GraphState:
    """Run only monitor + escalation on existing DB tasks. Used by the time simulator."""
    graph = build_graph()

    # We need a dummy transcript to satisfy the graph entry
    # but monitor_node works purely from the DB
    with open("transcripts/meeting1.txt", "r") as f:
        transcript = f.read()

    state = GraphState(
        transcript=transcript,
        roster={},
        meeting_title="",
        decisions=[],
        summary=[],
        raw_tasks=[],
        assigned_tasks=[],
        meeting_id=0,
        saved_tasks=[],
        executed_tasks=[],
        simulated_days=simulated_days,
        logs=[]
    )

    # Only run the monitoring subgraph
    monitor_graph = StateGraph(GraphState)
    monitor_graph.add_node("monitor_node",  monitor_node)
    monitor_graph.add_node("nudge_node",    nudge_node)
    monitor_graph.add_node("escalate_node", escalate_node)
    monitor_graph.set_entry_point("monitor_node")
    monitor_graph.add_conditional_edges(
        "monitor_node",
        route_after_monitor,
        {"nudge": "nudge_node", "escalate": "escalate_node", "end": END}
    )
    monitor_graph.add_edge("nudge_node",    END)
    monitor_graph.add_edge("escalate_node", END)

    compiled = monitor_graph.compile()
    return compiled.invoke(state)