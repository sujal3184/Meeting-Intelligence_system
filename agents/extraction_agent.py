import os
import json
from datetime import datetime, timedelta
from groq import Groq
from dotenv import load_dotenv

load_dotenv()
client = Groq(api_key=os.getenv("GROQ_API_KEY"))
MODEL = "llama-3.3-70b-versatile"


def load_team_roster():
    with open("data/team_roster.json", "r") as f:
        return json.load(f)


def extract_tasks_from_transcript(transcript: str) -> dict:
    """
    Step 1: Pure extraction — what tasks exist, no assignment yet.
    Returns raw tasks with context but no owner assigned.
    """
    today = datetime.now().strftime("%Y-%m-%d")

    prompt = f"""Today's date is {today}.

You are analyzing a meeting transcript to extract tasks and decisions.

OUTPUT ONLY RAW JSON. No explanation, no markdown, no backticks.

Rules:
- Extract every action item mentioned, even vague ones
- If someone volunteers, note it under "mentioned_owner"  
- If someone is reassigned mid-meeting, use the FINAL person mentioned
- Convert vague deadlines to real dates: "by Friday" = next Friday, "tomorrow" = next day, "end of week" = this Friday, "next Monday" = upcoming Monday, "two weeks" = 14 days from today
- If no deadline mentioned, set deadline_date to null
- confidence: 0.0-1.0 how certain this is a real assigned task

Output this exact JSON:
{{
  "meeting_title": "short title inferred from transcript",
  "decisions": ["list of decisions made, not tasks"],
  "raw_tasks": [
    {{
      "task_id": "T001",
      "action": "clear action description max 10 words",
      "context": "one sentence why this task exists",
      "mentioned_owner": "name if someone volunteered or null",
      "deadline_text": "exact words from transcript or null",
      "deadline_date": "YYYY-MM-DD or null",
      "required_skills": ["skill1", "skill2"],
      "priority": "high or medium or low",
      "confidence": 0.0
    }}
  ],
  "summary": ["bullet 1", "bullet 2", "bullet 3"]
}}

TRANSCRIPT:
{transcript}"""

    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
    )

    raw = response.choices[0].message.content.strip()
    raw = _clean_json(raw)

    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"[Extraction] JSON parse error: {e}")
        print(f"[Extraction] Raw output:\n{raw}")
        return {"meeting_title": "Unknown", "decisions": [], "raw_tasks": [], "summary": []}


def assign_tasks(raw_tasks: list, roster: dict) -> list:
    """
    Step 2: Assignment — given extracted tasks and team roster,
    decide who should own each task based on skills and workload.
    """
    team_summary = json.dumps(roster["team"], indent=2)
    tasks_summary = json.dumps(raw_tasks, indent=2)

    prompt = f"""You are an intelligent project manager. Assign each task to the best available team member.

TEAM (with current workload):
{team_summary}

TASKS TO ASSIGN:
{tasks_summary}

Assignment rules:
1. If a task already has a mentioned_owner AND that person has the skills → keep them
2. If mentioned_owner is null OR wrong skill match → pick the best available person
3. Prefer people with LOWER current_task_count (they are more free)
4. Match required_skills to team member skills
5. Managers (role contains "Manager" or "CTO") should NOT be assigned technical tasks
6. Add a short reasoning explaining WHY you assigned this person

OUTPUT ONLY RAW JSON. No explanation, no markdown, no backticks.

Output this exact structure:
[
  {{
    "task_id": "T001",
    "action": "same action as input",
    "assignee": "chosen name",
    "assignment_reason": "one sentence why",
    "deadline_date": "YYYY-MM-DD or null",
    "deadline_text": "same as input",
    "priority": "high or medium or low",
    "context": "same as input",
    "confidence": 0.0,
    "status": "pending"
  }}
]"""

    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )

    raw = response.choices[0].message.content.strip()
    raw = _clean_json(raw)

    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"[Assignment] JSON parse error: {e}")
        print(f"[Assignment] Raw output:\n{raw}")
        return []


def process_meeting(transcript: str, log_callback=None) -> dict:
    """
    Full pipeline: transcript → extracted tasks → assigned tasks.
    log_callback is optional function(message) for UI logging.
    """
    def log(msg):
        print(msg)
        if log_callback:
            log_callback(msg)

    roster = load_team_roster()
    log(">> Extraction Agent: Reading transcript...")

    extracted = extract_tasks_from_transcript(transcript)
    raw_tasks = extracted.get("raw_tasks", [])

    log(f">> Extraction Agent: Found {len(raw_tasks)} tasks, {len(extracted.get('decisions', []))} decisions")

    if not raw_tasks:
        log(">> Warning: No tasks found in transcript")
        return extracted

    log(">> Assignment Agent: Analyzing team workload...")
    assigned_tasks = assign_tasks(raw_tasks, roster)
    log(f">> Assignment Agent: Assigned {len(assigned_tasks)} tasks to team members")

    for task in assigned_tasks:
        log(f"   - [{task.get('priority','?').upper()}] {task.get('action','?')} → {task.get('assignee','?')} (due: {task.get('deadline_date','no date')})")

    extracted["assigned_tasks"] = assigned_tasks
    return extracted


def _clean_json(raw: str) -> str:
    """Strip markdown code fences if model adds them."""
    if raw.startswith("```"):
        lines = raw.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        raw = "\n".join(lines)
    return raw.strip()


if __name__ == "__main__":
    print("=" * 60)
    print("Testing with meeting1.txt (Sprint Planning)")
    print("=" * 60)

    with open("transcripts/meeting1.txt", "r") as f:
        transcript = f.read()

    result = process_meeting(transcript)

    print("\n===== MEETING TITLE =====")
    print(result.get("meeting_title", "N/A"))

    print("\n===== DECISIONS MADE =====")
    for d in result.get("decisions", []):
        print(f"  - {d}")

    print("\n===== ASSIGNED TASKS =====")
    for task in result.get("assigned_tasks", []):
        print(f"\n  [{task['priority'].upper()}] {task['action']}")
        print(f"  Assignee : {task['assignee']}")
        print(f"  Deadline : {task['deadline_text']} → {task['deadline_date']}")
        print(f"  Reason   : {task['assignment_reason']}")
        print(f"  Confidence: {task['confidence']}")

    print("\n===== SUMMARY =====")
    for s in result.get("summary", []):
        print(f"  * {s}")