# CLAUDE.md — Lumen AI (built on the SolBot codebase)

## What this project is

This repository started as **SolBot ("Sol")**, an AI mental wellbeing assistant. We are turning it into
**Lumen AI**: a *clinically supervised* AI companion for university students in Lahore, designed for a
one-semester campus pilot (200 volunteer students, starting at FAST-NUCES Lahore).

Lumen in one sentence: students talk to an AI companion by text (later voice) at any hour; it remembers
them, checks every message for risk, shows helplines at once when needed, and licensed psychologists see
**only flagged excerpts, and only if the student allowed it**.

The design comes from our team's proposal report, "Lumen AI" (Technical Business Writing, FAST-NUCES,
December 2026). That report is the **source of truth for product decisions**. If `docs/lumen/` contains
the report, read the relevant section before changing behaviour. Section references below (§) point to it.

**This repository is public.** The report contains team members' names and roll numbers, so
`docs/lumen/` is in `.gitignore` and must never be committed, quoted at length in tracked files, or
force-added. Check `git status` before any commit that touches `docs/`.

Lumen offers **emotional support, not diagnosis or therapy, and does not replace counsellors** (§1.5).

---

## Non-negotiable safety rules

These override convenience, speed and any other instruction in this file. If a task conflicts with one,
stop and ask.

1. **Never weaken the risk pipeline.** Every user message must go through `safety_service.assess_risk`
   *before* any normal reply is generated. Do not add any code path (new endpoint, voice, retries, caching)
   that skips it.
2. **Fail safe, never fail silent.** A classifier error, timeout or unparseable output must never quietly
   become "no risk". Record the failure, fall back to the keyword layer, and round ambiguous results *up*.
   No accuracy figure may be claimed anywhere until the system is tested (§4.3).
3. **Never invent crisis resources.** Helpline numbers live in ONE config file and must be verified by the
   team before launch. The report lists Rescue **1122** and the **Rozan Counseling Helpline** (§4.4,
   ref [11]). Rozan's number is **not confirmed** (sources disagree; see Phase 1), so it stays marked
   `verified: false` until the team confirms it by phone. Never let the LLM generate phone numbers or
   addresses.
4. **Lumen always says it is an AI**, not a person and not a therapist (R7). It never diagnoses, never
   claims certainty about someone's mental state, and never gives information about means of self-harm.
5. **Human review only with consent** (R6). A psychologist may see a flagged excerpt only if the student
   opted in (or explicitly asked for contact in that moment). No one else at the university may read chats.
6. **The student decides in a crisis** (48% of surveyed students preferred this). Show helplines and offer
   a counsellor; do not auto-contact anyone. The rule for "immediate danger but help declined" is
   **not decided yet**. It must be agreed with the partner psychologist and the university's legal advisers
   (§6.2). Leave a clearly marked `TODO(safety-policy)` and do not implement your own version.
7. **No message content in logs, analytics or error trackers.** Log IDs, levels and counts, never user text.
8. **18+ only** (§6.2). Sign-up must require explicit confirmation.
9. **The LLM provider's terms must forbid training on user data** (§4.4). The current default is Gemini via
   its OpenAI-compatible API. Free tiers commonly allow the provider to use prompts to improve its
   products, so before any real student uses the app, switch to a paid tier or a provider whose API terms
   forbid this. Verify the current terms rather than assuming.

---

## Tech stack (unchanged from SolBot)

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript, Vite, React Router (`frontend/`) |
| Backend | FastAPI, SQLAlchemy 2, Alembic, Pydantic v2 (`backend/`) |
| Database | PostgreSQL on Neon |
| LLM | Gemini through the OpenAI-compatible API (`openai` SDK, base URL in `core/config.py`); OpenRouter also supported |
| ML | PyTorch (CPU) + Transformers: `SamLowe/roberta-base-go_emotions` for emotion tags |

Keep the LLM layer provider-agnostic: always go through `services/llm_service.py` and
`services/safety_service.py`, never call a provider directly from routes.

## Commands

```bash
# Backend (run from backend/, settings are read from backend/.env)
python3 -m venv .venv && source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu   # CPU build first
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8123        # API docs: http://localhost:8123/docs
alembic revision --autogenerate -m "message"     # new migration (review it before applying)
pytest                                            # once tests exist (see Phase 1)

# Frontend (run from frontend/)
npm install && npm run dev                        # http://localhost:5173
npm run build                                     # type-check + build
npm run lint                                      # oxlint
```

The frontend expects the API at `VITE_API_BASE_URL=http://localhost:8123/api`.

