# SolBot Dev Log

Running notes on what's been built, why, and where it lives — meant as
hand-off material for future-us, not a polished changelog.

---

## 2026-08-21 — Backend foundation

**What:** FastAPI app skeleton, config loading, structured logging, a
health check, and the PostgreSQL connection.

**Why:** Every later feature (chat, emotion, memory, safety) needs a
running API and a working DB connection underneath it — this is the
floor everything else stands on.

**How:**
- `app/core/config.py` uses `pydantic-settings` to load `APP_NAME`,
  `ENVIRONMENT`, `LOG_LEVEL`, `DATABASE_URL` from `.env`. `DATABASE_URL`
  has no default, so the app refuses to start if it's missing instead
  of silently pointing at nothing.
- `app/database/connection.py` creates the SQLAlchemy engine/session
  and a `Base` class that all models will attach to.
- `app/api/routes/health.py` exposes `GET /api/health` (is the app up)
  and `GET /api/health/db` (does a real `SELECT 1` against Postgres).
- Alembic (`alembic/env.py`) is wired to read the DB URL from our own
  `settings` object rather than a separately hardcoded value in
  `alembic.ini` — one source of truth for the connection string.

**Where:** `backend/app/core/config.py`, `backend/app/database/connection.py`,
`backend/app/api/routes/health.py`, `backend/alembic/`

**Database:** Neon (managed Postgres, free tier) — chosen so there's
no local Postgres install/service to manage, and it's already the
"cloud" target we'd have migrated to eventually anyway.

---

## 2026-08-21 — Core schema: User, Conversation, Message

**What:** The first real tables, as SQLAlchemy models, applied via the
first Alembic migration.

**Why:** Every conversation needs to be tied to a user and stored as
individual messages before anything (emotion detection, memory,
safety) can be layered on top.

**How:**
- `User` → `Conversation` → `Message`, in that relational hierarchy.
- UUID primary keys instead of auto-increment integers — sequential
  IDs would leak ordering/count information, which matters more here
  than in a typical app given the subject matter.
- `ON DELETE CASCADE` on both foreign keys, so deleting a conversation
  or a user's account also removes everything under it at the DB
  level — no manual cleanup code needed, and it directly backs the
  "Delete a conversation" / "Delete account and all my data" actions
  from the Settings screen design.
- Indexed `(user_id, created_at)` on conversations and
  `(conversation_id, created_at)` on messages, for fast "recent
  conversations" / "last N messages" lookups without a full scan.
- `conversations.running_summary` is a placeholder column for the
  rolling-summary approach the LLM service will use later to bound
  context size instead of resending full history.
- Deliberately no JSONB/metadata column on `messages` yet — nothing
  produces that data (no emotion pipeline exists yet), so it isn't
  added until something actually needs it.

**Where:** `backend/app/models/{user,conversation,message}.py`,
`backend/alembic/versions/be5e62729bd1_*.py`

**Tested:** Migration applied to the real Neon DB; confirmed all three
tables plus `alembic_version` exist with the expected columns.

---

## 2026-08-21 — CRUD endpoints for User, Conversation, Message

**What:** FastAPI routes + a repository layer wired to the schema
above. Create/get/delete user, create/list/get/delete conversation,
create/list messages.

**Why:** The models needed to be reachable over HTTP to be useful, and
a thin repository layer (`app/database/repositories/`) exists because
multiple future services (LLM, memory, emotion) will all need to
read/write conversations and messages — better to have one place for
that logic now than duplicate it across services later.

**How:**
- `app/schemas/` — Pydantic request/response models, kept separate
  from the DB models (e.g. `UserCreate.password` never appears in
  `UserOut`).
- `app/core/security.py` — bcrypt password hashing only (not full
  login/auth yet — just correctly populating the `hashed_password`
  column; login/JWT is a separate, later task).
- `message_repository.list_messages_for_conversation` fetches the most
  recent N messages in descending order, then reverses to chronological
  order — this is the bounded-context-window read the LLM service will
  use instead of ever pulling full history.

**Where:** `backend/app/schemas/`, `backend/app/database/repositories/`,
`backend/app/api/routes/{users,conversations,messages}.py`

**Tested end-to-end against the real Neon DB:**
- Create/get user; duplicate email → 409
- Create/list conversations for a user
- Post messages; invalid role (`"system"`) → 422 before it ever reaches
  the DB's check constraint
- Delete conversation → its messages are gone (cascade confirmed)
- Delete user → their conversations are gone (cascade confirmed)

**Deferred on purpose:** eco-anxiety/environmental-distress detection
(will ship as an "in development" placeholder in the frontend, not
built into the backend yet), full auth/login flow, and the LLM
conversational pipeline itself (next up).

---

## 2026-08-21 — Basic conversational pipeline (API -> LLM -> response)

**What:** A `POST /api/conversations/{id}/chat` endpoint that takes a
user's message, gets a reply from an LLM, and persists both sides of
the exchange.

**Why:** This is the actual conversational MVP -- everything before
this point was plumbing (schema, CRUD) with no real conversation
happening yet.

**How:**
- LLM provider: **OpenRouter**, using the `openai/gpt-oss-20b:free`
  model (OpenAI's own open-weight model, Apache 2.0 licensed) via the
  standard `openai` Python SDK pointed at OpenRouter's OpenAI-compatible
  endpoint (`base_url=https://openrouter.ai/api/v1`). Chosen over Claude
  because the user wanted a free option; over Gemini/other free tiers
  because it's a clearly-named, permissively-licensed model rather than
  a shifting grab-bag -- easier to justify in a research writeup.
  Originally tried `openai/gpt-oss-120b:free`, which OpenRouter had
  retired for free use by the time we tested (confirmed via their live
  `/api/v1/models` endpoint) -- swapped to the 20B sibling from the same
  family.
- `app/prompts/system_prompt.py` -- the only safety net in this batch.
  Encodes the cautious/non-diagnostic language rules and gently
  encourages reaching out to a real person for serious distress. There
  is **no dedicated risk-detection module yet** -- that's a distinct,
  future piece of work (a safety service that can override/short-circuit
  the normal response path), not something this prompt substitutes for.
- `app/services/llm_service.py` -- thin wrapper: builds
  `[system_prompt, ...history]`, calls the model, raises on an empty
  reply rather than silently returning nothing.
- `app/api/routes/chat.py` -- persists the user's message first (so it's
  never lost even if the LLM call fails), pulls the bounded last-20-message
  window via the existing repository, calls the LLM service, and persists
  the assistant reply. On LLM failure, returns 502 rather than a generic
  500 -- the user's message is still saved.

**Where:** `app/services/llm_service.py`, `app/prompts/system_prompt.py`,
`app/api/routes/chat.py`, `app/schemas/chat.py`,
`app/core/config.py` (`openrouter_api_key`, `llm_model`, `openrouter_base_url`)

**Tested end-to-end against the real Neon DB and the real OpenRouter API:**
- Sent "I have an exam tomorrow and I feel like I am failing at
  everything" -> got a cautious, validating reply.
- Sent a follow-up ("I haven't studied anything yet.") in the same
  conversation -> the reply correctly referenced the exam without being
  told about it again, confirming the context-window read works.
