# AiiN — AI-Powered Mock Interview Platform

AiiN turns a resume and a job description into a tailored mock interview. AI generates the questions and evaluates rubric evidence; application code validates the scores, calculates all totals and percentages, and applies fixed recommendation thresholds.

**Stack:** FastAPI · PostgreSQL (Neon) · SQLAlchemy · Google Gemini · React

---

## Why This Project

Most "AI interview" tools ask generic questions. AiiN builds the interview *from the actual resume and job description* — every question is grounded in the candidate's real background and the role's real requirements, and every evaluation accounts for how the answer was given (including tolerating speech-to-text transcription artifacts, e.g. "UART" transcribed as "you are tea," so candidates aren't penalized for STT noise).

## Organization workspaces

Apply `alembic upgrade head` against an isolated database before deploying revision `f21ac68d307e`. The migration preserves existing interviews in personal scope. Once you provision any workspace or platform administrator, roll back application releases with the additive schema in place and use a forward migration for schema fixes.

1. Register the initial platform administrator using the regular sign-up flow. Verify the person through your internal process and obtain their account ID from **Workspaces**.
2. From trusted operations with the intended database configured, run `python -m app.manage_platform_admin <account-id>`.
3. Open **Workspaces → Platform administration**. Register an organization using the verified owner's account ID. The owner can enroll existing accounts by account ID after confirming their institutional identity. Student numbers and departments are managed by the institution.
4. Enable student practice in the organization settings when ready. Enrolled students open their workspace from **Student portal**. Practice started there is counted in that organization. The personal practice and history routes remain available.

Store uploaded files outside the frontend and serve them through authenticated document routes. Set `DOCUMENT_STORAGE_ROOT` to a private durable volume accessible by every API process. Retain the existing relative `storage/` directory for uploads created before this migration. Use filesystem permissions and deployment-level encryption appropriate for student documents and back up the database and volume together.

An organization owner can approve one identified platform administrator for one institutional resume using the **Approve resume support access** form. The approval has a stated purpose, expires, and can be revoked. The administrator uses the grant ID in **Approved resume support**. Approvals, revocations and downloads are recorded in the organization audit table.

The tenant API tests run against SQLite by default. To verify PostgreSQL behavior, point `WORKSPACE_TEST_POSTGRES_URL` at a disposable PostgreSQL database with permission to create schemas and run `python -m pytest tests/test_organization_workspaces.py`. The tests create isolated schemas and remove them on exit.

## Campaigns, ingestion and billing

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
| Postmark | Configure the server token and verified sender. Set the delivery/bounce/spam webhook at `/api/v1/webhooks/postmark` with HTTP Basic username `postmark` and the configured webhook secret as the password. An uncertain send remains visible for reconciliation or explicit resend. Resending or reminding rotates the invitation link. [Postmark webhooks](https://postmarkapp.com/developer/webhooks/webhooks-overview) |
| Razorpay | Configure test credentials first. Point capture, failure, and processed-refund events to `/api/v1/webhooks/razorpay` and set the configured webhook secret. Checkouts use INR. Pending credit purchases and invoices update after an accepted webhook or provider reconciliation. Refunds initiated in Razorpay are reflected after the processed event. [Orders and payments](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/) · [Webhook verification](https://razorpay.com/blog/payment-gateway-webhooks-india/) |

1. In **Platform administration → Commercial settings**, set an organization billing policy, create the credit offers you intend to sell, and enter effective Sarvam rate versions. A plan purchase funds a one-, six- or twelve-month term. A renewal is a new term purchase. Recharges have a separate expiry.
2. In **Organization → Resume ingestion**, start a Google import or upload for an enrolled student. Imports match an exact enrolled institutional email or student number. Review mismatches and inaccessible files in the import job. Students can also upload and select a preferred version.
3. In **Organization → Campaigns**, create the campaign and upload the job description. Supply required and preferred skills for immediate matching or let the worker extract suggested requirements. Activate the campaign and queue invitations. Each launch snapshots the specific resume, JD, match and campaign configuration.
4. Institutional attempts reserve one credit or PAYG spending headroom. Completed credit attempts consume the reservation. An unfinished reservation is released after 24 hours. PAYG charges settle after terminal evaluation from priced provider receipts and the policy saved at start. Reconcile unpriced receipts before closing the month. Spending limits gate new admissions based on charges and reservations.
5. **Billing and usage** shows consumption and monthly exports. Billing months use Asia/Kolkata. The organization worker closes eligible periods automatically. Platform administrators can also close an eligible past month and inspect internal provider costs. Standard term purchase and renewal currently use checkout orders.

The campaign integration tests use simulated provider responses. Configure Google test-user consent, a Postmark test server or authorized recipient, and Razorpay test mode before checking external delivery and settlement. For PostgreSQL concurrency coverage, set `WORKSPACE_TEST_POSTGRES_URL` on a disposable database and run `python -m pytest tests/test_phase3_workflows.py`.

---

## How It Works

1. **Upload** — candidate submits a resume (PDF/DOCX/TXT/DOC*) and a job description
2. **Parse** — text is extracted and sent to Gemini to build structured `CandidateProfile` and `JobProfile` objects
3. **Blueprint** — Gemini generates tailored questions and question-specific evidence checks; the backend enforces the fixed question count, section mix, difficulty, and scoring rubric
4. **Interview loop** — a single endpoint (`POST /{id}/answer`) drives the whole interview:
   - Gemini evaluates each fixed rubric criterion and returns answer excerpts as evidence
   - The backend validates evidence and score bounds, then calculates per-answer scores
   - The turn (question, answer, evaluation) is persisted
   - The service checks the blueprint for a next question:
     - **If one exists**, it's returned immediately, the candidate keeps going
     - **If none is left**, the same call calculates the final scores and recommendation in code, asks Gemini only for a narrative synthesis, marks the session `COMPLETED`, and returns the report
   - This means there's no separate "end interview" step, the last answer and the report come back in one response

```mermaid
sequenceDiagram
    participant FE as Frontend
    participant API as API Routes
    participant SVC as Services
    participant AI as Gemini AI
    participant DB as PostgreSQL

    FE->>API: Create session + upload resume/JD
    API->>SVC: Validate & store
    SVC->>DB: Persist session, resume, JD

    FE->>API: Start interview
    SVC->>AI: Extract candidate + job profiles
    AI-->>SVC: Structured profiles
    SVC->>AI: Generate interview blueprint
    AI-->>SVC: Questions + scoring criteria
    SVC->>DB: Persist blueprint
    SVC->>DB: status → READY

    FE->>API: Begin interview
    SVC->>DB: status → IN_PROGRESS
    DB-->>FE: First question

    loop Until blueprint is exhausted
        FE->>API: Submit answer
        SVC->>AI: Evaluate answer against scoring criteria
        AI-->>SVC: Score + feedback
        SVC->>DB: Persist conversation turn

        alt Next question exists in blueprint
            DB-->>FE: Next question
        else No questions left
            SVC->>AI: Generate final report from all turns
            AI-->>SVC: Scores + strengths/weaknesses + recommendation
            SVC->>DB: Persist report
            SVC->>DB: status → COMPLETED
            DB-->>FE: Final interview report
        end
    end
```

---

## Architecture

Layered architecture: routes stay thin, all business logic lives in services, all SQL is isolated in a repository layer.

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
        AI_SVCS["Profile / Blueprint / Evaluation / Report Services"]
    end
    subgraph "AI Layer"
        LLM["Gemini Client — retries, fallback, key rotation"]
    end
    subgraph "Data Layer"
        REPOS["Repositories"]
        DB["PostgreSQL (Neon)"]
    end

    FE -->|HTTP| MAIN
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
| **Structured AI output** (`response_schema` on every Gemini call) | Every AI response is validated against a Pydantic schema — no brittle regex parsing of free-form text |
| **Model + key fallback chain** in the Gemini client | Retries with exponential backoff, falls back across models (`gemini-3.6-flash` → `gemini-3.5-flash` → `gemini-3.1-flash-lite`), and alternates API keys to survive rate limits and 503s |
| **Repository pattern** | All SQL isolated from business logic — services never touch the DB directly |
| **State machine on interview status** | Prevents invalid transitions (e.g. can't submit an answer to a completed interview) |
| **STT-aware evaluation prompt** | Answer scoring explicitly discounts transcription artifacts instead of penalizing candidates for them |

---

## Difficulty, Question Count, and Scoring Contract

The interview design and scoring rules are versioned (`rubric-v1`) and stored
with each generated blueprint/report.

| Selected level | Intended experience | What questions and evaluation expect |
|---|---|---|
| Easy | Fresher / entry-level, typically 0-1 years | Fundamentals, definitions, guided application, basic reasoning; no production ownership or specialist depth |
| Medium | Independent early-to-mid-level practitioner, typically 2-5 years | Practical application, trade-offs, debugging, and concrete examples |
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

The model assigns criterion points and cites verbatim answer evidence. The
backend rejects out-of-range points, missing/duplicate criteria, and evidence
that does not occur in the answer. It computes the overall percentage as total
awarded points divided by total possible points; technical and communication
percentages are calculated separately from their fixed rubric maxima.
Recommendations are code-defined: Strong Hire at 85+, Hire at 70-84.99,
Borderline at 55-69.99, and No Hire below 55. The model writes only the
qualitative report summary, strengths, and improvement areas.

Language-model interpretation of a natural-language answer remains a
judgment—not a fully deterministic fact. The fixed rubric, evidence excerpts,
versioned prompts, bounds checks, and backend arithmetic make that judgment
visible and auditable, but not perfectly repeatable across model versions.
Existing reports remain unchanged and are labeled as legacy AI estimates;
they are not retroactively presented as current-rubric scores.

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

Interview endpoints are under `/api/v1/interview-sessions`.

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/` | Create a new interview session (difficulty + duration) |
| `GET` | `/` | List the signed-in user’s sessions (`limit` + `cursor` pagination) |
| `GET` | `/{id}` | Return session metadata and the final report, if available |
| `GET` | `/{id}/turns` | Return ordered questions, answers, and per-answer evaluations |
| `POST` | `/{id}/resume` | Upload resume |
| `POST` | `/{id}/job-description` | Upload job description |
| `POST` | `/{id}/start` | Parse documents, generate candidate/JD profiles concurrently, then generate the blueprint |
| `POST` | `/{id}/begin` | Begin the interview loop, get first question |
| `POST` | `/{id}/answer` | Submit an answer, get evaluation + next question (or final report) |

History endpoints only return sessions owned by the authenticated account. The
session list defaults to 20 results and accepts `limit` values from 1 to 100;
pass the returned `next_cursor` as `cursor` to load the next page. Session
details include the report summary and scores when the interview is complete;
the turns endpoint includes the saved answer-level feedback.

---
## Project Structure

```text
app/
├── main.py                  # FastAPI app & router registration
├── core/                    # Configuration & enums
├── db/                      # Database setup & dependencies
├── models/                  # SQLAlchemy database models
├── schemas/                 # Pydantic request/response schemas
├── repositories/            # Database queries & CRUD
├── services/                # Business logic
├── ai/                      # Gemini/LLM integration
└── utils/                   # Utility functions

---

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
- **`InterviewBlueprint.model_used` is tracked per row** — since the Gemini client falls back across models, you always know which model actually generated a given interview's questions.
- **`ConversationTurn` stores both `exchange_json` and `evaluation_json` separately** — the raw Q&A exchange is kept distinct from the AI's scoring of it, so re-evaluating an answer later wouldn't require re-storing the exchange.

---

## Getting Started

```bash
# clone and install
git clone https://github.com/Saad-V/ai-interview-platform.git
cd ai-interview-platform
pip install -r requirements.txt

# configure environment
cp .env.example .env
# set DATABASE_URL, GEMINI_API_KEY, GEMINI_API_KEY_2

# run
uvicorn app.main:app --reload
```

API docs are auto-generated by FastAPI at `/docs` once the server is running.

---

## Tech Stack

- **Backend:** FastAPI, SQLAlchemy, Pydantic / Pydantic Settings
- **Database:** PostgreSQL (hosted on Neon)
- **AI:** Google Gemini (structured output via `response_schema`)
- **Document parsing:** PyMuPDF (PDF), python-docx (DOCX)
- **Frontend:** React

---

Author
V Muhammed Saad Sabeel

## Background evaluation and report worker

Answer evaluation and final report generation run outside the live interview request.
Run the API and the worker as separate processes against the same PostgreSQL database.
The API commits each answer and its evaluation job in one transaction; the report job
waits until all answer jobs are completed or have exhausted their retries.

```powershell
# Terminal 1: API
uvicorn app.main:app --reload

# Terminal 2: durable answer-evaluation/report worker
python -m app.workers.run
```

Configure `EVALUATION_WORKER_POLL_SECONDS`, `EVALUATION_JOB_LEASE_SECONDS`, and
`EVALUATION_JOB_MAX_ATTEMPTS` in the backend environment. Apply database migrations
before starting either process:

```powershell
alembic upgrade head
```

The report page polls the session detail endpoint while `report_status` is `PENDING`
or `PROCESSING`. It displays generated strengths and improvement areas when the worker
finishes. If answer evaluation exhausts its retries, the report is still generated
from the available transcript and completed evaluations and is marked `PARTIAL`;
numeric aggregate scores are withheld for incomplete evaluation sets.

For asynchronous per-answer rubric evaluation, configure
`SARVAM_EVALUATION_MAX_OUTPUT_TOKENS` independently from the live interviewer
and general model budget. The default is 4096 tokens; ensure this is within
your Token Factory plan limit. Background evaluations make one model call in
audit mode (unverifiable evidence is scrubbed rather than prompting a second
full generation). Max-token truncation and deterministic credential/quota
errors are terminal job failures; transient network and provider availability
errors retain bounded retries.
