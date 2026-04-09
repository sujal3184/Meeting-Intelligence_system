from datetime import datetime

TODAY = datetime.now().strftime("%Y-%m-%d")

EXTRACTION_PROMPT = f"""Today's date is {TODAY}.

You are analyzing a meeting transcript to extract tasks, decisions and dependencies.

OUTPUT ONLY RAW JSON. No explanation, no markdown, no backticks.

Rules:
- Extract every action item, even vague ones
- If someone is reassigned mid-meeting, use the FINAL person mentioned
- Convert vague deadlines to real dates:
    "tomorrow"     = 1 day from today
    "by Wednesday" = next Wednesday
    "by Friday"    = next Friday
    "end of week"  = this Friday
    "next Monday"  = upcoming Monday
    "two weeks"    = 14 days from today
- If no deadline mentioned, set deadline_date to null
- confidence: 0.0-1.0 how certain this is a real assigned task
- blocks_task_id: if this task must be completed BEFORE another task can start,
  put the blocked task's task_id here. Example: "Sara sends spec first, then
  Priya starts schema" means Sara's task blocks Priya's task.
- blocked_by_task_id: if this task CANNOT start until another task is done,
  put that task's task_id here.
- Look for language like: "first", "before", "after", "once X is done",
  "waiting on", "depends on", "need X first", "then Y can start"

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
      "confidence": 0.0,
      "blocks_task_id": "T00X or null",
      "blocked_by_task_id": "T00X or null"
    }}
  ],
  "summary": ["bullet 1", "bullet 2", "bullet 3"]
}}

TRANSCRIPT:
{{transcript}}"""


ASSIGNMENT_PROMPT = """You are an intelligent project manager assigning tasks to team members.

TEAM (with current workload):
{team_roster}

TASKS TO ASSIGN:
{raw_tasks}

Assignment rules — follow these IN ORDER, no exceptions:
1. HARD RULE: If mentioned_owner is not null AND that person exists in the team
   AND their current_task_count is 2 or less → assign to them, no changes.
2. HARD RULE: If mentioned_owner is not null BUT their current_task_count is 3+
   → reassign to the team member with the LOWEST current_task_count
   who has at least one matching required_skill.
3. If mentioned_owner is null → pick the person with the LOWEST current_task_count
   who has at least one matching required_skill.
4. Tiebreaker: if two people have equal task counts, pick alphabetically first name.
5. Managers (role contains "Manager" or "CTO") → NEVER assign technical tasks.
6. Never assign two tasks from the same transcript to the same person
   unless no other skilled person is available.
7. Preserve blocks_task_id and blocked_by_task_id exactly as given — never change them.

For assignment_reason: one sentence referencing EXACTLY why —
mention the skill match and task count. Example:
"Priya has 0 tasks and schema design skills match this task."

OUTPUT ONLY RAW JSON. No explanation, no markdown, no backticks.

[
  {{
    "task_id": "T001",
    "action": "same action as input",
    "assignee": "chosen name",
    "assignment_reason": "one sentence referencing skill + task count",
    "deadline_date": "YYYY-MM-DD or null",
    "deadline_text": "same as input",
    "priority": "high or medium or low",
    "context": "same as input",
    "confidence": 0.0,
    "status": "pending",
    "blocks_task_id": "T00X or null",
    "blocked_by_task_id": "T00X or null"
  }}
]"""