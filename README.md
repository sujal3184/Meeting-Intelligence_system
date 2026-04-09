# Meeting Intelligence

AI-powered meeting task extraction and management. Paste a transcript → AI extracts tasks → You approve → System fires Trello + Slack + Email.

## Features

- **AI Extraction** — Uses Groq LLaMA to extract and assign tasks from transcripts
- **HITL Review** — Approve, reject, or reassign tasks before they execute
- **Trello Integration** — Auto-creates cards with assignee, deadline, and priority
- **Slack Notifications** — Sends assignment messages with rich formatting
- **Email Assignments** — Sends each assignee a formatted email with action buttons
- **Dependency Detection** — Tracks which tasks block others
- **Escalation Simulator** — Simulate time passing to trigger deadline nudges

## Deploy on Render

1. **Push to GitHub**
   ```bash
   git init
   git add .
   git commit -m "Initial commit"
   git remote add origin https://github.com/YOUR_USERNAME/meeting-intelligence.git
   git push -u origin main
   ```

2. **Create Render Web Service**
   - Go to [render.com](https://render.com) → New → Web Service
   - Connect your GitHub repo
   - Render auto-detects `render.yaml`

3. **Set Environment Variables** in Render dashboard:
   | Variable | Description |
   |---|---|
   | `GROQ_API_KEY` | From [console.groq.com](https://console.groq.com) |
   | `TRELLO_API_KEY` | From [trello.com/app-key](https://trello.com/app-key) |
   | `TRELLO_TOKEN` | Generate from Trello |
   | `TRELLO_BOARD_ID` | Your Trello board ID |
   | `SLACK_WEBHOOK_URL` | Incoming webhook URL |
   | `SENDER_EMAIL` | Gmail address for sending |
   | `SENDER_APP_PASSWORD` | Gmail App Password |
   | `WEBHOOK_BASE_URL` | Your Render app URL (e.g. `https://my-app.onrender.com`) |
   | `TEAM_EMAILS` | JSON: `{"Name": "email@example.com", ...}` |
   | `MANAGER_EMAIL` | Manager's email for escalations |

4. **Deploy** — Render builds and deploys automatically.

## Local Development

```bash
pip install -r requirements.txt
cp .env.example .env  # fill in your values
python main.py
# → http://localhost:8000
```

## Architecture

```
POST /api/extract       → AI extracts + assigns tasks (Phase 1, HITL gate)
POST /api/execute/:id   → Execute all tasks for a meeting (Phase 2)
POST /api/execute/tasks/selective → Execute only approved task IDs
GET  /api/tasks         → All tasks in DB
POST /api/simulate      → Run escalation check
POST /api/reset         → Wipe DB + Trello
POST /api/task/:id/reject    → Reject a task
POST /api/task/:id/reassign  → Reassign to new person
GET  /mark/:id/done          → Webhook: mark task done (from email)
GET  /mark/:id/in_progress   → Webhook: mark in-progress (from email)
```