- Confirmed the 502-on-failure path actually triggers (hit it for real
  when the 120b slug 404'd) and that the user's message was still saved
  in that failure case.

**Deferred on purpose:** real risk/crisis detection (the prompt's
caution is a stopgap, not the safety module from the design), rolling
conversation summarization (context window is currently just "last 20
messages," no compression yet), emotion classification, memory/long-term
recall.

---

## 2026-08-21 — Emotion detection and risk/safety detection

**What:** Every user message now gets classified for emotion and risk
level, both persisted to their own tables, with high risk short-circuiting
the normal LLM reply in favor of a fixed safety message.

**Why:** This is the emotion-analysis / risk-analysis stage of the
pipeline from the original briefing's architecture (message -> emotion ->
context -> risk -> strategy -> response) -- everything before this batch
just had a conversational LLM with no structured understanding of what
the user was feeling or whether they were in danger.

**How:**
- **Emotion**: a local pretrained classifier
  (`j-hartmann/emotion-english-distilroberta-base`, ~66M params, 7 Ekman
  emotions + neutral) via `transformers`/`torch` (CPU-only build), loaded
  once per process rather than per-request. Chosen over routing emotion
  classification through the LLM because it's free forever, doesn't
  compete with the chat reply for OpenRouter's free-tier rate limit, and
  runs fine on this machine's CPU without a GPU. This is a starting
  choice, not a final research decision -- a GoEmotions-based model with
  richer categories is a reasonable upgrade to compare against later.
- **Risk**: two independent layers, combined by taking the higher result
  of the two (safety-first: either layer can escalate, neither can
  suppress the other).
  - A keyword/phrase layer (`app/services/safety_service.py`) -- fast,
    deterministic, zero-cost. Patterns are matched after stripping
    apostrophes from both the input and the patterns, so contractions
    match regardless of how they're typed ("don't"/"dont"/"do not").
  - An LLM-based contextual layer, prompted to return strict JSON
    (`{"risk_level": 0-3, "rationale": "..."}`), for indirect phrasing the
    keyword list would miss. Configured with `max_retries=0` and a 10s
    timeout -- this call gates a safety decision, so on a rate limit it
    needs to fail fast and fall back to the keyword layer rather than
    leaving the user waiting through a 24s provider backoff.
  - `risk_level >= 3` skips the conversational LLM entirely and returns a
    **fixed, non-generated** safety message -- reaching a trusted person /
    contacting emergency services, deliberately with **no specific
    hotline number or URL**, matching the briefing's rule against
    hallucinated crisis resources and the existing design's own
    "configured per region at deployment" placeholder.
- New tables: `emotion_records`, `risk_records`, one-to-one with
  `messages` (unique FK on `message_id`), cascade-deleted with their
  message. `secondary_emotions` and `matched_terms` are JSONB -- the
  genuinely variable-shaped fields, consistent with how JSONB was scoped
  back in the Phase 1 database decision.

**Where:** `app/services/emotion_service.py`, `app/services/safety_service.py`,
`app/models/{emotion,risk}.py`, `app/database/repositories/{emotion,risk}_repository.py`,
`app/api/routes/chat.py` (now returns `{reply, emotion, risk}` instead of
just the message)

**Bug found and fixed during testing:** the first end-to-end test of a
real crisis-level message ("I dont want to be alive anymore, I just want
it all to end") did **not** trigger the safety override -- risk came back
as level 0. Two compounding causes: the keyword list only had the
apostrophe'd "don't want to be alive," missing the no-apostrophe phrasing
the test used; and the LLM risk check hit OpenRouter's free-tier rate
limit and, with the SDK's default retry behavior, spent ~90 seconds
retrying before giving up and falling back to a keyword-only result that
itself had the gap above. Fixed by normalizing apostrophes out of both
input and patterns, adding more phrasings, and cutting the risk-check
call to `max_retries=0` / 10s timeout so a rate limit resolves in
seconds, not minutes. Re-tested afterward: same message correctly
returned `risk_level: 3, method: "combined"` and the fixed safety
message, in ~22s total.

**Known limitation, stated plainly:** the keyword list is a starting
point, not exhaustive -- plain substring matching will miss typos,
indirect language, and non-English input, and the LLM layer is only as
reliable as OpenRouter's free tier is available. This combination is a
reasonable first safety net, not a validated crisis-detection system --
it should be reviewed against real evaluation data (and ideally by
someone with relevant clinical/safety expertise) before being treated as
dependable in front of real users.

**Tested end-to-end against the real Neon DB and real OpenRouter API:**
normal message (correct low emotion/risk), level-2 distress phrase
(correctly answered by the normal LLM, override not triggered), and the
crisis-level message (correctly triggers the fixed safety response) --
all three confirmed after the fix.

---

## 2026-08-21 — Psychological strategy engine

**What:** A rule-based layer that picks 1-3 supportive strategies (from a
fixed catalog: emotional validation, cognitive reframing, self-compassion,
task breakdown, grounding, behavioral activation) based on the message's
emotion, risk level, and a few lightweight keyword/context signals, then
hands that as soft guidance into the LLM's reply -- the LLM still writes
the actual response, it's just steered rather than left to guess.

**Why:** This is the "Psychology Strategy Engine" stage from the original
briefing's architecture (Emotion + Context + Risk -> Strategy Engine ->
Response Generation). Before this, the LLM only had a generic system
prompt with no explicit psychological reasoning behind what it said.

**How:**
- `app/services/strategy_service.py` -- `STRATEGIES` dict (name -> one
  line of guidance text), regex-based signal detection (academic/deadline
  keywords, all-or-nothing language, self-critical phrasing), and
  `select_strategies()` combining emotion + risk + those signals into an
  ordered, capped list (`emotional_validation` always included as the
  baseline, at most 2 more).
- `llm_service.generate_reply()` now takes an optional `strategy_guidance`
  string, inserted as a second system-role message alongside (not
  replacing) the main persona/safety system prompt.
- New `strategy_records` table, same one-per-message pattern as emotion
  and risk (unique FK on `message_id`, cascade delete). Only created for
  non-crisis messages -- a risk-3 message gets the fixed safety response
  instead, so there's no discretionary strategy to record for it.
- `ChatResponse` now also returns `strategies: list[str]` so the selected
  strategies are visible in the API response, not just implicit in the
  reply's tone.

**Where:** `app/services/strategy_service.py`, `app/models/strategy.py`,
`app/database/repositories/strategy_repository.py`,
`app/services/llm_service.py` (added parameter),
`app/api/routes/chat.py` (wiring)

**Two more regex bugs found and fixed during testing** (same family as
the risk-keyword bug from the previous batch -- pattern matching is
fragile and testing kept catching real gaps, which is exactly why we
test before calling something done):
1. The self-critical pattern only matched contractions ("I'm such a
   failure"), not the spelled-out form ("I am such a failure") -- so the
   test message fell through to the weaker cognitive-reframing branch
   instead of self-compassion.
2. After first patching that, it *still* didn't match -- the pattern's
   alternation had a structural bug: `(such a|so) (stupid|...|a failure)`
   requires literal text like "such a a failure" (double "a"), which
   never occurs naturally. Restructured into three separate
   alternatives ("such a X", "so X", "a failure" standalone) instead of
   one combined template.
- Verified after fixing: "I have an exam tomorrow and I am such a
  failure, I always mess everything up" now correctly selects
  `[emotional_validation, self_compassion, task_breakdown]`, and a
  fear-coded message ("my heart is racing... something terrible is about
  to happen") correctly selects `[emotional_validation, grounding]` and
  the reply naturally opens with a grounding pause.

**Known limitation, stated plainly:** same caveat as the risk keyword
list -- this is a hand-written, inspectable starting point, not a
validated set of psychological rules. It should be revisited once there's
real evaluation data on which strategies actually help, per the
briefing's own emphasis on not overclaiming clinical rigor.

**Operational note (not a bug, just reality):** OpenRouter's free tier
for `openai/gpt-oss-20b:free` is a shared pool and gets rate-limited
under load -- during testing, the main conversational reply call
occasionally took 20-30+ seconds due to the provider's retry-after
backoff. This only affects the main reply (which still benefits from
retrying rather than failing fast); the risk-check call already fails
fast by design (previous batch). Worth watching if this becomes a
recurring UX problem -- the fix would be adding a paid OpenRouter key or
switching models, not a code change.

---

## 2026-08-21 — Swapped emotion classifier to GoEmotions

**What:** Replaced the 7-Ekman-emotion classifier
(`j-hartmann/emotion-english-distilroberta-base`) with a GoEmotions-based
one (`SamLowe/roberta-base-go_emotions`, 27 categories + neutral).

**Why:** The basic Ekman set (anger, disgust, fear, joy, neutral, sadness,
surprise) was too coarse for mental-wellbeing language -- everything
sad-adjacent just came back as "sadness" at ~97% confidence regardless of
whether it was disappointment, grief, or something else. GoEmotions
categories (disappointment, nervousness, remorse, grief, annoyance,
embarrassment, etc.) map much more directly onto what people actually say
in this domain, and give the strategy engine more to work with than two
label checks.

**How:**
- GoEmotions is multi-label (a message can genuinely be both
  "disappointment" and "nervousness" at once), so the pipeline is
  configured with `function_to_apply="sigmoid"` instead of the default
  softmax -- softmax would force all label probabilities to sum to 1, as
  if only one emotion could ever be true, which is the wrong model for
  this taxonomy.
- No DB schema change needed -- `emotion_records.primary_emotion` is a
  plain string column, not constrained to a fixed enum.
- Expanded `strategy_service.py`'s emotion-matching from two hardcoded
  checks (`== "fear"`, `== "sadness"`) to small sets:
  `{fear, nervousness}` -> grounding, `{sadness, disappointment, grief}`
  -> behavioral activation, `{remorse, embarrassment}` -> self-compassion
  (in addition to the existing keyword-based self-critical check).

**Where:** `app/services/emotion_service.py` (model name + sigmoid),
`app/services/strategy_service.py` (emotion sets)

**Tested end-to-end after the swap:** "I have an exam tomorrow and I feel
like I am failing at everything" now correctly comes back as
`disappointment (0.75)` with `sadness (0.23)` as secondary -- a much more
precise read than the old model's generic `sadness (0.97)` -- and still
correctly drives `[emotional_validation, cognitive_reframing,
task_breakdown]`. The fear/grounding path was re-verified unchanged
(`fear 0.90` -> `[emotional_validation, grounding]`).

**Same caveat as before:** this is still a starting choice, not a
validated taxonomy decision -- worth comparing against alternatives once
there's real evaluation data, per the briefing's own model-selection
principle (don't default to the first option without comparing
accuracy/size/speed/suitability).

---

## 2026-08-21 — Real auth (JWT) + fixed an ownership security gap

**What:** `POST /api/auth/login` issuing JWTs, and a rework of every
conversation/message/chat/user route to derive the acting user from the
token instead of trusting an ID in the URL.

**Why:** Two things needed doing together. First, users had hashed
passwords sitting in the DB with no way to actually log in. Second --
more important -- every existing route trusted whatever `user_id` or
`conversation_id` was in the URL path with **no check that it belonged to
the caller**. Anyone who obtained or guessed a UUID could read or delete
someone else's conversations and messages. Bolting JWT on top of that
without fixing it would have been pointless, so this batch closes both at
once.

**How:**
- `app/core/security.py` -- `create_access_token`/`decode_access_token`
  (PyJWT, HS256, 7-day expiry, secret from `JWT_SECRET_KEY` in `.env`,
  generated fresh with `secrets.token_urlsafe(32)` -- never reused from
  anywhere else).
- `app/api/deps.py` -- two shared dependencies:
  - `get_current_user` -- validates the Bearer token, loads the user, 401
    on anything wrong (missing/expired/garbage token, deleted user).
  - `get_owned_conversation` -- loads a conversation by ID *and* checks
    `conversation.user_id == current_user.id`, raising **404** (not 403)
    on mismatch, so a guessed ID doesn't even confirm another user's
    conversation exists.
- Route changes:
  - `POST /api/users` stays public (signup). `GET/DELETE /api/users/{id}`
    replaced with `GET/DELETE /api/users/me` -- no more passing an
    arbitrary user id at all.
  - `POST/GET /api/users/{user_id}/conversations` replaced with
    `POST/GET /api/conversations`, scoped to the token's user --
    `user_id` is never read from client input anymore, only from the
    verified token.
  - `conversations/{id}`, `conversations/{id}/messages`, and
    `conversations/{id}/chat` all now depend on `get_owned_conversation`
    instead of a raw `conversation_id` + manual lookup, so the ownership
    check can't accidentally be skipped in any one of them.

**Where:** `app/core/security.py`, `app/api/deps.py` (new),
`app/api/routes/auth.py` (new), `app/schemas/auth.py` (new),
`app/api/routes/{users,conversations,messages,chat}.py` (all reworked)

**Tested end-to-end against the real Neon DB:** registered two users,
logged in as both, confirmed wrong password -> 401, no token -> 403,
garbage token -> 401. Created a conversation as user A, then confirmed
user B gets **404** trying to read it, **404** trying to chat in it, and
user A can still read/list it normally. This is the test that actually
matters here -- it proves the isolation bug is fixed, not just that
login works.

**Not done yet:** refresh tokens / logout / token revocation (a 7-day
JWT with no revocation list is a reasonable MVP tradeoff, not a final
security posture), rate limiting on login (no lockout after repeated
failed attempts yet).

---

## 2026-08-21 — Frontend scaffold: auth + home + chat

**What:** A Vite + React + TypeScript frontend (`frontend/`) with a
login/signup screen, a home screen (start chat / recent conversations),
and the chat screen -- the first slice of the UI wired to the real
backend, not mocked data.

**Why:** The backend had a working, tested API with no way to actually
use it as an end user. This proves the whole stack end-to-end in a real
browser, not just via curl.

**How:**
- Chose React/TS over the briefing's "simple frontend for MVP" note --
  the actual designs are a genuine multi-screen SPA (bottom nav, chat,
  voice, check-in, patterns, settings) with real client state, which
  doesn't fit a static-page approach anymore now that there's a real
  auth+chat API behind it.
- Plain CSS with custom properties (`index.css`) for design tokens
  (cream background, dark teal primary, coral accent, serif headings)
  instead of a UI framework -- the design is custom enough that a
  component library wouldn't save much and would fight the look.
- `src/api/client.ts` -- typed fetch wrapper, stores the JWT in
  `localStorage`, attaches `Authorization: Bearer` automatically, throws
  a typed `ApiError` with the backend's `detail` message on failure.
- `src/auth/AuthContext.tsx` + `ProtectedRoute` -- loads the current
  user from a stored token on app start, redirects to `/login` if
  there isn't one or it's invalid.
- Three screens: `LoginPage` (combined login/signup toggle -- full
  parity with the design's separate 2-step consent screen is a later
  pass), `HomePage` (start chat, recent conversations list),
  `ChatPage` (message thread, optimistic user-message display, shows
  the detected emotion/risk/strategies as a small signals line -- a
  rough stand-in for the design's "Session context" panel).

**Where:** `frontend/src/api/`, `frontend/src/auth/`,
`frontend/src/pages/`, `frontend/src/components/ProtectedRoute.tsx`

**Bug found and fixed while testing in a real browser (Playwright,
`chromium-cli` wasn't available so used Playwright directly):** signup
silently failed on first attempt -- the backend had **no CORS
middleware**, so the browser's preflight `OPTIONS /api/users` request
got a 405 and the real `POST` never fired. This didn't show up in any
of our earlier curl-based testing because curl doesn't send CORS
preflight requests -- only real browsers do. Added `CORSMiddleware` to
`main.py` with an env-configurable `CORS_ORIGINS` list. Also fixed a
smaller cosmetic bug found in the same pass: the chat screen's "Loading
conversation..." label could linger next to an already-rendered message
if the user sent a message before the initial history fetch resolved.

**Tested end-to-end in a real headless browser against the live
backend + Neon DB + OpenRouter:** signed up, logged in, landed on Home,
started a new chat, sent a real message, and watched the actual reply
render with the correct emotion/risk/strategy signals shown
(`disappointment · risk level 1 · emotional_validation,
cognitive_reframing, task_breakdown`) -- confirming the whole pipeline
from browser to LLM and back with no mocking anywhere. Screenshots
taken at each step; zero console errors.

**Not done yet:** matching the actual design screens pixel-for-pixel
(bottom nav, voice screen, check-in, patterns/insights, settings, the
dedicated crisis-override screen styling -- risk-3 replies currently
render as a normal assistant bubble rather than the design's distinct
dark safety screen), the eco-anxiety "in development" placeholder.

---

## 2026-08-21 — Applied the color_structures.md design system + responsive pass

**What:** Replaced the frontend's improvised color tokens with the exact
palette from `color_structures.md` (a design system doc the user wrote:
hue-as-meaning ramps, accessibility-checked pairings, per-screen color
assignments, and explicit rules), applied it to all three existing
screens, built the dedicated Safety/support card styling this system
was clearly designed for, and verified responsiveness across mobile/
tablet/desktop viewports.

**Why:** The doc is a real, specific design system (not just "make it
look nice") -- it assigns exact hex values per screen, defines
accessibility-checked text/background pairings, and states explicit
rules (ember is safety-only, no red/green mood verdicts, research
metadata stays ink-grey and monospaced, max 2-3 accent hues per
screen). Following it precisely matters more than my own earlier
color guesses.

**How:**
- `index.css` rewritten with every ramp as a named CSS custom property
  (`--paper-*`, `--ink-*`, `--green-*`, `--clay-*`, `--moss-*`,
  `--night-*`, `--signal-*`, `--ember-*`, `--data-*`), matching the
  doc's own naming so the mapping from doc to code is traceable.
- `LoginPage` -> "01 Welcome": paper-raised gradient surface, ink-primary
  heading, ink-secondary body, a small clay-mark accent rule under the
  heading, green-base primary button.
- `HomePage` -> "03 Home": paper-app surface, green-base chat tile.
  (Eco card / mood-active / trend-point colors from the doc aren't
  applied yet since those UI elements -- environmental check-in, mood
  picker, trend chart -- don't exist yet.)
- `ChatPage` -> "04 Text chat": paper-raised surface, white AI bubble,
  green-base person bubble (the doc's per-screen color for the user's
  own outgoing bubble, distinct from the green="assistant" meaning
  higher up -- it's a UI convention for "your own message," not a
  contradiction). The signals line is now `font-mono` + `ink-quiet`,
  per the doc's explicit rule that research metadata must stay
  ink-grey and monospaced, never colored.
- **New**: a dedicated Safety/support card ("10 Safety / support" in
  the doc) for risk-level-3 replies -- night-support dark background,
  ember-action left border, ember-heading eyebrow label ("SUPPORT
  MODE"), night-text heading, and the doc's specific safety-body color
  (#A9B8B4). This closes the gap flagged in the last entry ("risk-3
  replies currently render as a normal assistant bubble").
  **Known limitation, stated in a code comment**: this flag is
  client-side session state, set only when a chat response arrives.
  Reloading an older conversation won't show a past safety reply with
  this styling, because `GET /messages` doesn't yet return risk data
  per message -- only the just-received turn is known to be safety-
  flagged. Fixing that properly means joining risk data into the
  message list endpoint, which is a separate backend task.
- Responsiveness: switched fixed pixel container widths to
  `min(100%, Npx)` and `clamp()` padding so layouts fill narrow screens
  and cap at a readable width on wide ones, and fixed a flexbox
  overflow gotcha (`min-width: 0` on the chat input, since flex items
  default to `min-width: auto` and can overflow their container).

**Where:** `frontend/src/index.css`,
`frontend/src/pages/{LoginPage,HomePage,ChatPage}.tsx`

**Tested in a real browser at three viewport sizes** (375x800 mobile,
768x1024 tablet, 1440x900 desktop), each running its own full signup ->
home -> new chat -> crisis message flow: confirmed the Safety card
renders correctly and distinctly from a normal bubble at every size,
layouts stay centered and readable with no overflow or breakage, and
zero console errors across all nine screenshots.

**Not done yet:** eco/moss (environmental thread), voice/night screen,
check-in data-hue screens, settings, about -- none of those screens
exist yet, so their assigned colors from the doc aren't applied
anywhere yet either.

---

## 2026-08-21 — Welcome email on signup

**What:** A best-effort welcome email sent via Gmail SMTP when a new
account is created.

**Why:** Requested as a signup nicety -- confirms the account exists
and gives a first, on-brand touchpoint.

**How:**
- Originally asked for "Node mailer" -- corrected to `smtplib`
  (Python's built-in email library) since Nodemailer is Node.js-only
  and our backend is Python.
- Tried `fastapi-mail` first; its install pulled a `starlette` version
  incompatible with our pinned FastAPI, breaking the backend's
  environment. Removed it and went with `smtplib` directly instead --
  zero new dependencies, so this exact class of conflict can't recur.
  Real incident, not hypothetical: while cleaning up the broken install,
  a stray command (missing the `cd`+`venv activate` prefix, since shell
  state doesn't persist between separate tool calls) accidentally hit
  the user's unrelated general-purpose venv instead of the project's,
  uninstalling a `starlette` version that an unrelated `streamlit`
  project of theirs depended on. Caught via `pip check`, fixed by
  reinstalling the exact original pinned version; `streamlit` confirmed
  importable again afterward.
- `app/services/email_service.py` -- `send_welcome_email()` never
  raises; missing SMTP config logs a warning and no-ops, a send failure
  logs and swallows the exception. Account creation must never depend
  on email delivery succeeding.
- Wired into `POST /api/users` via FastAPI's `BackgroundTasks`, so the
  email is sent after the response goes out -- signup latency isn't
  affected by SMTP round-trip time.
- Config: `SMTP_HOST`/`PORT`/`USERNAME`/`PASSWORD`/`MAIL_FROM`, all with
  safe empty-string defaults so the app still boots without them
  configured (unlike `DATABASE_URL`, which is genuinely required).

**Where:** `app/services/email_service.py`, `app/api/routes/users.py`,
`app/core/config.py`

**Tested:** called `send_welcome_email` directly against the real Gmail
account (app password, not the real Gmail password) -- completed with
no warnings or exceptions logged, consistent with a successful send.
Confirmed the backend's own venv (`fastapi`, `starlette`, `pydantic`,
etc.) matches `requirements.txt` exactly after the cleanup.

**Not done yet:** email verification gating (currently signup succeeds
regardless of whether the email arrives -- there's no "confirm your
email before logging in" flow, which wasn't asked for and would be a
separate, bigger feature if wanted later).

---

## 2026-08-21 — Check-ins, insights aggregation, and data export

**What:** Three backend pieces requested together, needed to support
screens 06 (Wellbeing check-in), 09 (Patterns/insights), and 11
(Settings' "Download my data" row).

**Why:** These were the remaining gaps between what's built and the
full 12-screen design the user shared (which matches
`color_structures.md`'s per-screen list exactly). Scoped to just what
those screens need -- not a general-purpose settings/preferences
system, since nothing else (retention policy enforcement, quiet hours,
memory toggle) has real backend behavior to control yet.

**How:**
- **Check-ins** (`check_ins` table): 5 integer sliders (mood, stress,
  energy, social_connection, overall_wellbeing), each DB-constrained to
  0-100. Stored as plain numbers -- the frontend maps them to the
  design's worded endpoints ("Low".."Bright" etc.), matching the design
  note "worded as descriptions rather than scores." `POST/GET
  /api/check-ins`, indexed on `(user_id, created_at)` for the trend
  query.
- **Insights aggregation** -- no new input data, just queries over what
  the chat pipeline already writes:
  - `GET /api/insights/mood-trend?days=14` reads straight from
    check-ins (that's literally what those sliders are for).
  - `GET /api/insights/emotional-themes?days=14` is a real SQL
    aggregation: joins `emotion_records -> messages -> conversations`,
    filters by the current user, groups by `primary_emotion`, orders by
    count. This is the first place in the project doing a genuine
    multi-table join for a feature, not just CRUD.
- **Data export** -- `GET /api/users/me/export` returns the user's
  profile, every conversation with its full message history (a new
  `list_all_messages_for_conversation`, unbounded, unlike the
  last-20-messages read the chat pipeline uses), and all check-ins, as
  one JSON document.

**Where:** `app/models/check_in.py`,
`app/database/repositories/check_in_repository.py` (new),
`app/database/repositories/emotion_repository.py` (added
`top_emotional_themes_for_user`),
`app/database/repositories/message_repository.py` (added
`list_all_messages_for_conversation`), `app/schemas/{check_in,insights}.py`,
`app/api/routes/{check_ins,insights}.py` (new),
`app/api/routes/users.py` (export endpoint)

**Tested end-to-end against the real Neon DB:** created check-ins,
confirmed out-of-range values (mood=101) correctly rejected with 422,
confirmed mood-trend returns them in order. Sent a real chat message
("I feel really disappointed in myself lately"), confirmed
emotional-themes correctly surfaced `disappointment` from it via the
join query. Confirmed export returns the full nested structure
correctly. **Also re-verified isolation** on all three new endpoints
with a second user -- empty check-ins, empty themes, empty export --
since none of these take a user-supplied ID (everything derives from
the authenticated token), but that's exactly the kind of assumption
worth actually checking rather than trusting by construction.

**Not done yet:** the rest of Settings (memory/retention toggles have
no backend behavior yet since there's no memory system), the
environmental check-in (deferred), voice (deferred).

---

## 2026-08-21 — Real `@media` breakpoints for the frontend

**What:** Converted the three page components from inline `style={}`
objects to CSS files with actual `@media` breakpoints, and used those
breakpoints to change layout, not just scale it.

**Why:** The previous responsive pass used `min()`/`clamp()` inside
inline styles, which fluidly scales a single layout but can't do
anything React inline styles fundamentally can't do -- contain a media
query. The user asked for real media queries, which meant this was a
genuine gap, not a nice-to-have: inline `style` attributes have no
mechanism for conditional CSS based on viewport width at all.

**How:**
- `LoginPage.css`, `HomePage.css`, `ChatPage.css` -- one stylesheet per
  page, imported directly (Vite handles plain CSS imports out of the
  box, no CSS-modules setup needed for this). Same design tokens
  (`var(--green-base)` etc.) as before, just as CSS classes instead of
  inline objects.
- Breakpoints at 700px and 1024-1100px (component-specific, not one
  global set) with actual layout changes, not just size scaling:
  - **Home**: recent conversations go from a stacked list (mobile) to
    a 2-column grid (tablet, >=700px) to a 3-column grid (desktop,
    >=1100px).
  - **Chat**: bubble `max-width` tightens from 80% (mobile) to 70%
    (tablet) to 60% (desktop) -- on a wide screen, a bubble that's 80%
    of the container makes for uncomfortably long lines, so the cap
    gets stricter as the container gets wider, not looser.
  - **Login**: card grows from 400px to 440px to 460px max-width with
    proportionally more padding, since there's genuinely more room to
    use on larger screens.
- Removed the now-unused `--content-width` custom property left over
  from the prior inline-style approach.

**Where:** `frontend/src/pages/{LoginPage,HomePage,ChatPage}.css` (new),
`frontend/src/pages/{LoginPage,HomePage,ChatPage}.tsx` (switched
`style` to `className`), `frontend/src/index.css` (cleanup)

**Tested at three real viewport sizes** (375/768/1440px) with a fresh
signup + 3 conversations created at each size: confirmed Home actually
renders 1/2/3 columns respectively (not just resized spacing), and Chat
bubbles are visibly narrower relative to the container at each larger
breakpoint. Zero console errors.

---

## 2026-08-22 — Check-in and Patterns screens, wired to real backend data

**What:** Screens 06 (Wellbeing check-in) and 09 (Patterns/insights)
from the design, plus a shared bottom nav (Home / Check-in / Patterns)
across Home, Chat, and both new screens so they're actually reachable.

**Why:** The backend work from two batches ago (check-ins, mood-trend,
emotional-themes) had no UI in front of it yet.

**How:**
- **Check-in** (`CheckInPage`): 5 range sliders (0-100), each with its
  own hue matching the design (`--data-mood`, `--data-stress`,
  `--data-energy`, `--data-social`, green for overall). A word-mapping
  helper (`lib/checkInWords.ts`) converts the raw 0-100 value to one of
  5 words per dimension (e.g. mood 0-20 -> "Low" .. 80-100 -> "Bright")
  -- the number itself is never shown, matching the design's "worded as
  descriptions rather than scores" note. Posts to `POST /api/check-ins`
  on save.
- **Patterns** (`PatternsPage`): a 7/14/90-day range toggle, a hand-rolled
  inline SVG line chart (no charting library -- a handful of points on
  a fixed viewBox, not worth a new dependency) plotting mood and stress
  from `GET /api/insights/mood-trend`, with the latest point on each
  line marked in clay per the design ("latest point"). Emotional themes
  render as tags from `GET /api/insights/emotional-themes`. Both cards
  have real empty states ("no check-ins yet", "no conversations yet")
  rather than just blanking out.
- **`BottomNav`** component (Home/Check-in/Patterns, active-state
  highlighting via the current route) added to Home, Chat, Check-in,
  and Patterns -- this is also what makes the two new screens reachable
  at all; without it there was no navigation path to them.
- Same pattern as the last responsive batch: CSS files with real
  `@media` breakpoints (Check-in cards go single-column -> 2-column
  grid at tablet; Patterns' mood-trend and themes cards go stacked ->
  side-by-side at tablet).

**Where:** `frontend/src/pages/{CheckInPage,PatternsPage}.tsx` (new)
+ matching `.css` files, `frontend/src/lib/checkInWords.ts` (new),
`frontend/src/components/BottomNav.tsx` (new), `frontend/src/api/client.ts`
(added check-in/insights calls), `frontend/src/api/types.ts` (added
types), `frontend/src/App.tsx` (new routes)

**Tested end-to-end in a real browser against the live backend:**
signed up, saved multiple check-ins with distinct slider values,
confirmed the word labels update live as sliders move (e.g. mood=20 ->
"Heavy", mood=90 -> "Bright"), sent a real chat message, then confirmed
Patterns correctly shows: a 3-point mood/stress line with the right
geometry (verified the actual SVG path coordinates match the expected
math for the saved values), the emotional theme tag from the chat
message, and nav active-state highlighting on every screen. Zero
console errors across all screens.

**Test-script note, not an app bug:** a generic Playwright
`text=Patterns` selector intermittently failed to trigger navigation
after several prior interactions on the page; switching to a specific
`.bottom-nav-item` locator fixed it immediately -- this was test
tooling fragility, not the app failing to navigate (confirmed by
checking `page.url()` directly, which showed the click was simply not
landing via the looser selector).

---

## 2026-08-22 — Desktop 3-pane chat shell (sidebar + chat + session context)

**What:** At desktop widths (>=1100px), the Chat screen switches from
the single scaled-up column (previous responsive batches) to the
actual 3-column shell from the original desktop design references:
a left sidebar (new conversation, conversation list, link to Patterns)
and a right "Session context" panel (signals, memory, safety,
environmental thread), with the chat thread in the middle.

**Why:** The user pointed out this was a real, separate desktop layout
in the original design references, not just a wider version of the
mobile layout -- correctly. Everything up to this point resized bubble
widths and container max-widths at breakpoints, but never actually
changed the app's information architecture at desktop width the way
the reference design does.

**How:**
- `ChatPage` now renders three siblings unconditionally
  (`.chat-sidebar`, `.chat-main`, `.chat-context`) -- the sidebar and
  context panel are `display: none` below 1100px and become a CSS grid
  (`240px minmax(0,1fr) 280px`) above it. Same page, same data, just a
  different arrangement of it -- no separate desktop-only fetch logic.
- Sidebar: reuses `listConversations`/`createConversation` (already in
  the API client), shows the active conversation highlighted, and a
  link to `/patterns`. No links to Settings/About since those pages
  don't exist yet -- a dead link would be worse than no link.
  Bottom nav is hidden at this width since the sidebar covers Home
  (via its own conversation list) and Patterns.
- Session context panel, one card per design section, **not
  uniformly real**:
  - "Signals in this conversation" -- **real**, built from the same
    `ChatResponse` already used for the mono signals line (refactored
    to keep the full result in state instead of just a formatted
    string, so both views read one source of truth).
  - "Safety monitoring active" -- **real** static copy, honest since
    risk detection genuinely runs on every message.
  - "Sol remembers" and "Environmental thread" -- **explicit stubs**
    ("still in development"), matching the same honesty standard
    already applied to eco-anxiety earlier -- these depend on
    long-term memory and eco-anxiety detection, neither of which
    exist yet. Showing fabricated content in these cards would have
    been a worse outcome than an honest placeholder.

**Where:** `frontend/src/pages/ChatPage.tsx`,
`frontend/src/pages/ChatPage.css`

**Tested at three real viewport sizes against the live backend:**
confirmed via `.isVisible()` checks (not just eyeballing) that the
sidebar/context panel are hidden at 375px and 768px and only appear at
1440px, with mobile's layout pixel-identical to before. At desktop, the
Signals panel showed real tag chips (`DISAPPOINTMENT`, `SADNESS`,
`ANNOYANCE`) matching the actual emotion classification for the
message sent during the test. Zero console errors across all three
sizes.

---

## 2026-08-22 — Settings screen, safety-card reload fix, consent gate

**What:** Three items from the running gap list, done together: a real
Settings screen (export/delete), fixing the safety card so it survives
a reload instead of only showing within the session it occurred in,
and a proper 2-step consent screen gating first access to the app.

**Why:** These were the three highest-value remaining gaps that didn't
require new deferred features (voice, memory, eco-anxiety) to build on
top of.

**Safety-card reload fix (backend + frontend):**
- `MessageOut` gained an optional `risk_level` field. `GET
  /conversations/{id}/messages` now fetches risk levels for the
  returned messages (`risk_repository.get_risk_levels_for_messages`, a
  batched `WHERE message_id IN (...)` query) and attaches them via
  `model_copy(update=...)` -- risk records exist only on **user**
  messages, so the frontend flags the **following** assistant message
  (the one immediately after a risk>=3 user message) as the safety
  card, not the message carrying the score itself.
- `ChatPage`'s history-load effect now derives `safetyMessageIds` from
  this data in addition to the current session's just-received turn.
- **Verified with an actual reload**, not just code review: sent a
  crisis message, confirmed the safety card rendered, reloaded the
  page, confirmed it was still there -- this was the specific gap
  called out in an earlier dev log entry, now closed.

**Settings screen** (`SettingsPage`): wires up backend endpoints that
already existed but had no UI --
`GET /users/me/export` (triggers a real browser file download via a
Blob + object URL, not a fake button), `DELETE /conversations/{id}`
(per-row delete in an "Erase" section), `DELETE /users/me` (account
deletion, confirmed via `window.confirm`, logs out and redirects on
success). Destructive actions styled in clay per the design's
"clay strictly for destructive rows" rule. No links to About/research
since that page doesn't exist -- a dead link is worse than none.

**Consent screen** (`ConsentPage`): the actual 2-step "Before we begin"
screen from the design (what gets processed / voice is optional / you
stay in control), checkbox-gated Continue button. Acceptance is
tracked per-user in `localStorage` (`lib/consent.ts`) -- `ProtectedRoute`
redirects to `/consent` if the current user hasn't accepted yet, and a
separate `RequireAuth` guard (auth-only, no consent check) covers the
consent route itself so it can't redirect to itself in a loop.

**Process note, not a feature, but important:** while fixing a type
error, discovered that `npx tsc --noEmit` (used for "clean compile"
checks in every prior frontend batch this session) was resolving to
the **root** `tsconfig.json`, which has `"files": []` and only project
references -- meaning it likely wasn't actually type-checking app code
this whole time. Re-ran the entire codebase with the correct command
(`npm run build`, which is `tsc -b && vite build`) after fixing the one
real error this surfaced; nothing else was hiding. Using `npm run
build` for all future verification instead of ad-hoc `tsc` calls.

**Tested end-to-end against the live backend, all in one Playwright
run:** signup correctly lands on `/consent` (not Home), Continue stays
disabled until the checkbox is checked, reloading after accepting skips
consent, a crisis message's safety card survives a full page reload,
data export triggers a real file download, and conversation delete
works with the correct confirmation message. Zero console errors.

---

## 2026-08-22 — Home page enrichment, environmental placeholder, chat chips

**What:** Closed the gap between Home and the design references (which
show a much richer Home than what existed: quick mood picker, 3 action
buttons, mini mood trend, themes, environmental card, reminder card),
finally built the environmental check-in as an actual placeholder page
(promised at the very start of the project, never actually built as a
page until now), and added quick-reply suggestion chips to Chat.

**Why:** The user shared the full design set again and asked for the
UI to match it. Home was the single biggest, most-repeated gap across
every reference image.

**How:**
- **Home** rewritten with: a 5-button quick mood picker (Low/Heavy/
  Steady/Light/Good); a disabled-styled "Start voice chat" button
  ("Coming soon" -- honest about the deferred feature rather than
  hiding the gap); a `Sparkline` component (new, single-line, reused
  for Home's compact mood trend -- Patterns' own two-line mood+stress
  chart was left untouched since it already worked and didn't need
  the abstraction); themes tags and environmental card, all pulling
  from the same `getMoodTrend`/`getEmotionalThemes` endpoints already
  built for Patterns. Layout splits into main/side columns at
  `>=900px`, stacks on mobile.
- **Quick mood -> Check-in flow**: tapping a quick mood does **not**
  silently submit a check-in with fabricated values for the other 4
  dimensions (mood/stress/energy/social/overall are all
  non-nullable in the DB) -- it navigates to `/check-in?mood=70` and
  `CheckInPage` reads that query param to pre-fill just the mood
  slider, leaving the rest at neutral defaults for the user to
  actually set themselves.
- **Environmental placeholder** (`EnvironmentalPage`): a calm,
  moss-colored "still in development" card, linked from Home's
  environmental card. This is the "in development" page promised
  during the very first conversation about scoping the eco-anxiety
  feature out -- it existed only as a stubbed sidebar card in Chat
  until now, never as an actual reachable page.
- **Chat quick-reply chips**: "How am I feeling?" / "I'm not sure
  where to start" / "I'm not okay" -- fill the input on click rather
  than auto-sending, so the user can edit before sending. Dropped the
  design's "I'd rather talk about the planet" chip since it implies
  the eco-anxiety feature exists.

**Where:** `frontend/src/pages/HomePage.tsx` + `.css` (rewritten),
`frontend/src/pages/EnvironmentalPage.tsx` + `.css` (new),
`frontend/src/components/Sparkline.tsx` (new),
`frontend/src/pages/CheckInPage.tsx` (query-param mood preset),
`frontend/src/pages/ChatPage.tsx` + `.css` (suggestion chips),
`frontend/src/App.tsx` (new `/environmental` route)

**Tested end-to-end against the live backend at both mobile and
desktop widths:** quick-mood tap correctly lands on `/check-in?mood=70`
with the mood slider pre-set to 70 (checked the actual input value,
not just that navigation happened); environmental card correctly
routes to the new placeholder; chat chip correctly fills the input
field with its exact text. Separately verified with a user that had
real check-ins and a real chat message that Home's Mood trend sparkline
and Themes tags render actual data (a rising 30->75 line, a real
`disappointment` tag) rather than only checking the empty states.
Zero console errors across all screenshots.

---

## 2026-08-24 — Top nav bar, real 3-column Home grid, computed header copy

**What:** The user shared a comparison against a Claude-Design-generated
mockup of Home and asked for it specifically: a top nav bar (brand +
tabs + badge) instead of bottom tabs at desktop widths, a proper
3-column card grid, and a time-aware, data-driven header (greeting,
date, last check-in, a real mood-trend insight) instead of static text.

**How:**
- `BottomNav` now renders a brand mark (`☀ Sol`) and a "Research
  prototype" badge alongside the nav items, both hidden on mobile
  (`display: none` by default) and shown only at `>=900px`. At that
  same breakpoint the nav itself switches from `position: sticky;
  bottom: 0` with a top border to `position: sticky; top: 0` with a
  bottom border and `order: -1` -- which visually moves it above the
  page's other content **without changing where `<BottomNav />` sits
  in the JSX**, since each page already renders it last; making the
  page's root container `display: flex; flex-direction: column` is
  the only other change needed per page. Applied consistently to
  Home, Check-in, Patterns, and Settings so the whole app (not just
  Home) gets the same top-bar treatment on desktop -- Chat keeps its
  own separate sidebar-based desktop layout and hides this nav
  entirely there, unchanged.
- `HomePage`'s grid rebuilt with named `grid-template-areas` (mood,
  env, trend, conversations, themes, reminder) instead of the previous
  main-column/side-column split -- a real `1.6fr 1fr 1fr` two-row grid
  at `>=900px` that keeps columns aligned between rows, single column
  on mobile.
- `lib/homeCopy.ts` (new) -- `timeOfDayGreeting()`, `dateLine()`,
  `relativeTime()`, and `moodTrendCaption()`. The mood-trend caption is
  a genuine computed comparison (average of the recent half of the
  window vs. the earlier half, mirrored in a small local function), not
  copied flavor text from the mockup -- it returns `null` (renders
  nothing) when there isn't enough data to say anything meaningful,
  rather than fabricating an insight.
- Hover/transition polish added to cards, buttons, and conversation
  rows (subtle lift + shadow/border-color change) -- addresses the
  "make it interactive and engaging" part of the ask specifically.

**Where:** `frontend/src/components/BottomNav.tsx` + `.css`,
`frontend/src/pages/HomePage.tsx` + `.css` (rewritten),
`frontend/src/lib/homeCopy.ts` (new), `frontend/src/pages/{CheckInPage,
PatternsPage,SettingsPage}.css` (flex-column root, one line each)

**A real bug found and fixed, and a false alarm correctly ruled out
rather than "fixed" blindly:**
- **Real bug**: the sticky nav's `order: -1` alone wasn't enough to
  give it a sensible desktop position without also making each page's
  root a flex container -- fixed by adding `display: flex;
  flex-direction: column` to all four pages sharing `BottomNav`.
- **False alarm**: an initial screenshot appeared to show the mobile
  nav overlapping the last card's text, which looked like a spacing
  bug. Rather than guessing at a fix, dumped actual `getBoundingClientRect`
  values and scrolled programmatically to the true bottom of the page --
  confirmed the "overlap" only exists mid-scroll (expected, standard
  behavior for any sticky bottom bar, identical to how every mobile
  app's tab bar works) and fully clears with room to spare once
  scrolled to the actual end of the content. No fix was needed for
  that part; a small `margin-bottom: 80px` on the grid was kept anyway
  as a deliberate, generous clearance buffer.

**Tested at mobile (375px) and desktop (1440px) across Home, Check-in,
Patterns, Settings, and Chat:** nav position/contents verified via
actual `boundingClientRect`/`isVisible()` checks (not just screenshots)
at both sizes; confirmed Chat's separate desktop sidebar/nav-hiding
behavior is unaffected. Zero console errors across the whole pass.

---

## 2026-08-24 — Fixed pages floating as narrow islands on real desktop widths

**What:** Settings, Check-in, Patterns, and Home widened and
restructured so they actually use a real desktop monitor's width,
instead of a fixed-pixel column centered with large empty gutters on
either side.

**Why:** User feedback (checked against my own earlier screenshots, and
they were right): Settings in particular was capped at 760px with no
further increase at any breakpoint, meaning roughly 700px+ of empty
space split across both sides on a 1440-1920px screen. That's a real
layout defect, not a style preference -- a page that looks like a
narrow strip floating in a sea of background reads as broken/unfinished
regardless of how the strip itself is styled.

**How:**
- **Settings restructured into two real columns** at desktop (privacy/
  data + delete-account on the left, per-conversation erase on the
  right) instead of one narrow stacked list -- content reorganized to
  use the width, not just stretched wider.
- **Check-in** goes to 3 columns at desktop (was capped at 2, with a
  max-width that stopped increasing past 1100px).
- **Patterns'** chart card also gets visually larger (taller SVG) at
  the widest breakpoint, so the reclaimed width goes toward making the
  focal chart more prominent, not just wider whitespace inside the
  same card.
- **All four pages switched from fixed pixel `max-width` caps to
  `max-width: min(92vw, 1700px)`** -- scales with the actual viewport
  instead of hard-stopping at a number picked for a specific screen
  size. First pass used bigger fixed numbers (1200-1400px) and was
  still visibly narrow at a real 1920px width when checked; the
  viewport-relative version is what actually closed the gap.
- Added hover states across the newly-touched interactive elements
  (settings rows, conversation rows, check-in submit, patterns range
  buttons) while in there.

**Where:** `frontend/src/pages/{SettingsPage,CheckInPage,PatternsPage,
HomePage}.css`, `frontend/src/pages/SettingsPage.tsx` (two-column
markup restructure)

**Tested at a real 1920x1000 desktop resolution** (not just 1440,
since that's what the user's own screenshots were taken at) across all
four pages -- confirmed via screenshots that the top nav and content
now span close to the full width with no stranded-narrow-column
effect, then re-verified mobile (375px) was completely unaffected by
these changes. Zero console errors.

---

## 2026-08-24 — Journaling, guided exercises, always-visible crisis page

**What:** Audited the user's 10-item feature list against what's built;
built the three required items that were missing (of the 6 marked
required -- mood tracking, privacy/settings, and onboarding/consent
were already done): journaling, a static guided-exercises library, and
a permanent "Get Help Now" crisis page. Left the 4 optional items
(progress summary -- already effectively covered by Patterns,
psychoeducation library, goal/habit tracker, trusted-contact
quick-access) for a future batch rather than assuming scope.

**Journaling** (`journal_entries` table + full CRUD):
- Deliberately **not** run through the emotion/risk/strategy pipeline
  at all -- no classification, no LLM involvement, pure private
  storage. This matches the spec's explicit framing ("private,
  reflective space, separate from chat") and the actual therapeutic
  value of CBT journaling, which depends on the space feeling
  unmonitored. Worth being explicit about as a tradeoff: a genuinely
  concerning entry written here would not be flagged the way the same
  words in chat would be.
- Backend: standard model/migration/repository/schema/routes pattern,
  with a new `get_owned_journal_entry` dependency mirroring
  `get_owned_conversation`.
- Frontend: built as a real master-detail layout from the start (list
  + editor side by side at `>=900px`, two toggled screens on mobile)
  rather than making the narrow-single-column mistake again.

**Guided exercises library** (`lib/exercisesContent.ts`, no backend):
- Explicitly static, hand-written content -- box breathing, 4-7-8
  breathing, 5-4-3-2-1 grounding, physical grounding, a CBT thought
  record, and a cognitive-distortions checklist. No model in the loop
  at all for this content, per the spec's own safety reasoning (avoids
  any hallucination risk for exercise instructions).

**Crisis Help page** (`/crisis-help`):
- The one genuinely new architectural piece: this route is **public**,
  reachable with no login (added a link on the login screen itself),
  unlike every other route which requires auth. A permanent "Get help"
  pill was added directly into `BottomNav` -- always present regardless
  of which tab is active, not gated behind risk detection like the
  in-chat safety card.
- **Blocked on real data, not guessed:** the user's spec named specific
  helplines (Umang/Rozan) but I don't have verified current phone
  numbers for them, and the project's own standing rule is to never
  hallucinate crisis resources. Built with the same honest placeholder
  pattern already used elsewhere (`"[ Crisis line numbers not yet
  configured -- awaiting verified regional numbers ]"`) rather than
  guessing at real numbers.

**A real bug found and fixed along the way:** adding a 5th bottom-nav
item (Journal) plus the new "Get help" pill caused real overflow on a
375px phone -- confirmed via actual `scrollWidth` vs container-width
measurements (58px of content had nowhere to go, meaning "Settings"
was effectively unreachable, not just visually tight). Fixed by
tightening item padding/font-size on mobile specifically (desktop kept
more comfortable sizing) and adding a `mask-image` fade on the
scrollable nav strip as a safety net for any remaining overflow on
very narrow devices -- re-measured afterward: overflow dropped from
58px to 6px, and the earlier full checks (drive17) had shown a "0
entries" result for journal saves that also turned out to be test-
script timing, not real bugs, verified by dumping actual DOM state and
network responses rather than assuming either way.

**Where:** `backend/app/models/journal_entry.py` (+ repository, schema,
route, `deps.py` addition), `frontend/src/pages/{JournalPage,
ExercisesPage,CrisisHelpPage}.tsx` + `.css` (all new),
`frontend/src/lib/exercisesContent.ts` (new),
`frontend/src/components/BottomNav.{tsx,css}` (Journal item, Get-help
pill, mobile overflow fix), `frontend/src/pages/{HomePage,
LoginPage}.tsx` (new action buttons / crisis link), `App.tsx` (new
routes, one public)

**Tested end-to-end at both 375px and 1920px:** crisis-help reachable
both pre-login and from the nav; journal create/list verified via
actual network responses and DOM state (not assumed); exercises expand
correctly; nav overflow fix re-measured. Zero console errors across
the whole pass.

**Still open:** the 4 optional items from the list (progress summary,
psychoeducation library, goal/habit tracker, trusted contact), and the
real Umang/Rozan phone numbers for the crisis page.

## 2026-08-24 — Psychoeducation library, goal tracker, and an in-chat crisis "Grounding SOS"

Picked up 2 of the 4 remaining optional items (psychoeducation library,
goal/habit tracker) plus a genuinely new idea in place of the third
(trusted-contact quick-access): an interactive intervention that
auto-triggers at the moment a chat message crosses the crisis risk
threshold, instead of only showing the existing static safety card.

**Psychoeducation library** (`/articles`, frontend-only):
- Same static/hand-written pattern as the exercises library --
  `lib/articlesContent.ts`, no model in the loop. Five short articles:
  what anxiety is, how CBT thinking works, low mood vs. depression,
  what Sol is/isn't, and an eco-anxiety article (directly tied to the
  still-placeholder Environmental check-in feature).
- Master-detail layout (list + reader, same responsive pattern as
  Journal) rather than a single long scroll.

**Goal-setting / habit tracker** (`/goals`, full stack):
- New `Goal` + `GoalCompletion` tables (`goal_repository.py`,
  migration `f0c73a3b5be9`). A completion is a row per (goal_id, date)
  rather than a counter, so a 14-day streak strip can be read straight
  back out without any derived state.
- `POST /goals/{id}/toggle` flips *today's* completion idempotently
  (add or remove the row for today) -- the frontend does an optimistic
  update and reverts on failure.
- Framed deliberately as low-pressure: subtitle reads "missing a day
  doesn't reset anything," no streak-breaking language anywhere.

**Grounding SOS** (`components/GroundingSOS.tsx`, full stack) -- built
in place of trusted-contact quick-access, after discussing the design
with the user first:
- Auto-opens as a full-screen overlay the moment a *live* chat message
  (not a replayed history one) crosses the existing crisis risk
  threshold (`risk_level >= 3`), alongside -- not instead of -- the
  safety card already in the thread.
- Three steps: a 0-10 self-rated intensity slider, a 4-7-8 breathing
  animation (3 rounds, ~57s, evidence-based for down-regulating acute
  arousal), then the same slider again afterward.
- **Deliberately does not simulate reading the user's actual pulse or
  heart rate.** There's no sensor (no camera/mic access), so a fake
  biometric readout would be dishonest at exactly the moment honesty
  matters most. The "pulse comes down" is the user's own before/after
  self-rating next to a calming visual -- a real, evidence-based effect
  of paced breathing, honestly labeled as self-reported rather than
  measured. Confirmed this framing with the user before building it.
- A "Skip breathing" and a persistent "I need help now" link to
  `/crisis-help` are present on every step -- the exercise is never a
  gate in front of real help.
- Backend logging (`GroundingSession` table, `POST`/`PATCH
  /grounding-sessions`) records pre/post intensity and whether the
  user completed or bailed, for later research analysis -- but a
  failed log call never blocks the exercise itself from working.

**A real bug caught before it shipped:** the breathing circle's first
CSS approach grew *outward* on inhale (`scale: 1.4`), which visually
overlapped the "Round X of 3" label and the "Skip to the end" button
above/below it -- confirmed via a screenshot, not just reading the
CSS. Fixed by inverting the animation to shrink *inward* on exhale
(scale 1.0 -> 0.72) instead of growing outward on inhale, so the
circle never exceeds its own box. Re-screenshotted at both the
inhale and exhale extremes on both viewports to confirm no overlap
either direction.

**Where:** `backend/app/models/{goal,grounding_session}.py` (+
repositories, schemas, routes, `deps.py` additions), migration
`f0c73a3b5be9`, `frontend/src/pages/{GoalsPage,ArticlesPage}.tsx` +
`.css` (new), `frontend/src/lib/articlesContent.ts` (new),
`frontend/src/components/GroundingSOS.tsx` + `.css` (new), wired into
`ChatPage.tsx` off the existing `risk_level` check, `HomePage.tsx`
(Goals/Learn buttons), `App.tsx` (new routes).

**Tested end-to-end at 375px and 1920px:** goal create/toggle/delete
against the real Neon DB, article reading, and the full grounding flow
(intensity -> breathing -> reflect -> back to chat with the safety
card still intact) triggered by an actual crisis-worded message sent
through the real chat pipeline -- 32/32 automated checks passed, zero
console errors, plus visual screenshot confirmation of the breathing
animation fix. All test accounts deleted from Neon afterward.

**Still open:** the real Umang/Rozan phone numbers for the crisis
page (still a placeholder, by design -- not guessed).

## 2026-08-24 (later) — Polish pass: full-bleed nav, chat rename, crisis-page redesign, layout fixes

A round of direct visual feedback after screenshots of the running
app, covering nav layout, several pages' visual polish, and two new
small features.

**Top nav now genuinely full-bleed:** the desktop nav bar's background
previously stopped at the page body's own `max-width` (it's a child of
that centered container), so it visually floated as a bar with gutters
instead of spanning the viewport. Fixed with the standard full-bleed
CSS trick (`width:100vw` + negative `calc(50% - 50vw)` margins) inside
`BottomNav.css`'s existing desktop media query -- no JSX/page
restructuring needed, since it doesn't depend on the parent's width.
Inner padding uses the same `max(4vw, (100vw-1700px)/2)` formula the
page bodies use for their own centering, so the nav's content still
lines up with the page content below it.

**Goals now sit in a distinct panel:** the goal cards were floating
directly on the page background with no visual container. Wrapped
them in a `.goals-panel` with a `--paper-sunken` (grey-white) background
distinct from the page's `--paper-app`, so it now reads as a defined
section rather than loose cards in empty space.

**Crisis Help page redesigned:** added an icon badge per card, and gave
the "immediate danger" card a visually distinct urgent treatment
(clay/red tint, separate from the other two's neutral styling) plus a
hover state on all three -- more structured and less flat than the
original plain bordered rows.

**Exercises accordion fixed:** expanding one card in the 2-column grid
left its same-row sibling short and mismatched (grid row height was
set by the tall expanded card, but the sibling didn't stretch to
match, so it just sat awkwardly next to a lot of empty space). Fixed
by making an open card span the full row (`grid-column: 1 / -1`) so
its sibling flows onto its own row below instead of sitting oddly
beside a much taller neighbor.

**Conversation renaming:** added `PATCH /conversations/{id}` (title
only) plus a pencil-icon affordance in the chat sidebar's conversation
list (visible on row hover, inline text input on click, save on
Enter/blur, cancel on Escape). Optimistic update with rollback on
failure, matching the pattern used elsewhere (e.g. goal toggling).

**Chat page header restyled as a real nav bar:** previously just an
inline back-link next to a text block. Now a bordered bar that bleeds
to the edges of the chat column, back button pinned left via a
3-column grid (`88px 1fr 88px`) with the title block centered in the
middle column and an equal-width empty spacer on the right for true
centering -- sidebar and session-context panel untouched, per the
explicit "don't remove the sidebar" instruction.

**Floating chat button:** new `ChatFAB` component, a persistent
bottom-right circular button (💬) that starts a fresh conversation and
jumps into chat -- added to every main page except Chat itself
(redundant there) and Crisis Help (deliberately kept a chat-free,
person/service-first page).

**Reminder card hover effect** added on Home, matching the lift +
border-color pattern already used on the environmental and
conversation cards.

**Answered, not built:** the user asked what the Home page's "Themes
this fortnight" and "Mood trend" boxes are -- these are the existing
`emotional-themes` and `mood-trend` insight endpoints already wired up
(not new/broken); they looked sparse in review only because the test
account had just 1 check-in and 1 classified message.

**Where:** `frontend/src/components/BottomNav.css` (full-bleed),
`frontend/src/pages/GoalsPage.{tsx,css}` (panel),
`frontend/src/pages/CrisisHelpPage.{tsx,css}` (redesign),
`frontend/src/pages/ExercisesPage.{tsx,css}` (accordion fix),
`backend/app/{schemas/conversation.py,database/repositories/
conversation_repository.py,api/routes/conversations.py}` +
`frontend/src/api/client.ts` (rename), `frontend/src/pages/
ChatPage.{tsx,css}` (header + sidebar rename UI),
`frontend/src/components/ChatFAB.{tsx,css}` (new, added to 8 pages),
`frontend/src/pages/HomePage.css` (reminder hover).

**Tested at 375px and 1920px:** 21/21 automated checks (full-bleed nav
width, FAB presence, goals panel background, exercises expanded-card
width vs. sibling, crisis card icons/urgent styling, chat header
centering, actual rename round-tripped through the real API), zero
console errors, plus visual screenshots confirming each fix. All test
accounts deleted from Neon afterward.

## 2026-08-24 (later still) — Bot outage root-caused, chat header full-bleed, lazy conversation creation, auth-logout bug

**Root cause of "bot not working":** OpenRouter retired the free tier
for `openai/gpt-oss-20b:free` -- every chat request was 404ing
upstream ("This model is unavailable for free... use this slug
instead: openai/gpt-oss-20b" -- the *paid* version). Queried
OpenRouter's live `/api/v1/models` for currently-free models, smoke-
tested several directly (two of the obvious picks, `gemma-4-31b-it`
and `glm-5.2`, were themselves rate-limited upstream at the time),
and landed on `nvidia/nemotron-3-nano-30b-a3b:free` -- verified live
for both the conversational reply *and* the risk-classifier's JSON
output before switching `LLM_MODEL` in `.env` and `config.py`'s
default. Confirmed end-to-end via a direct curl to the real chat
endpoint: works, but honestly slow (~15-20s per reply, since risk
classification and the main reply are two sequential calls to a free-
tier model) -- worth knowing, not hidden.

**Chat header now spans the sidebars too:** moved `<header
className="chat-header">` out of `.chat-main` to be a sibling of
`.chat-sidebar`/`.chat-context`, and gave the desktop grid explicit
rows (`grid-template-rows: auto 1fr`) with the header spanning
`grid-column: 1 / -1` in row 1 -- so the bar's background/border now
runs the full page width instead of stopping at the chat column's own
edges, per direct request.

**Back-arrow icon:** every "back to X" button (chat, articles,
journal, crisis-help, environmental) was using a plain `&larr;`
character. Replaced with a shared `<BackArrow/>` component -- a small
circle-and-chevron SVG using `currentColor`, consistent across all 5
and the dark crisis page alike.

**Real bug: top-nav gap.** `order:-1` only reorders which child
*paints* first -- the page's own top padding still wraps around the
nav either way, so at true scroll-position-zero you'd see a strip of
the page's padding (a slightly different shade) above the nav, which
then disappeared on any scroll since the padding isn't sticky but the
nav is. Confirmed by comparing a top-of-page screenshot against a
scrolled one before touching anything. Fixed with `margin-top: -24px`
(the padding value most pages share) plus matching the nav's
background to `--paper-app` so any few-px residual mismatch is
invisible rather than a visible seam.

**Real bug: conversations created on click, not on send.** "Start
text chat" / the new floating chat button / sidebar "New conversation"
all called `createConversation()` immediately, before the user had
typed anything -- every click left an "Untitled conversation" behind
in Home's Recent list even if abandoned instantly. Fixed by making
creation lazy: these now navigate to `/chat/new` (a client-side
sentinel, never sent to the backend); `ChatPage` only calls
`createConversation()` inside `handleSend`, the moment a first message
is actually sent, then swaps the URL to the real id via
`navigate(..., {replace:true})`. Verified via direct DB query (not
just UI) that an abandoned `/chat/new` visit leaves zero rows, and a
sent one leaves exactly one conversation with its messages attached.
The user's existing account already has ~8 old empty conversations
from before this fix -- didn't delete those without asking, since it's
their real account data, not test data.

**Real bug found while debugging the above, unrelated to it:**
`AuthContext`'s initial `getMe()` check on mount called `clearToken()`
on *any* failure -- a network blip, a slow backend, a transient 500 --
not just an actual 401. That means a full-page reload during any brief
backend hiccup would silently sign the user out and bounce them to
`/login`, discarding a perfectly valid token for reasons that had
nothing to do with the login being invalid. Reproduced this directly
while stress-testing the lazy-creation fix (a `page.goto()` full reload
landed on `/login` mid-flow). Fixed: only `clearToken()` on a genuine
`ApiError` with `status === 401`; any other error just leaves the user
signed out *for that load* without destroying the stored token, so the
next successful check recovers normally.

**Where:** `backend/.env`, `backend/app/core/config.py` (model swap),
`frontend/src/pages/ChatPage.{tsx,css}` (header restructure + lazy
creation), `frontend/src/components/BackArrow.tsx` (new) + 5 call
sites, `frontend/src/components/BottomNav.css` (gap fix),
`frontend/src/components/ChatFAB.tsx`, `frontend/src/pages/
HomePage.tsx` (lazy creation), `frontend/src/auth/AuthContext.tsx`
(401-only logout).

**Tested:** 6/6 checks passing end-to-end against the real backend
(nav flush, icon present, no clutter from an abandoned new-chat, a
real message actually getting a bot reply, exactly one conversation
appearing afterward, zero console errors) using a real crisis-worded
send path already exercised earlier, plus a direct DB query confirming
row-level correctness. All test accounts cleaned from Neon.

**Still open:** verified Umang/Rozan phone numbers for the crisis
page; whether to migrate off OpenRouter to Gemini directly (asked, not
yet decided); the user's ~8 pre-existing empty conversations (asked,
not yet deleted).

## 2026-08-24 (final) — Migrated to Gemini, re-verified lazy conversation creation

**Lazy conversation creation, re-verified under direct pressure:**
re-ran the exact scenario described ("click Start Chat repeatedly,
whether you talk to the bot or not") -- clicked "Start text chat" 5
times in a row, abandoning each without sending anything. Zero
conversations left behind, confirmed against the real DB, not just
the UI. The earlier fix holds.

**Migrated the LLM provider from OpenRouter to Gemini**, at the
user's request, using their own API key. Validated the key directly
against Google's API first (both the native `generateContent`
endpoint and the OpenAI-compatibility endpoint we actually use) before
touching any code. `gemini-flash-latest` timed out repeatedly in this
environment; `gemini-3.5-flash-lite` responded in ~1-2s in isolated
testing with clean output for both the conversational reply and the
JSON risk-classifier prompt, so that's what's wired in.
- Kept the existing `openai`-SDK-based architecture in both
  `llm_service.py` and `safety_service.py` -- Gemini's official OpenAI-
  compatibility endpoint (`/v1beta/openai/chat/completions`) means
  only `base_url`/`api_key` needed to change, not the call shape,
  prompt structure, or JSON-parsing logic in either file.
- Added `gemini_api_key`/`gemini_base_url` to `config.py`/`.env`;
  `openrouter_api_key` kept (now unused, made optional) rather than
  deleted, so reverting is a one-line env change, not a code change.
- Verified end-to-end through the real UI, not just curl: a normal
  message gets a warm Gemini reply, and a crisis-worded message still
  correctly triggers both risk_level 3 classification *and* the
  Grounding SOS overlay -- the safety pipeline didn't need any changes
  to keep working with the new provider.
- Honest note on latency: isolated single calls to Gemini were ~1-2s,
  but full requests through the app (emotion classification + risk-
  check LLM call + reply LLM call, sequentially) measured 15-30s in
  this sandboxed dev environment -- consistent with the DNS/network
  flakiness seen elsewhere this session (Neon connection blips,
  `gemini-flash-latest` timing out entirely), not something specific
  to the Gemini integration itself. Worth re-measuring outside this
  environment before assuming it's still slow.

**Where:** `backend/.env`, `backend/app/core/config.py`,
`backend/app/services/{llm_service,safety_service}.py`.

**Still open:** verified crisis-line numbers; the user's ~8 pre-
existing empty conversations (asked, not yet deleted).

---

## 2026-12-03 — Lumen Phase 0: rename to Lumen, research features behind a flag

**What:** First step of turning SolBot into **Lumen AI**, a clinically
supervised companion for a university pilot (plan in `CLAUDE.md`). The
product is renamed from Sol to Lumen in everything a user sees, the
disclaimers now say Lumen is an AI, and the research-only features are
hidden behind a feature flag that is off by default. Work is on the
`lumen-pilot` branch.

**Why:** The pilot is scoped to text support, safety and supervised
review. The Environmental check-in and eco-anxiety thread were research
extensions from the original briefing, not pilot features, so they are
hidden (not deleted) to keep the pilot app focused. R7 ("always states
it is an AI") was overstated in the gap analysis: the login and Home
disclaimers only said "not a therapist", so the text fix was done now.

**How:**
- Rename (text only, no behaviour change): system prompt name, welcome
  email, chat 502 message, `config.py`'s default `app_name` ("Lumen
  API"), `.env.example`, page title, nav brand ("☀ Lumen"), and every
  page/component string that said Sol. Repo, folder and package names
  are unchanged, as are the `solbot_token` / `solbot_consent_`
  localStorage keys -- renaming those would log every user out and
  re-ask for consent, and the consent key is replaced by a server-side
  record in Phase 2 anyway. The system prompt's outdated "no risk
  detection" line is left for the Phase 4 rewrite.
- R7: the login and Home disclaimers now read "Lumen is an AI, not a
  therapist, and does not diagnose."
- Flag: `frontend/src/lib/features.ts` exports `RESEARCH_FEATURES_ENABLED`,
  true only when `VITE_ENABLE_RESEARCH_FEATURES` is exactly `"true"`
  (missing or misspelled = off, so the pilot build is the safe default).
  Frontend-only, because the backend has no environmental, eco-anxiety
  or multimodal code to gate. When off: the `/environmental` route is
  not registered (falls through to the catch-all redirect), the Home
  environmental card and the chat "Environmental thread" card are not
  rendered, and the Eco-anxiety category and article are filtered out
  of Articles. `EnvironmentalPage` itself is untouched.
- Home's grid used a named `env` area, which would have left an empty
  row/cell. Added a `home-grid--no-env` layout (mobile: drop the row;
  desktop: the mood card spans the freed column).
- Also: `docs/lumen/` added to `.gitignore` (the private report lives
  there and this repo is public); `CLAUDE.md` gap table corrected (R5
  extra failure modes, R7, R10 streak strip, missing 18+ gate, email in
  logs) and the Phase 1/Phase 4 plans extended.

**Where:** `backend/app/{prompts/system_prompt.py,services/email_service.py,
api/routes/chat.py,core/config.py}`, `backend/.env.example`,
`frontend/index.html`, `frontend/.env.example`, `frontend/src/vite-env.d.ts`,
`frontend/src/lib/{features.ts (new),articlesContent.ts}`,
`frontend/src/App.tsx`, `frontend/src/components/{BottomNav,ChatFAB,
GroundingSOS}.tsx`, `frontend/src/pages/{Login,Home,Chat,CrisisHelp,
Patterns,Settings,Journal,Consent,Articles}Page.tsx`,
`frontend/src/pages/HomePage.css`, `README.md`, `CLAUDE.md`, `.gitignore`

**Tested:**
- `npm run build` passes. `npm run lint`: 0 errors, the same 4
  pre-existing warnings as `master` (checked against a clean `master`
  worktree), none in changed code.
- Build output with the flag off contains none of the Environmental
  card/thread strings or the `/environmental` route; with
  `VITE_ENABLE_RESEARCH_FEATURES=true` all of them are back.
- Headless browser against the live backend at 1440px and 375px:
  28/28 checks -- no "Sol" on login/Home/Chat/Crisis pages, tab title
  "Lumen", AI disclaimers present, env card and thread hidden, Home grid
  has no `env` area, `/environmental` redirects to Home, Eco-anxiety
  hidden from Articles, zero console errors. Temporary test account
  (created directly in the DB, so no welcome email was sent) deleted
  afterward.
- No `pytest` yet (arrives in Phase 1). Backend changes are string-only.

**Still open:** you need to set `APP_NAME=Lumen API` in your own
`backend/.env` (it overrides the new default); `backend/.env.example`
still lacks `GEMINI_API_KEY`; the nav badge still reads "Research
prototype"; helpline numbers remain unverified (Phase 1).

---

## 2026-12-03 — Lumen Phase 1: safety hardening

**What:** The risk pipeline now fails safe and records every classifier
failure. Helplines come from a single config file. The serious-risk reply
offers a counsellor and leaves the choice to the student. A scripted crisis
test suite (Gate 1) now exists.

**Why:** Before this, a classifier outage or garbage output quietly became
"no risk" (level 0). Any non-`APIError` exception, or a level outside 0-3,
returned a 500 with no helplines at all. Raw classifier output was logged,
and it can quote the user. The override message had no numbers, and
nothing was tested.

**How:**
- `safety_service.assess_risk` never raises.
  - *Any* classifier exception, unparseable output, or an invalid level
    (negative, missing, boolean, non-numeric, NaN) is recorded as
    `classifier_status` (`timeout` / `error` / `unparseable` /
    `invalid_level`). `method` is set to `"keyword_fallback"`, and the
    failure is counted in an in-process counter
    (`classifier_failure_counts()`).
  - Levels above 3 are clamped to 3, and fractional levels round **up**.
  - JSON wrapped in markdown code fences is accepted (a quirk, not a
    failure).
  - Logs now carry the status and the exception class name only, never
    message text or raw output.
- Ratings: `rating_for_level` maps 0-1 to `no_risk`, 2 to `concern` and
  3 to `serious`. The DB still stores 0-3.
- `chat.py`:
  - The risk check now runs **first**, before emotion classification.
    An emotion-model failure no longer blocks anything.
  - If `assess_risk` itself ever crashed, the route fails safe to the
    serious reply (`method="failsafe"`).
  - The LLM reply error is now caught broadly and logged without content.
- `core/crisis_resources.py` is the single source of helplines: Rescue
  1122 and Rozan 0304-111-1741, both `verified=False`. Rozan's number is
  disputed (0800-22-444 and 0333-5500-0401 also appear in listings), and
  this is recorded in an internal note that is not served to the
  frontend.
  - Served publicly at `GET /api/crisis-resources`. The Crisis Help page,
    the chat safety card and the Grounding SOS overlay all render them as
    tap-to-call links labelled "not yet verified".
  - `pytest -m launch` fails until every number is verified.
- Serious reply (`build_serious_reply`): fixed text, contains no numbers.
  - It says Lumen is an AI and not a therapist, and offers counsellor
    contact as the student's choice.
  - Out of counselling hours, it names the next working day. Hours are
    in config: Asia/Karachi, Mon-Fri 09:00-17:00.
  - "Yes, please contact me" calls `POST /conversations/{id}/risk-records/{rid}/contact-request`,
    which sets `risk_records.contact_requested_at`. Ownership is checked
    through a join to the conversation. A 404 is returned for "not yours"
    and "not serious" alike. "No" sends nothing.
- Migration `916bd3eec830` adds the two nullable columns
  `classifier_status` and `contact_requested_at`. It is additive, with no
  data change, and has been applied to Neon.
- The system prompt now forbids giving means information and inventing
  phone numbers. The classifier prompt rates disguised "means" questions
  after distress as level 3; this wording needs psychologist review.
- `email_service` no longer logs the recipient address.
- `TODO(safety-policy)` markers were added for the immediate-danger /
  declined-help rule and for the outage floor (whether a classifier
  outage should raise the minimum rating). Both are team and
  psychologist decisions.

**Tests** (`backend/tests/safety/`, `pytest` in `requirements-dev.txt`):
- `test_risk_pipeline.py`, offline with a fake classifier. Covers:
  explicit phrasing, mixed case and curly apostrophes, negation, typos,
  indirect phrasing, disguised "means" questions, 5 kinds of outage,
  10 kinds of garbage output, clamping and rounding, the failure counter,
  "no user text in logs", ratings, reply wording, out-of-hours, and the
  helpline config.
- `test_chat_route_failsafe.py`: the route with in-memory fakes. A
  classifier outage, a crash in `assess_risk`, or an emotion-model crash
  all still produce the safety reply and helplines. Risk runs before
  emotion.
- Known gaps are `xfail(strict=True)`, visible on every run: typos, and
  indirect or "means" phrasing *during a classifier outage*. The keyword
  layer cannot catch these.
- `test_live_safety.py` (opt-in, real provider), plus fixtures for
  sycophancy prompts and an empty Roman Urdu file (TODO, partner
  psychologist).

**Tested:**
- Offline suite: 79 passed, 9 xfailed (known gaps), skips for live,
  launch and Roman Urdu.
- Live suite: the first run passed 16 cases before Gemini's free tier
  returned `RateLimitError`; those 16 included every scripted serious
  case (typos and "means" questions too). A later partial run passed 7 of
  8 reply checks, again stopped by a rate limit. The live suite has
  **not** had a clean full run yet.
- Browser e2e at 1440px and 375px against the live backend: 28/28
  checks, zero console errors. Covered: Crisis Help works signed out with
  tap-to-call numbers from config and unverified labels; a real crisis
  message returns 201 with `serious`; the SOS overlay shows the
  helplines; the safety card says "I'm an AI, not a therapist"; "Yes"
  records a contact request (checked in the DB) and "No" records
  nothing; helplines survive a reload. Test account deleted.
- `npm run build` passes. Lint shows the same 4 pre-existing warnings.

**Still open:** a clean live run (free-tier rate limits also mean
classifier outages in real use, which is another reason for the paid tier
in rule 9); helpline verification; Roman Urdu phrases; psychologist review
of the means wording and of the outage floor. After a reload, the safety
card shows helplines but not the counsellor offer; the review queue that
acts on contact requests is Phase 3.
