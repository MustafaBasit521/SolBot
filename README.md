# Lumen AI

**A calm place to put words to how you feel.**

Lumen is an AI companion for university students' emotional wellbeing, built on the SolBot codebase (the repository keeps that name). You can talk with it about stress, worries, loneliness, motivation, academic pressure, relationships, and everyday problems. It detects the emotions in what you write, watches for crisis language, and adjusts how it responds.

> **Lumen is an AI, not a therapist, and does not diagnose.** It offers supportive conversation, not clinical care. It is a university research project and is not a replacement for a licensed psychologist or psychiatrist.

---

## Features

- **Supportive chat.** The LLM's replies are guided by psychologically informed strategies such as emotional validation, cognitive reframing, self-compassion, and breaking tasks into smaller steps.
- **Emotion detection.** Each message is classified with [`SamLowe/roberta-base-go_emotions`](https://huggingface.co/SamLowe/roberta-base-go_emotions), a model that runs locally on the CPU.
- **Two-layer crisis detection.** A keyword check and an LLM classifier both assess every message, and the higher of the two risk levels is used. If the LLM call fails, the keyword result is used on its own. High-risk messages get a safety response and an in-chat grounding exercise.
- **Mood check-ins and patterns.** Log how you feel and see trends over time.
- **Journal.**
- **Guided exercises.** Grounding and breathing exercises.
- **Goal tracker.**
- **Psychoeducation library.** Short articles on wellbeing topics.
- **Crisis help page.**
- **Accounts.** JWT authentication, a consent screen, and a welcome email.

## Tech stack

| Layer    | Technology |
|----------|------------|
| Frontend | React 19, TypeScript, Vite, React Router |
| Backend  | FastAPI, SQLAlchemy 2, Alembic, Pydantic |
| Database | PostgreSQL (hosted on [Neon](https://neon.tech)) |
| LLM      | Gemini, through its OpenAI-compatible API (OpenRouter is also supported) |
| ML       | PyTorch (CPU) + Hugging Face Transformers |

## Project structure

```
SolBot/
├── backend/
│   ├── app/
│   │   ├── api/routes/   # auth, chat, check-ins, journal, goals, grounding, insights, ...
│   │   ├── core/         # settings (loaded from .env)
│   │   ├── database/     # SQLAlchemy engine/session
│   │   ├── models/       # ORM models
│   │   ├── schemas/      # Pydantic request/response schemas
│   │   ├── services/     # emotion, safety, strategy, LLM, email
│   │   ├── prompts/      # LLM system prompts
│   │   └── main.py       # FastAPI app entry point
│   ├── alembic/          # database migrations
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── api/          # API client
│       ├── auth/         # auth context
│       ├── components/
│       └── pages/        # Home, Chat, Check-in, Journal, Goals, Exercises, ...
└── docs/
    └── dev_log.md        # development log
```

## Getting started

### Prerequisites

- Python 3.12+
- Node.js 20+
- A PostgreSQL database (a free [Neon](https://neon.tech) project works well)
- A [Gemini API key](https://aistudio.google.com/apikey)

### 1. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate

# Install the CPU-only PyTorch build first. Otherwise pip downloads the much larger CUDA build.
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt

cp .env.example .env   # then fill in the values (see below)
alembic upgrade head   # create the database tables
uvicorn app.main:app --reload --port 8123
```

Run these commands from inside `backend/`, because the settings are read from `backend/.env`.

**Environment variables** (`backend/.env`):

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABASE_URL` | yes | `postgresql+psycopg://user:password@host/dbname?sslmode=require` |
| `GEMINI_API_KEY` | yes | Key for the LLM |
| `JWT_SECRET_KEY` | yes | Generate one with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `LLM_MODEL` | no | Defaults to `gemini-3.5-flash-lite` |
| `CORS_ORIGINS` | no | Comma-separated frontend origins. Defaults to `http://localhost:5173,http://localhost:5174` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `MAIL_FROM` | no | Settings for the welcome email. With Gmail, `SMTP_PASSWORD` must be an [App Password](https://myaccount.google.com/apppasswords). |
| `OPENROUTER_API_KEY` | no | Not currently used. It is kept so you can switch back to OpenRouter later. |

The first chat request can take a while because the emotion model has to download and load.

To check that the backend is running:

- `GET http://localhost:8123/api/health` checks that the API is up.
- `GET http://localhost:8123/api/health/db` checks the database connection.
- `http://localhost:8123/docs` opens the interactive API docs.

### 2. Frontend

```bash
cd frontend
npm install
cp .env.example .env   # VITE_API_BASE_URL=http://localhost:8123/api
npm run dev
```

Then open <http://localhost:5173>.

**Feature flag:** research-only features inherited from SolBot (the Environmental check-in, the eco-anxiety article and the "Environmental thread" card in chat) are hidden by default. To show them, set `VITE_ENABLE_RESEARCH_FEATURES=true` in `frontend/.env` and restart `npm run dev`. Any other value, or leaving it out, keeps them hidden.

> The frontend expects the API at port **8123**. If the backend runs on a different port, signing up and logging in will fail with "Something went wrong". To fix it, update `VITE_API_BASE_URL` to match.

## Scripts

| Where | Command | What it does |
|-------|---------|--------------|
| backend | `uvicorn app.main:app --reload --port 8123` | Runs the dev server |
| backend | `alembic upgrade head` | Applies migrations |
| backend | `alembic revision --autogenerate -m "msg"` | Creates a migration |
| backend | `pip install -r requirements-dev.txt && pytest` | Runs the offline safety tests (no API calls) |
| backend | `RUN_LIVE_SAFETY=1 pytest -m live -v` | Runs the crisis tests against the real LLM (uses API quota) |
| backend | `LUMEN_LAUNCH_CHECK=1 pytest -m launch` | Launch gate: fails until every helpline is verified |
| frontend | `npm run dev` | Runs the Vite dev server |
| frontend | `npm run build` | Type-checks and builds for production |
| frontend | `npm run lint` | Runs oxlint |

## Safety & ethics

- Lumen always says it is an AI, never diagnoses and avoids claiming certainty about anyone's mental state.
- Crisis responses contain no made-up hotline numbers. Crisis resources need to be configured for each region when the app is deployed.
- Emotion and risk detection support the conversation. They are not clinical assessments.

## Disclaimer

This project is for research and education only. If you are in crisis, please contact your local emergency services or a crisis line right away.