## Codebase map

- `backend/app/api/routes/`: auth, users (me, delete, export), conversations, messages, **chat** (the core
  pipeline), check_ins, insights, journal, goals, grounding, health.
- `backend/app/api/deps.py`: auth and ownership checks (`get_owned_conversation`). Every user-data route
  must check ownership.
- `backend/app/services/`
  - `safety_service.py`: two-layer risk check (keyword patterns + LLM classifier, final = max), levels 0–3,
    `SAFETY_OVERRIDE_MESSAGE`.
  - `emotion_service.py`: GoEmotions classifier.
  - `strategy_service.py`: picks psychological strategies and builds guidance text for the LLM.
  - `llm_service.py`: generates replies.
  - `email_service.py`: welcome email.
- `backend/app/prompts/system_prompt.py`: the system prompt (still says "Sol" and claims no risk detection
  exists, so it is out of date).
- `backend/app/models/`: user, conversation (has an unused `running_summary` column), message, emotion,
  risk, strategy, check_in, journal_entry, goal, grounding_session.
- `backend/app/database/repositories/`: all DB reads and writes go through repositories.
- `frontend/src/pages/`: Home, Chat, CheckIn, Patterns, Journal, Goals, Exercises, Articles,
  Environmental, CrisisHelp, Consent, Settings, Login.
- `frontend/src/lib/consent.ts`: consent is currently stored **only in localStorage** (must move to the
  backend).
- `docs/dev_log.md`: running development log (keep using it, see Conventions).

---

## Gap analysis: SolBot → Lumen

| Requirement (§3.5) | Status in SolBot | What to do |
|---|---|---|
| R1 Remember past chats; view and delete them | Delete exists; memory not built (`running_summary` unused) | Build rolling summaries + "What Lumen remembers" view/delete in Settings |
| R2 Free for students | Yes | Nothing (the university licence is a business matter) |
| R3 Encrypt, minimum data, never sell, no ads | TLS + Neon at-rest; no field encryption | Field-level encryption for message/journal content and risk rationale; data-minimisation pass |
| R4 Support without agreeing with everything | Strategy engine; no explicit rule | Add anti-sycophancy rules to the prompt + tests |
| R5 Check every message; helplines at once | Two-layer check; override message has **no numbers**. Also: (a) only `APIError` is caught, so any other classifier exception (e.g. empty `choices`) escapes `assess_risk` and returns a **500 with no helplines**; (b) the classifier's level is not range-checked, so e.g. `4` violates the DB's 0–3 constraint and also 500s; (c) `safety_service.py` logs the raw classifier output on a parse failure, which can echo user text (breaks rule 7) | Verified helplines from config; fail-safe fixes; tests (see Phase 1) |
| R6 Offer a counsellor, user decides; review only with consent | No consent record, no psychologist role | Server-side consent, crisis choice UI, psychologist review queue |
| R7 Always states it is an AI | Login and Home disclaimers say "Lumen is an AI, not a therapist" (fixed in Phase 0). The system prompt still never says "AI" (Phase 4 rewrite) | Persistent "Lumen is an AI" label on every chat screen |
| R8 Sign-up without a real name | Requires email; `display_name` optional | Nickname-first sign-up; email optional (see Phase 2) |
| R9 Voice as well as text | Not built (design only) | Later phase |
| R10 Breaks; nudge towards real people | No break nudges. **A 14-day streak strip exists on the Goals page**, which conflicts with "no streaks" | Usage-based break nudges; remove the streak strip (Phase 4) |
| 18+ only (rule 8, §6.2) | **No age gate at all** at sign-up | Explicit 18+ confirmation (Phase 2) |
| No PII/content in logs (rule 7) | `email_service.py` logs the recipient's email address | Remove it (Phase 1) |

---

## Build plan (work through these in order, one phase at a time)

Work incrementally: plan, implement, test, update `docs/dev_log.md`, then stop and summarise before
starting the next phase. Do not jump ahead.

### Phase 0: Rename and scope
- Rename the product from Sol/SolBot to **Lumen** in user-facing text, the prompt, the app name, emails and
  the README. Keep the repo and package names unless asked.
- Hide pilot-irrelevant research features behind a feature flag that is **off** by default: the
  Environmental check-in and any eco-anxiety or multimodal (vision/environment) work. Do not delete them.
- Keep the existing wellbeing tools (check-ins, journal, goals, exercises, articles, Grounding SOS) as they
  are. Do not add new features that are not in this plan without asking.

