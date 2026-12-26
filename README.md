# Agentic AI Speaker Outreach

> **Status: working prototype, in testing.** With demo data it runs from search to a draft waiting for approval. Live provider calls and real sending are not covered by the automated tests.

A tool for event teams that invite speakers. You describe who you need, it finds and scores candidates, writes a personal invitation, and tracks the replies. **No e-mail is sent until a person approves it.**

The interface and the generated messages are in Turkish.

![Approval queue](docs/approvals.png)

## How it works

```mermaid
flowchart LR
    A[Command in Turkish] --> B[Search plan]
    B --> C[Apollo search]
    C --> D[AI fit score]
    D --> E{Shortlisted<br/>by a person?}
    E -- yes --> F[Find work e-mail<br/>Apollo, then Hunter]
    F --> G[Write draft]
    G --> H[Quality check]
    H --> I{Approved<br/>by a person?}
    I -- yes --> J[Send with<br/>Outlook or Gmail]
    I -- no --> K[Rejected]
    J --> L[Classify reply]
```

The steps from the draft to the delivery (or rejection) are a LangGraph graph. Search, scoring, e-mail lookup and reply classification are ordinary service calls around it. The graph stops at the approval step with `interrupt`, saves its state in SQLite, and continues only after the decision.

| Part | Technology |
| --- | --- |
| API | FastAPI, Pydantic |
| Agent workflow | LangGraph with SQLite checkpoints |
| Background jobs | Celery worker and Celery Beat, Redis |
| AI | Vertex AI, Gemini, Z.AI or OpenRouter, with ordered fallbacks |
| Knowledge base | Local SQLite store with **keyword** search (no embeddings) |
| E-mail | Outlook (Microsoft Graph) or Gmail, OAuth 2.0 |
| MCP server | 14 tools. Approving and sending are left out on purpose |
| Interface | React, TypeScript, MUI |
| Data | One Excel workbook with file locks, atomic saves and backups |

## Run it with demo data

You need Python 3.12+, Node 22+ and Redis. No API key is needed: without keys the app uses three invented people and safe text templates.

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

redis-server &                                       # or: docker run -p 6379:6379 redis:7.4-alpine
celery -A app.tasks:celery_app worker --concurrency=1 &
uvicorn app.main:app --port 8000 &

cd frontend && npm ci && npm run dev                 # http://localhost:5173
```

On Windows, add `--pool=solo` to the Celery command.

To use real services, copy `.env.example` to `.env` and fill in the keys. The Docker Compose setup, OAuth steps and operations guide are in [docs/kurulum.md](docs/kurulum.md) (Turkish).

## Tests

```bash
python -m pytest -q            # 65 tests, all external APIs are mocked
python -m scripts.smoke        # offline walk through the workflow
cd frontend && npm run build   # type check and build
```

`npm run test:e2e` drives a running app in the browser, from search to a draft that waits for approval. It uses Microsoft Edge by default.

## Known limits

- **Not proven at scale.** Excel is the database, so this suits one small team, not many users at once.
- **One user.** Access is protected by Basic Auth in Caddy. There are no accounts or roles.
- **Privacy notice is missing.** Invitations do not yet include the notice that Turkish data protection law (KVKK) asks for when contact data comes from a third party. Add it before contacting real people.
- **Knowledge search is simple.** It matches exact words, so Turkish suffixes can hide a result.
- **Failed sends need manual work.** If the mail provider fails during sending, the message can stay "approved" and has no retry button.
- **No label for template drafts.** When every AI provider fails, a fixed template is used and the approval page does not say so.
- **LinkedIn is off.** The app never sends LinkedIn messages or reads LinkedIn pages. An unused helper page is still in the code.

## Privacy

Real contact data, tokens and keys stay in `data/`, `secrets/` and `.env`. Git ignores all three. The people in `fixtures/` and in the tests are invented.
