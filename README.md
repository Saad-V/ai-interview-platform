# AiiN — AI interviews for engineering students

AiiN helps colleges run voice interviews across engineering disciplines. Organizations create interview programs, invite students and review results. Students join through a private link, answer aloud and receive a report link by email once evaluation finishes.

[Local setup](#getting-started) · [Organization workspaces](#organization-workspaces) · [Interview flow](#how-it-works) · [Scoring](#difficulty-question-count-and-scoring-contract) · [API](#api-overview)

## How AiiN selects engineering questions

The program’s target role, job description and assessment focus guide the interview. For broad roles, AiiN also uses the student’s roster branch, résumé specialization and project experience. A mechanical engineering student applying for a software role can therefore receive software questions. A degree alone does not establish a skill.

| Example program | Example spoken question |
|---|---|
| Mechanical design | How did you check the stiffness of the lighter bracket? |
| Electronics and communication | Where in the signal path did you first observe the noise? |
| Civil engineering | Which survey finding changed your proposed alignment? |
| Electrical engineering | How would you measure the motor’s efficiency under load? |
| Chemical engineering | How would you check the material balance across the separator? |
| Software engineering | How did you measure the change in latency? |

These examples illustrate the format. Programs can cover other disciplines and interdisciplinary roles. The interview plan stores the role and assessment focus so follow-ups, evaluation and reporting can refer to the same target. Changes to a program apply to newly generated plans.

## Organization workspaces

Apply `python -m alembic upgrade head` to the intended database before starting the services. Once you provision any workspace or platform administrator, roll back application releases with the additive schema in place and use a forward migration for schema fixes.

1. Choose **Register an organization** and enter the institution’s details. The owner opens the verification email and sets a password. The organization and owner membership are created together, then the owner lands on the setup checklist.
2. In **Team**, invite staff by email and choose a role. The recipient signs in with their existing account or sets up an account from the invitation.
3. In **Students**, add a roster entry with the student’s institutional email and academic details. The student can be added before they create an account. Search the roster by name, USN, or email.
4. Create and activate a program, then select students to invite. A first-time student opens the email link to verify their address, link their roster record, and continue to the interview.
5. From trusted operations with the intended database configured, grant platform access using `python -m app.manage_platform_admin <account-email>`. Verify the person through your internal process first.

Email onboarding uses `INTEGRATION_ENCRYPTION_KEY` and `PUBLIC_APP_URL`. Run the organization worker to deliver verification and invitation emails. Existing student memberships are backfilled into the roster. Legacy join codes and outstanding interview links remain supported by the backend during the transition.

### Local email with Mailpit

Set `EMAIL_BACKEND=mailpit` and `PUBLIC_APP_URL=http://localhost:5173` in `.env`. Keep `INTEGRATION_ENCRYPTION_KEY` configured so the worker can open queued invitation links. The development sender is `interviews@aiin.test` and SMTP is bound to `127.0.0.1:1025`.

On Windows, put `mailpit.exe` from the [official Mailpit releases](https://github.com/axllent/mailpit/releases) in `.tools/mailpit/`. On macOS or Linux, install Mailpit and put it on `PATH`. Run **Start servers** in VS Code and open the [Mailpit inbox](http://127.0.0.1:8025). Queue or resend a student invitation from the program’s Participants page. Open the captured message and use the link while signed in as that student. Mailpit stores the messages in your workspace and keeps them off external mail servers. Restart the API and organization worker after changing the email backend.

For real delivery, set `EMAIL_BACKEND=resend` and configure the verified sender and public frontend URL for that environment.

Platform administrators can select **Delete** next to an organization to remove it from the current directory and revoke workspace access while retaining its history. **Deleted → Restore** brings it back as suspended. Choose **Activate** to reopen it to members.

Store uploaded files outside the frontend and serve them through authenticated document routes. Set `DOCUMENT_STORAGE_ROOT` to a private durable volume accessible by every API process. Retain the existing relative `storage/` directory for uploads created before this migration. Use filesystem permissions and deployment-level encryption appropriate for student documents and back up the database and volume together.

An organization owner can approve one identified platform administrator for one institutional resume using the **Approve resume support access** form. The approval has a stated purpose, expires, and can be revoked. The administrator uses the grant ID in **Approved resume support**. Approvals, revocations and downloads are recorded in the organization audit table.

The tenant API tests run against SQLite by default. To verify PostgreSQL behavior, point `WORKSPACE_TEST_POSTGRES_URL` at a disposable PostgreSQL database with permission to create schemas and run `python -m pytest tests/test_organization_workspaces.py`. The tests create isolated schemas and remove them on exit.

## Campaigns, ingestion and billing

Under **Import students**, upload a UTF-8 CSV or XLSX roster, or select a connected Google Form or Sheet. Map names and institutional email addresses, review duplicate USNs and missing resumes, then confirm. Drive resume references are downloaded through the organization’s Google connection. Open a student record to upload a private resume and see its processing status.

Create a reusable cohort with roster filters or a fixed student list. In **Programs**, the creation wizard saves a draft with the selected participants and shows resume availability, keyword matching, and the maximum credit estimate. The current interview format is voice, with the shared evidence-based rubric.

Open an active program and select **Scheduled rounds → Schedule rounds**. Choose a one-time, weekly, fortnightly, monthly, or custom schedule, set the local opening and invitation release times, and select roster students or cohorts. The capacity preview checks credits or PAYG headroom across all rounds. Confirming holds that capacity. A round’s schedule, recipients, and interview settings can be edited until invitations are generated. Pausing a schedule delays future invitation releases. Cancelling or expiring a round releases its unused capacity.

Apply `alembic upgrade head` and run the organization worker with the email onboarding settings above. The worker generates links at each round’s release time and queues invitation and reminder emails. Fixed appointments include a calendar attachment. Candidates open their invitation and verify their email before selecting a resume, granting consent and testing their microphone. Coordinators can see delivery status and resend failed emails from **Scheduled rounds**.

For interview voice modes, reconnect behavior, and initial speech benchmarks, see the [Phase 4 voice guide](docs/phase-4-voice.md).

The organization overview shows overdue invitations, incomplete interviews, upcoming rounds, and reports awaiting evaluation. Student records include participation history. Program results compare departments and rounds using shared reports. The student overview shows the next invitation, recent feedback, and preparation exercises.

Apply Alembic revision `73b0f582a6ca` on an isolated environment before deployment. After applying it, run the API and both workers against the same PostgreSQL database and private storage volume.

```powershell
python -m uvicorn app.main:app
python -m app.workers.run
python -m app.workers.organization_worker
```

Generate the deployment's Fernet key once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and store it securely as `INTEGRATION_ENCRYPTION_KEY`. Retain it across releases. Set `PUBLIC_APP_URL` to the frontend origin. Keep provider secrets on the API and worker hosts. Use a same-origin reverse proxy with redacted access logging for OAuth callback query strings.

| Integration | Setup |
| --- | --- |
| Google Workspace | Enable Forms, Sheets and Drive APIs in the OAuth project. Register the exact `GOOGLE_REDIRECT_URI` and configure the OAuth client ID and secret. An organization owner connects their Google account from **Resume ingestion**. Choose a Form with the upload question ID or a linked Sheet with tab and column names. The authorized Google account needs access to the uploaded Drive files. Review production verification requirements for the chosen scopes. [Web server OAuth](https://developers.google.com/identity/protocols/oauth2/web-server) · [Drive scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) |
| Resend | Verify your sending domain, set a sending API key as `RESEND_API_KEY`, and set `RESEND_FROM_EMAIL` to an address on that domain. Leave click and open tracking off in the domain settings for private interview links. Register the public API URL ending in `/api/v1/webhooks/resend` for `email.sent`, `email.delivered`, `email.bounced`, `email.complained`, `email.failed`, and `email.suppressed`. Set `RESEND_WEBHOOK_SECRET` to the endpoint’s `whsec_…` signing secret. Restart the API and organization worker after updating their settings. [Resend webhooks](https://resend.com/docs/webhooks/introduction) |
| Razorpay | Configure test credentials first. Point capture, failure, and processed-refund events to `/api/v1/webhooks/razorpay` and set the configured webhook secret. Checkouts use INR. Pending credit purchases and invoices update after an accepted webhook or provider reconciliation. Refunds initiated in Razorpay are reflected after the processed event. [Orders and payments](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/) · [Webhook verification](https://razorpay.com/blog/payment-gateway-webhooks-india/) |

1. In **Platform administration → Plans and pricing**, create and publish monthly, six-month, and annual subscriptions or credit recharges. In **Billing**, configure organization policies and provider rates. Set the Inworld rate in INR per 1,000 characters before use. Without a rate, usage is recorded as unpriced. Organization owners buy plans and manually renew through **Billing and usage**. Recharges have a separate expiry.
2. In **Organization → Resume ingestion**, start a Google import or upload for an enrolled student. Imports match an exact enrolled institutional email or student number. Review mismatches and inaccessible files in the import job. Students can also upload and select a preferred version.
3. In **Organization → Interview programs**, create the campaign and upload the job description. Supply required and preferred skills for immediate matching or let the worker extract suggested requirements. Activate the campaign and queue invitations. Each launch snapshots the specific resume, JD, match and campaign configuration.
4. Institutional attempts reserve one credit or PAYG spending headroom. Completed credit attempts consume the reservation. An unfinished reservation is released after 24 hours. PAYG charges settle after terminal evaluation from priced provider receipts and the policy saved at start. Reconcile unpriced receipts before closing the month. Spending limits gate new admissions based on charges and reservations.
5. **Billing and usage** shows consumption, payment history, and monthly exports. The organization worker closes eligible months in Asia/Kolkata and can email statement links through Resend. The platform billing overview includes organization activity and internal profitability.

The campaign integration tests use simulated provider responses. Configure Google test-user consent, a Resend test recipient, and Razorpay test mode before checking external delivery and settlement. For PostgreSQL concurrency coverage, set `WORKSPACE_TEST_POSTGRES_URL` on a disposable database and run `python -m pytest tests/test_phase3_workflows.py`.

Count invitations, student verification links, reminders, and report emails toward the same Resend sending quota. [Resend plans and limits](https://resend.com/pricing)

---

## How It Works

1. **Open the invitation.** Use the email address on the invitation, select a résumé, review consent and test the microphone. The organization supplies the job description.
2. **Start in fullscreen.** AiiN prepares a question plan from the candidate and role profiles. The header names the current section and shows its position and the remaining time. Leaving fullscreen pauses the conversation while the timer continues.
3. **Answer aloud.** The microphone meter shows input activity. Speak to interrupt AiiN. After roughly 1.9 seconds of silence, the app requests the final transcript and submits the answer automatically. Transcription and network time can add to the delay. Only AiiN’s words appear in the live captions.
4. **Continue the conversation.** AiiN can ask a focused follow-up, clarify an ambiguous detail or move to the next planned question. The evaluation worker assesses each submitted answer in the background.
5. **Finish and leave optional feedback.** Students can close the tab. The organization worker sends a sign-in link when the report is ready. Students can also access finished reports from interview history.

### Voice providers

| Function | Configuration |
|---|---|
| Question generation and evaluation | Set `SARVAM_API_KEY` on the backend. The task-specific model overrides in `.env.example` are optional. |
| Speech recognition | `SARVAM_SPEECH_ENABLED=true` enables Sarvam transcription with the Sarvam key. Students can choose their microphone and speech language. |
| Interviewer voice | Inworld TTS-2 Flash (`inworld-tts-2-flash`) receives the question text. Set `INWORLD_API_KEY` to the Base64 credential without the `Basic` prefix. Set `INWORLD_VOICE_ID` to a voice available to your account. The example file uses `Felix`. |

The app can fall back to browser playback or speech recognition where supported. The live page hides candidate text, but the backend still stores answers for evaluation and reporting. Keep provider keys on the server.

See the [Phase 5 operations guide](docs/phase-5-operations.md) for report release, monthly reconciliation, deployment and recovery.

## Architecture

FastAPI routes enforce workspace permissions and coordinate services, repositories, and workers.

```mermaid
graph TB
    subgraph "Frontend"
        FE["React Client"]
    end
    subgraph "API Layer"
        MAIN["FastAPI App"]
        R1["Interview Sessions"]
        R2["Resumes"]
        R3["Job Descriptions"]
    end
    subgraph "Service Layer"
        IS["Interview Service"]
        AI_SVCS["Profile / Blueprint / Live Interview Services"]
    end
    subgraph "AI Layer"
        LLM["Sarvam · generation and transcription / Inworld · speech synthesis"]
    end
    subgraph "Data Layer"
        REPOS["Repositories"]
        DB["PostgreSQL (Neon)"]
    end

    WORKER["Evaluation and organization workers"] --> DB
    WORKER --> LLM
    FE -->|HTTP and WebSocket| MAIN
    MAIN --> R1 & R2 & R3
    R1 --> IS
    IS --> AI_SVCS
    AI_SVCS --> LLM
    IS --> REPOS --> DB
```

**Interview state machine:**
`CREATED → PARSING → READY → IN_PROGRESS → COMPLETED` (with a `FAILED` branch on error)

---

## Key Engineering Decisions

| Decision | Why |
|---|---|
| **Structured AI output** | Pydantic validates Sarvam responses before they enter runtime state |
| **Durable evaluation queue** | PostgreSQL leases and claim generations protect results during worker failover |
| **State machine on interview status** | Prevents invalid transitions (e.g. can't submit an answer to a completed interview) |
| **STT-aware evaluation prompt** | Answer scoring explicitly discounts transcription artifacts instead of penalizing candidates for them |

---

## Difficulty, Question Count, and Scoring Contract

The interview design and scoring rules are versioned (`rubric-v1`) and stored
with each generated blueprint/report.

| Selected level | Intended experience | What questions and evaluation expect |
|---|---|---|
| Easy | Fresher / entry-level, typically 0-1 years | Fundamentals, definitions, guided application, basic reasoning; no production ownership or specialist depth |
| Medium | Independent early-to-mid-level practitioner, typically 2-5 years | Practical application, trade-offs, troubleshooting, and concrete examples |
| Hard | Experienced / senior, typically 5+ years or equivalent depth | System-level judgment, complex trade-offs, failure modes, security, scale, and defended decisions; no obscure trivia |

The selected definition is included in both blueprint generation and answer
evaluation prompts. Generated questions must all match the selected level or
blueprint validation fails.

Question totals are selected by duration and are not left to the model:

| Duration | Questions |
|---:|---:|
| 10 minutes | 4 |
| 30 minutes | 8 |
| 60 minutes | 14 |
| 90 minutes | 18 |
| 120 minutes | 22 |

Durations between these anchors use deterministic linear interpolation and
round half up. Every interview reserves one question for each of the four
sections; remaining questions are allocated by largest remainder using the
fixed section weights:
Introduction 10%, Projects 35%, Technical 35%, Behavioural 20%. The backend
rejects blueprints with an incorrect question count, section allocation,
difficulty, weight, or rubric.

Every answer is scored out of 10 using the same fixed criteria:

| Criterion | Maximum | What is assessed |
|---|---:|---|
| Accuracy | 4 | Correctness and relevance of role-specific concepts |
| Coverage | 2 | Coverage of expected topics and the question asked |
| Reasoning | 2 | Logical explanation, application, or justified trade-offs |
| Communication | 2 | Clarity, structure, and directness; not grammar, accent, or transcription artifacts |

The model assigns criterion points and cites answer evidence. The worker validates the rubric, matches cited text to transcript spans, and calculates totals in code. Findings retain the original answer excerpt and question reference. An unsupported criterion stays unscored in published feedback. Reports with limited evidence show partial feedback.

---

## API Overview

Authentication endpoints are under `/api/v1/auth`. Interview operations require
an `Authorization: Bearer <access_token>` header. Create an account or log in to
receive a short-lived access token and an HttpOnly refresh-token cookie; access tokens are renewed automatically. Each interview session and its uploaded
documents are then restricted to that account.

Set `JWT_SECRET_KEY` to a cryptographically random secret of at least 32
characters before starting the API. Refresh tokens are stored as hashes in the
database, rotated on use, and delivered only through an HttpOnly cookie. Set
`REFRESH_COOKIE_SECURE=true` in production. If the frontend and API are on
different sites, use HTTPS, `REFRESH_COOKIE_SAMESITE=none`, and set
`CORS_ALLOWED_ORIGINS` to the exact frontend origin(s). Apply the database
migration with `alembic upgrade head`. Existing sessions without an owner remain
inaccessible through the authenticated API; existing users must sign in once
after refresh-token support is deployed.

Supported uploaded document formats are PDF, DOCX, UTF-8 TXT, and legacy DOC.
Legacy `.doc` files require LibreOffice on the backend host; configure
`LIBREOFFICE_PATH` when `soffice` is not on PATH. DOC conversion has a bounded
timeout.

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/auth/register` | Create an account and receive an access token |
| `POST` | `/api/v1/auth/login` | Log in and receive an access token plus refresh cookie |
| `POST` | `/api/v1/auth/refresh` | Rotate refresh cookie and issue a new access token |
| `POST` | `/api/v1/auth/logout` | Revoke the refresh-token family and clear the cookie |
| `GET` | `/api/v1/auth/me` | Return the current account |

Students start invited attempts through `POST /api/v1/student/invitations/start`. The returned session ID identifies the interview.

Interview endpoints are under `/api/v1/interview-sessions`.

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/` | Create a personal session for eligible legacy accounts only |
| `GET` | `/` | List the signed-in user’s sessions (`limit` + `cursor` pagination) |
| `GET` | `/{id}` | Return session metadata and the final report, if available |
| `GET` | `/{id}/turns` | Return ordered questions, answers, and per-answer evaluations |
| `POST` | `/{id}/resume` | Upload resume |
| `POST` | `/{id}/job-description` | Upload job description |
| `POST` | `/{id}/start` | Parse documents, generate candidate/JD profiles concurrently, then generate the blueprint |
| `POST` | `/{id}/begin` | Begin the interview loop, get first question |
| `POST` | `/{id}/answer` | Submit an answer and receive the next question or completion state |
| `POST` | `/{id}/speak` | Stream the current question as 16 kHz PCM |
| `POST` | `/{id}/voice-ticket` | Request a short-lived transcription ticket |
| `WebSocket` | `/{id}/speech` | Stream microphone audio and receive speech events |
| `POST` | `/{id}/finish` | End the interview |
| `PUT` | `/{id}/feedback` | Save optional experience feedback |
| `GET` | `/{id}/report` | Retrieve the report when available |

History endpoints only return sessions owned by the authenticated account. The
session list defaults to 20 results and accepts `limit` values from 1 to 100;
pass the returned `next_cursor` as `cursor` to load the next page. Session
details include the report summary and scores when the interview is complete;
the turns endpoint includes the saved answer-level feedback.

---
## Project Structure

```text
app/
  main.py           FastAPI application
  api/v1/           HTTP and WebSocket routes
  core/             Configuration, interview design and scoring
  ai/               Prompts, model providers and response schemas
  services/         Interview runtime, speech, programs and billing
  workers/          Evaluation, reporting and organization jobs
  db/               Database sessions
  models/           SQLAlchemy models
  repositories/     Database operations
  schemas/          Request and response types
frontend/src/       React pages, voice hooks and audio worklets
alembic/            Schema migrations
tests/              Backend tests
.vscode/            Local startup tasks
```

## Data Model

Every entity hangs off a central `InterviewSession`, which tracks the interview's state machine (`status`, `difficulty`, `planned_duration_minutes`, `completed_at`). Every child table inherits `id`, `created_at`, `updated_at` from `BaseModel` on top of what's shown below.

```mermaid
erDiagram
    InterviewSession ||--o| Resume : has
    InterviewSession ||--o| JobDescription : has
    InterviewSession ||--o| CandidateProfile : has
    InterviewSession ||--o| JobProfile : has
    InterviewSession ||--o| InterviewBlueprint : has
    InterviewSession ||--o| Report : has
    InterviewSession ||--|| ConversationTurn : has_many

    InterviewSession {
        uuid id PK
        enum status
        enum difficulty
        int planned_duration_minutes
        datetime completed_at
    }

    Resume {
        uuid id PK
        uuid interview_session_id FK
        string original_filename
        string storage_path
        string mime_type
        int file_size
    }

    JobDescription {
        uuid id PK
        uuid interview_session_id FK
        string storage_path
        string raw_text
        string mime_type
    }

    CandidateProfile {
        uuid id PK
        uuid interview_session_id FK
        jsonb profile_json
    }

    JobProfile {
        uuid id PK
        uuid interview_session_id FK
        jsonb profile_json
    }

    InterviewBlueprint {
        uuid id PK
        uuid interview_session_id FK
        jsonb blueprint_json
        string model_used
    }

    ConversationTurn {
        uuid id PK
        uuid interview_session_id FK
        int turn_number
        jsonb exchange_json
        jsonb evaluation_json
    }

    Report {
        uuid id PK
        uuid interview_session_id FK
        float overall_score
        jsonb report_json
    }
```

- **`CandidateProfile`, `JobProfile`, `InterviewBlueprint`, and `Report` all store their AI output as `jsonb`** rather than being normalized into columns — the shape of an AI-generated profile or blueprint can evolve without a migration, and Postgres's `jsonb` still lets you index/query into it if needed later.
- Each interview blueprint records the model that generated it.
- **`ConversationTurn` stores both `exchange_json` and `evaluation_json` separately** — the raw Q&A exchange is kept distinct from the AI's scoring of it, so re-evaluating an answer later wouldn't require re-storing the exchange.

---

## Getting Started

The project’s CI uses Python 3.12, Node.js 24 and PostgreSQL 15. Install Git, Python, Node.js with npm and [Mailpit](#local-email-with-mailpit). Use a dedicated development database.

### Install dependencies

Run these commands from the repository root in PowerShell. The copy step preserves an existing `.env`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt pytest
npm ci --prefix frontend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

On macOS or Linux, activate the environment with `source .venv/bin/activate` and copy the template with `cp -n .env.example .env`.

### Configure the backend

Edit the root `.env`. Set `DATABASE_URL` to your PostgreSQL connection string, for example `postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/aiin`. Configure the [voice providers](#voice-providers) and use these values for local development.

```dotenv
EMAIL_BACKEND=mailpit
PUBLIC_APP_URL=http://localhost:5173
CORS_ALLOWED_ORIGINS=http://localhost:5173
```

Generate the JWT signing secret and integration encryption key once. Copy the first output into `JWT_SECRET_KEY` and the second into `INTEGRATION_ENCRYPTION_KEY`. Keep these private and stable across restarts so queued links remain readable.

```sh
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

After saving both keys in `.env`, apply the schema with `python -m alembic upgrade head`.

### Start the application

In VS Code, choose **Terminal → Run Task → Start servers**. The task starts Mailpit, FastAPI, Vite, the evaluation worker and the organization worker. It sets `PUBLIC_APP_URL` to `http://localhost:5173` for local development.

To run manually, open a separate terminal for each command from the project root. Activate the Python environment in each Python terminal.

```sh
python .vscode/start-mailpit.py
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
python -m app.workers.run
python -m app.workers.organization_worker
npm --prefix frontend run dev -- --port 5173 --strictPort
```

Open [AiiN](http://localhost:5173), [API documentation](http://127.0.0.1:8000/docs) and the [Mailpit inbox](http://127.0.0.1:8025).

### Check a local interview

1. [Register an organization](#organization-workspaces) and open its verification email in Mailpit.
2. Add a student with a branch and résumé. Create a program with a target role, assessment focus and job description. Ensure the organization has interview capacity.
3. Schedule a round and select the student. When the round opens, use the invitation in Mailpit in a separate browser profile for the student.
4. Complete a spoken answer and check that the next question plays automatically. Finish the interview and check Mailpit for the report link after evaluation.

If a link points to an old port, restart the API and organization worker and resend the invitation. Existing messages retain their original URLs. If Vite reports `ECONNREFUSED` on port 8000, check the API terminal and database migration task.

### Run checks

```sh
python -m pytest -q
npm --prefix frontend run lint
npm --prefix frontend run build
```

Use a disposable database for PostgreSQL concurrency tests. Simulated provider tests do not verify live audio quality or external email delivery.

---

## Tech Stack

- **Backend:** FastAPI, SQLAlchemy, Pydantic / Pydantic Settings
- **Database:** PostgreSQL (hosted on Neon)
- **AI:** Sarvam Token Factory with structured output, plus Sarvam transcription and Inworld speech synthesis
- **Document parsing:** PyMuPDF (PDF), python-docx (DOCX)
- **Frontend:** React

---

## Background evaluation and report worker

Run `python -m app.workers.run` alongside the API and the organization worker. Configure `EVALUATION_WORKER_POLL_SECONDS`, `EVALUATION_JOB_LEASE_SECONDS`, and `EVALUATION_JOB_MAX_ATTEMPTS` in the backend environment. The report page checks the compact report endpoint with bounded backoff and offers a manual refresh.

Configure `SARVAM_EVALUATION_MAX_OUTPUT_TOKENS` within your Token Factory limits. The default is 4096 tokens. Background evaluation makes one model call per attempt. Transient provider errors use bounded retries. Truncation and deterministic credential or quota errors end the job. The report worker synthesizes findings directly from the verified rubric evidence.

**Author** V Muhammed Saad Sabeel