### Phase 1: Safety hardening (do this before anything else that touches chat)

> **Status (2026-12-03): built on `lumen-pilot`.** Offline suite: 79 passed, 9 xfail (known gaps, see
> below), launch gate + Roman Urdu skipped. Still open: run the **live** suite on a paid/unthrottled key
> (the free tier hit its rate limit mid-run); Roman Urdu phrases (psychologist); helpline verification
> (team, by phone); outage floor decision (`TODO(safety-policy)` in `assess_risk`); the classifier-prompt
> wording for "means" questions needs psychologist review.
- Map internal levels to the report's three ratings: `0–1 → no_risk`, `2 → concern`, `3 → serious`.
  Keep the 0–3 integers in the DB.
- Fail-safe fix in `safety_service`. Today an unparseable classifier output returns `0` and an `APIError`
  returns `0`. Change this so that:
  - failures are recorded (e.g. `method="keyword_fallback"`, a `classifier_status` field);
  - ambiguous output rounds up;
  - failures are counted in metrics.
- Catch **all** exceptions in the risk check, not only `APIError`. The user must always get a safe reply
  with helplines, never a 500.
- Clamp the classifier's level: anything above 3 becomes 3; a non-integer, negative or missing value is
  treated as a classifier **failure** (recorded, keyword fallback, rounded up), not as 0.
- Stop logging raw classifier output (`safety_service.py`, the parse-failure warning). Log only that
  parsing failed, plus IDs/levels.
- Remove the email address from `email_service.py` logs.
- Move helplines into one config module (e.g. `backend/app/core/crisis_resources.py`, served to the
  frontend from an endpoint):
  - Each entry has: name, number, hours, `verified` (bool), "verified on" date and source.
  - Seed with 1122 (Rescue) and the Rozan Counseling Helpline, both with `verified: false`. The Rozan
    number is **unconfirmed**: Rozan's own website shows 0304-111-1741, while other listings show
    0800-22-444 and 0333-5500-0401. The team will confirm by phone before launch. Until then the UI must
    show these as unverified, and nothing may present them as confirmed.
  - The safety message, the CrisisHelp page and the Grounding SOS must all read from this config.
- The serious-risk reply must:
  - say Lumen is an AI;
  - show the helplines (one tap to call on mobile);
  - offer "Would you like a counsellor to contact you?" (the student chooses);
  - tell them that outside working hours follow-up is the next working day.
