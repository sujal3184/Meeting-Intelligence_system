import os
import requests
from dotenv import load_dotenv
from db.state_store import update_trello_id, set_nudge_sent, set_escalated

load_dotenv()

TRELLO_KEY   = os.getenv("TRELLO_API_KEY")
TRELLO_TOKEN = os.getenv("TRELLO_TOKEN")
TRELLO_BOARD = os.getenv("TRELLO_BOARD_ID")
SLACK_URL    = os.getenv("SLACK_WEBHOOK_URL")
MANAGER_NAME = "Neha"


# ─────────────────────────────────────────
# TRELLO
# ─────────────────────────────────────────

def get_todo_list_id() -> str:
    url = f"https://api.trello.com/1/boards/{TRELLO_BOARD}/lists"
    r = requests.get(url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
    r.raise_for_status()
    for lst in r.json():
        if lst["name"].lower() in ["to do", "todo"]:
            return lst["id"]
    return r.json()[0]["id"]


def create_trello_card(task_db_id: int, action: str, assignee: str,
                       deadline_date: str, context: str, priority: str) -> str | None:
    try:
        list_id = get_todo_list_id()

        desc = (
            f"*Assigned to:* {assignee}\n"
            f"*Priority:* {priority.upper()}\n"
            f"*Deadline:* {deadline_date or 'Not set'}\n\n"
            f"*Context:* {context}\n\n"
            f"_Auto-created by Meeting Intelligence Agent_"
        )

        params = {
            "key": TRELLO_KEY,
            "token": TRELLO_TOKEN,
            "idList": list_id,
            "name": f"[{assignee}] {action}",
            "desc": desc,
        }
        if deadline_date:
            params["due"] = deadline_date

        r = requests.post("https://api.trello.com/1/cards", params=params)
        r.raise_for_status()

        card_id = r.json()["id"]
        update_trello_id(task_db_id, card_id)
        return card_id

    except Exception as e:
        print(f"  [Trello] ERROR: {e}")
        return None


def check_trello_card_status(card_id: str) -> str:
    """Returns 'done', 'in_progress', or 'pending' based on Trello list name."""
    try:
        url = f"https://api.trello.com/1/cards/{card_id}"
        r = requests.get(url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
        r.raise_for_status()
        card = r.json()

        list_url = f"https://api.trello.com/1/lists/{card['idList']}"
        lr = requests.get(list_url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
        lr.raise_for_status()
        list_name = lr.json()["name"].lower()

        if "done" in list_name or "complete" in list_name:
            return "completed"
        elif "progress" in list_name:
            return "in_progress"
        else:
            return "pending"
    except Exception as e:
        print(f"  [Trello] Status check ERROR: {e}")
        return "pending"


# ─────────────────────────────────────────
# SLACK
# ─────────────────────────────────────────

def send_slack(text: str, blocks: list = None):
    payload = {"text": text}
    if blocks:
        payload["blocks"] = blocks
    try:
        r = requests.post(SLACK_URL, json=payload)
        r.raise_for_status()
        return True
    except Exception as e:
        print(f"  [Slack] ERROR: {e}")
        return False


def slack_assignment(assignee: str, action: str,
                     deadline_text: str, reason: str, priority: str):
    emoji = {"high": ":red_circle:", "medium": ":yellow_circle:",
             "low": ":green_circle:"}.get(priority.lower(), ":blue_circle:")

    blocks = [
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": f"{emoji} *New task assigned to {assignee}*"}},
        {"type": "section",
         "fields": [
             {"type": "mrkdwn", "text": f"*Task:*\n{action}"},
             {"type": "mrkdwn", "text": f"*Deadline:*\n{deadline_text or 'Not specified'}"},
         ]},
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": f"_Why you: {reason}_"}},
        {"type": "divider"}
    ]
    send_slack(f"New task for {assignee}: {action}", blocks)


def slack_nudge(assignee: str, action: str,
                deadline_date: str, days_left: int, task_db_id: int):
    blocks = [
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": f":bell: *Reminder for {assignee}*"}},
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": (f"*Task:* {action}\n"
                           f"*Due:* {deadline_date} "
                           f"(*{days_left} day(s) left*)\n\n"
                           f"_Heads up — deadline is approaching!_")}},
        {"type": "divider"}
    ]
    send_slack(f"Reminder: {assignee}, '{action}' is due soon", blocks)
    set_nudge_sent(task_db_id)

def update_trello_card_status(task_db_id: int, list_name: str):
    """Move a Trello card to a different list by name."""
    from db.state_store import get_connection
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT trello_card_id FROM tasks WHERE id = ?", (task_db_id,))
    row = c.fetchone()
    conn.close()

    if not row or not row["trello_card_id"]:
        return

    card_id = row["trello_card_id"]

    # Get all lists on the board
    url = f"https://api.trello.com/1/boards/{TRELLO_BOARD}/lists"
    r = requests.get(url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
    r.raise_for_status()

    target_list_id = None
    for lst in r.json():
        if lst["name"].lower() == list_name.lower():
            target_list_id = lst["id"]
            break

    if not target_list_id:
        print(f"  [Trello] List '{list_name}' not found on board")
        return

    move_url = f"https://api.trello.com/1/cards/{card_id}"
    requests.put(move_url, params={
        "key": TRELLO_KEY,
        "token": TRELLO_TOKEN,
        "idList": target_list_id
    })
    print(f"  [Trello] Card moved to '{list_name}'")


def slack_escalate(assignee: str, action: str, deadline_date: str,
                   days_overdue: int, context: str, task_db_id: int):
    blocks = [
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": ":rotating_light: *ESCALATION — Overdue Task*"}},
        {"type": "section",
         "fields": [
             {"type": "mrkdwn", "text": f"*Task:*\n{action}"},
             {"type": "mrkdwn", "text": f"*Assignee:*\n{assignee}"},
             {"type": "mrkdwn", "text": f"*Was due:*\n{deadline_date}"},
             {"type": "mrkdwn", "text": f"*Overdue by:*\n{days_overdue} day(s)"},
         ]},
        {"type": "section",
         "text": {"type": "mrkdwn",
                  "text": (f"*Context:* {context}\n\n"
                           f"_{MANAGER_NAME}, this needs your attention._")}},
        {"type": "divider"}
    ]
    send_slack(
        f"ESCALATION: {assignee} missed deadline for '{action}'",
        blocks
    )
    set_escalated(task_db_id)

def delete_all_trello_cards():
    """Delete all cards from all lists on the board."""
    try:
        url = f"https://api.trello.com/1/boards/{TRELLO_BOARD}/lists"
        r = requests.get(url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
        r.raise_for_status()
        lists = r.json()

        deleted = 0
        for lst in lists:
            cards_url = f"https://api.trello.com/1/lists/{lst['id']}/cards"
            cards_r = requests.get(cards_url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
            cards_r.raise_for_status()

            for card in cards_r.json():
                del_url = f"https://api.trello.com/1/cards/{card['id']}"
                requests.delete(del_url, params={"key": TRELLO_KEY, "token": TRELLO_TOKEN})
                deleted += 1
                print(f"  [Trello] Deleted card: {card['name']}")

        print(f"  [Trello] Deleted {deleted} cards total")
        return deleted

    except Exception as e:
        print(f"  [Trello] Reset ERROR: {e}")
        return 0