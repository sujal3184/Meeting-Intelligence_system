import os
import json
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from dotenv import load_dotenv

load_dotenv()

SENDER_EMAIL    = os.getenv("SENDER_EMAIL")
SENDER_PASSWORD = os.getenv("SENDER_APP_PASSWORD")
WEBHOOK_BASE    = os.getenv("WEBHOOK_BASE_URL", "http://localhost:8000")
TEAM_EMAILS     = json.loads(os.getenv("TEAM_EMAILS", "{}"))


def get_email(assignee: str) -> str | None:
    return TEAM_EMAILS.get(assignee)


def send_email(to_email: str, subject: str, html_body: str) -> bool:
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = f"Meeting Intelligence <{SENDER_EMAIL}>"
        msg["To"]      = to_email

        msg.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            server.sendmail(SENDER_EMAIL, to_email, msg.as_string())

        print(f"  [Email] Sent to {to_email}")
        return True

    except Exception as e:
        print(f"  [Email] ERROR sending to {to_email}: {e}")
        return False


# ─────────────────────────────────────────
# EMAIL TEMPLATES
# ─────────────────────────────────────────

def send_assignment_email(task_db_id: int, assignee: str, action: str,
                           deadline_text: str, deadline_date: str,
                           reason: str, context: str, priority: str):
    to_email = get_email(assignee)
    if not to_email:
        print(f"  [Email] No email found for {assignee}, skipping")
        return

    priority_color = {"high": "#E24B4A", "medium": "#BA7517", "low": "#639922"}.get(
        priority.lower(), "#378ADD"
    )

    wip_url  = f"{WEBHOOK_BASE}/mark/{task_db_id}/in_progress"
    done_url = f"{WEBHOOK_BASE}/mark/{task_db_id}/done"

    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
      <div style="background: #f8f8f8; padding: 24px; border-radius: 12px;">

        <h2 style="color: #1a1a1a; margin-bottom: 4px;">New Task Assigned to You</h2>
        <p style="color: #666; font-size: 14px;">From your recent meeting — auto-assigned by Meeting Intelligence</p>

        <div style="background: white; border-radius: 8px; padding: 20px; margin: 16px 0;
                    border-left: 4px solid {priority_color};">
          <h3 style="margin: 0 0 12px; color: #1a1a1a;">{action}</h3>
          <table style="width: 100%; font-size: 14px; color: #444;">
            <tr>
              <td style="padding: 4px 0; color: #888; width: 120px;">Assigned to</td>
              <td><strong>{assignee}</strong></td>
            </tr>
            <tr>
              <td style="padding: 4px 0; color: #888;">Deadline</td>
              <td><strong>{deadline_text} ({deadline_date or 'TBD'})</strong></td>
            </tr>
            <tr>
              <td style="padding: 4px 0; color: #888;">Priority</td>
              <td><strong style="color: {priority_color};">{priority.upper()}</strong></td>
            </tr>
            <tr>
              <td style="padding: 4px 0; color: #888;">Why you</td>
              <td style="color: #555;">{reason}</td>
            </tr>
          </table>
          <p style="margin: 12px 0 0; font-size: 13px; color: #666;
                    background: #f8f8f8; padding: 10px; border-radius: 6px;">
            <strong>Context:</strong> {context}
          </p>
        </div>

        <p style="font-size: 14px; color: #444; margin-bottom: 16px;">
          Update your task status with one click:
        </p>

        <div style="display: flex; gap: 12px;">
          <a href="{wip_url}"
             style="background: #378ADD; color: white; padding: 12px 24px;
                    border-radius: 8px; text-decoration: none; font-size: 14px;
                    font-weight: bold; display: inline-block;">
            Mark as In Progress
          </a>
          <a href="{done_url}"
             style="background: #639922; color: white; padding: 12px 24px;
                    border-radius: 8px; text-decoration: none; font-size: 14px;
                    font-weight: bold; display: inline-block; margin-left: 12px;">
            Mark as Done
          </a>
        </div>

        <p style="margin-top: 24px; font-size: 12px; color: #999;">
          Sent automatically by Meeting Intelligence Agent
        </p>
      </div>
    </div>
    """

    send_email(to_email, f"[Task Assigned] {action}", html)


def send_reminder_email(task_db_id: int, assignee: str, action: str,
                         deadline_date: str, days_left: int):
    to_email = get_email(assignee)
    if not to_email:
        return

    done_url = f"{WEBHOOK_BASE}/mark/{task_db_id}/done"

    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
      <div style="background: #fff8e6; padding: 24px; border-radius: 12px;
                  border: 1px solid #f0c040;">

        <h2 style="color: #854F0B;">Deadline Reminder — {days_left} Day(s) Left</h2>

        <div style="background: white; border-radius: 8px; padding: 20px; margin: 16px 0;">
          <h3 style="margin: 0 0 8px; color: #1a1a1a;">{action}</h3>
          <p style="color: #666; margin: 0;">
            Due: <strong>{deadline_date}</strong> — only <strong>{days_left} day(s)</strong> remaining
          </p>
        </div>

        <p style="font-size: 14px; color: #444;">
          If you've completed this task, mark it done:
        </p>

        <a href="{done_url}"
           style="background: #639922; color: white; padding: 12px 24px;
                  border-radius: 8px; text-decoration: none; font-size: 14px;
                  font-weight: bold; display: inline-block;">
          Mark as Done
        </a>

        <p style="margin-top: 24px; font-size: 12px; color: #999;">
          Sent automatically by Meeting Intelligence Agent
        </p>
      </div>
    </div>
    """

    send_email(to_email, f"[Reminder] '{action}' due in {days_left} day(s)", html)


def send_escalation_email(task_db_id: int, assignee: str, action: str,
                           deadline_date: str, days_overdue: int,
                           context: str, manager_email: str):
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
      <div style="background: #fff0f0; padding: 24px; border-radius: 12px;
                  border: 1px solid #E24B4A;">

        <h2 style="color: #A32D2D;">Escalation — Overdue Task</h2>
        <p style="color: #666; font-size: 14px;">This task has passed its deadline without completion.</p>

        <div style="background: white; border-radius: 8px; padding: 20px; margin: 16px 0;">
          <table style="width: 100%; font-size: 14px; color: #444;">
            <tr>
              <td style="padding: 6px 0; color: #888; width: 120px;">Task</td>
              <td><strong>{action}</strong></td>
            </tr>
            <tr>
              <td style="padding: 6px 0; color: #888;">Assignee</td>
              <td><strong>{assignee}</strong></td>
            </tr>
            <tr>
              <td style="padding: 6px 0; color: #888;">Was due</td>
              <td><strong>{deadline_date}</strong></td>
            </tr>
            <tr>
              <td style="padding: 6px 0; color: #888;">Overdue by</td>
              <td><strong style="color: #E24B4A;">{days_overdue} day(s)</strong></td>
            </tr>
            <tr>
              <td style="padding: 6px 0; color: #888;">Context</td>
              <td style="color: #555;">{context}</td>
            </tr>
          </table>
        </div>

        <p style="font-size: 14px; color: #A32D2D; font-weight: bold;">
          Action required — please follow up with {assignee} directly.
        </p>

        <p style="margin-top: 24px; font-size: 12px; color: #999;">
          Sent automatically by Meeting Intelligence Agent
        </p>
      </div>
    </div>
    """

    send_email(manager_email, f"[ESCALATION] {assignee} missed deadline: {action}", html)