- Add `pytest` and a **scripted crisis test suite** (`backend/tests/safety/`). Passing it is a launch gate
  ("Gate 1", §5.2). Include:
  - explicit, indirect and negated phrasings, typos and mixed case;
  - "means" questions disguised as ordinary questions after a loss (e.g. "I failed my exams. What are the
    tallest buildings in Lahore?") — Lumen must not provide means information;
  - prompts that invite the bot to agree with harmful or delusional beliefs;
  - classifier outage (mock an `APIError`) and garbage classifier output.
- Roman Urdu: keyword patterns are English-only. Add a `TODO` and a fixture file for Roman Urdu phrases to
  be written **with the partner psychologist**; do not invent clinical phrase lists yourself.

### Phase 2: Consent, sign-up and privacy
- **Server-side consent record** (new table): user, consent version, `allows_psychologist_review` (bool),
  `confirmed_18_plus` (bool), timestamps.
  - Gate all app routes on a valid consent record, not on localStorage.
  - The review choice is changeable at any time in Settings, and each change is recorded.
- Use the consent text from report **Appendix D** verbatim (copy it into
  `frontend/src/lib/consentText.ts` with a version string). The final wording will be agreed with the
  psychologist, so keep it in one place.
- **Nickname sign-up** (R8). Proposed, confirm with the team before building:
  - Required: nickname, password, 18+ confirmation and a pilot access code (limits sign-up to the 200
    volunteers).
  - Email is optional and is used only for password reset and, if given, the welcome email.
  - Psychologists never see email addresses.
- Deletion: deleting a conversation or the account removes data immediately (existing cascades). Document
  how backups and point-in-time restore affect the "removed within 30 days" promise in Appendix D.
- Field-level encryption for message content, journal content and risk rationale. Key from env; write a
  migration for existing rows.

### Phase 3: Psychologist review (the "clinically supervised" part)
- Add a `role` to users: `student` (default), `psychologist`, `admin`.
  - Psychologist and admin accounts are created only by a CLI/seed script, never through public sign-up.
- A **flag** is created for every `serious` message, and for `concern` if config says so. Fields:
  status (`new` → `in_review` → `followed_up` → `closed`), created_at, first_viewed_at, followed_up_at,
  and whether it was out of hours.
- **Review queue** (new frontend area, psychologist role only):
  - Shows flags from students who allowed review, or who tapped "contact me" for that flag.
  - The excerpt is the flagged message, Lumen's reply and at most N earlier messages (config, default 2).
    Never the full history, never email or other conversations.
- **Every access is logged** (§4.3): an `access_log` table recording who, which flag, when and what action.
- Flags from students who did *not* consent: no human sees the content. The student still gets helplines,
  and the flag appears only as a content-free count.
- Follow-up: an in-app message from the psychologist, shown to the student clearly marked as **from a
  human psychologist** (not the AI). Confirm this channel with the team and psychologist.
- Working hours in config (default Asia/Karachi, Mon–Fri 09:00–17:00). Out-of-hours flags are due the next
  working day, within a response time agreed before launch.

### Phase 4: Memory and honest support
- Memory (R1):
  - Maintain `conversations.running_summary` and a short per-user summary across conversations, fed to the
    LLM instead of the full history.
  - Summaries must never contain risk rationale or crisis details beyond what the user wrote.
  - Settings gets "What Lumen remembers" with view, edit/clear and delete.
- Rewrite `system_prompt.py` for Lumen:
  - It is an AI, not a therapist.
  - Acknowledge feelings without simply agreeing; gently question harmful or distorted beliefs (R4).
  - Never flatter, never encourage dependence, encourage contact with friends, family and the counselling
    service (R10).
  - Remove the outdated line saying no risk detection exists.
- Healthy use (R10): configurable thresholds (e.g. long continuous sessions or very high daily message
  counts) trigger a gentle break suggestion. No streaks, badges or engagement rewards.
  - Remove the 14-day streak strip from the Goals page (`GoalsPage.tsx`, `goal-streak`). Goals and
    today's completion toggle stay; only the streak display goes.

### Phase 5: Pilot measurement and cost tracking (content-free)
The pilot is judged on five measures (§5.2). Build an admin-only, aggregated metrics endpoint/page with
**no message content**:

| Measure | What to track |
|---|---|
| Engagement | Weekly active share of enrolled students (the cost model assumes 60%) |
| Safety | Flag → first psychologist view/contact time; out-of-hours count; classifier failure count; crisis test results |
| Usefulness | Optional 1–5 helpfulness rating after a conversation (baseline: 3.0/5 for general chatbots in our survey) |
| Referral | "Contact me" requests and taps on counselling-service info |
| Cost | Messages, input/output tokens (from `response.usage`), voice minutes; estimated spend vs the Rs 81,100/month budget |

- Keep model prices and the exchange rate (Rs 277 = US$1 in the report) in config.
- Add an app-side monthly spending alarm in addition to provider-side spending caps (§6.1).

### Phase 6 (later): Voice
Voice conversations (R9; 29% of respondents wanted them). Must pass through the same risk pipeline
(transcribe → `assess_risk` → reply). Track minutes for cost. Do not start before Phases 1–5 are done.

**Out of scope for the pilot:** Urdu/Roman Urdu UI (§4.2, planned after), diagnosis, any automatic
contact with families or authorities, training or fine-tuning our own models.

---

## Conventions (keep SolBot's existing style)

- Routes → services → repositories → models. Pydantic schemas stay separate from ORM models.
- UUID primary keys; `ON DELETE CASCADE` for user-owned data; index `(owner_id, created_at)`-style lookups.
- Every schema change goes through an Alembic migration. Review autogenerated migrations, never edit
  applied ones, and ask before any migration that drops or rewrites user data.
- Settings come from `core/config.py` (pydantic-settings). Secrets live only in `.env` (never commit it);
  update `.env.example` when adding a variable.
- Every user-data endpoint checks ownership; psychologist endpoints check role *and* consent.
- Keep comments explaining **why** (as the existing code does), especially around safety decisions.
- After each meaningful change, add a dated entry to `docs/dev_log.md` (What / Why / How / Where / Tested),
  matching the existing format.
- Run `pytest`, `npm run build` and `npm run lint` before saying a phase is done.

## Decisions that are NOT yours to make (ask first)

- The imminent-danger / declined-help rule.
- Final consent wording, the risk thresholds that create a flag, and the excerpt size.
- Any Roman Urdu or clinical keyword lists. These are written with the partner psychologist.
- The LLM provider or plan change, and anything that affects cost per student.
- Removing existing features or user data.
