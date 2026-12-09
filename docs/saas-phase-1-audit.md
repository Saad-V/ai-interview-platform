# AiiN SaaS phase 1 audit and implementation plan

Reviewed 9 December 2026. Scope covers the working tree, including in-progress adaptive interview and durable evaluation changes. This is the Phase 1 deliverable.

## Repository baseline

AiiN is an account-scoped mock-interview application. React/Vite and React Router provide setup, interviewing, reports and history. FastAPI registers auth, session, resume and job-description APIs. SQLAlchemy repositories use Lakebase Postgres on Neon. Six Alembic revisions lead to `d4e6a1b8c903`. The data model centers on `InterviewSession.user_id`, with session-specific uploads, profiles, blueprint, turns, report and evaluation jobs. Historical sessions can have a null owner.

Local authentication uses Argon2, JWT bearer access tokens and hashed, rotating refresh tokens in HttpOnly cookies. Current APIs enforce account ownership. Preparation reads local uploaded documents, extracts candidate and job profiles in parallel, and saves a structured blueprint. The runtime uses a synchronous Sarvam decision plus deterministic question selection. A compare-and-set update persists a turn and queues evaluation in the same transaction. The final turn also queues reporting. The browser handles recognition and synthesis. The README still describes Gemini and synchronous reporting alongside newer worker instructions.

| Surface | Evidence |
| --- | --- |
| Frontend routes, state and speech | [Routes](../frontend/src/App.tsx), [interview page](../frontend/src/pages/InterviewPage.tsx), [context](../frontend/src/contexts/InterviewContext.tsx), [recognition hook](../frontend/src/hooks/useSpeechRecognition.ts), [report page](../frontend/src/pages/ReportPage.tsx) |
| Backend auth, APIs and runtime | [Auth routes](../app/api/v1/auth.py), [auth service](../app/services/auth_service.py), [ownership dependency](../app/api/dependencies.py), [session routes](../app/api/v1/interview_sessions.py), [runtime service](../app/services/interview_service.py) |
| Database, configuration and deployment | [Session model](../app/models/interview_session.py), [history queries](../app/repositories/interview_repository.py), [Alembic](../alembic/env.py), [settings](../app/core/config.py), [environment template](../.env.example), [operator guide](../README.md) |
| Documents, prompts and AI | [Storage](../app/utils/file_storage.py), [parser](../app/services/document_parser_service.py), [prompts](../app/ai/prompts.py), [Sarvam](../app/ai/providers/sarvam.py) |
| Jobs and tests | [Worker](../app/workers/evaluation_worker.py), [job repository](../app/repositories/evaluation_job_repository.py), [migration](../alembic/versions/d4e6a1b8c903_add_durable_evaluation_jobs.py), [backend tests](../tests), [frontend scripts](../frontend/package.json) |

## Prioritized bug and risk register

Confirmed findings follow directly from repository evidence. Risks depend on timing, deployment or model behavior. P0 gates institutional exposure, data handling or charging. P1 gates the applicable MVP workflow. P2 is a measurement-driven optimization.

| ID | Classification / severity / priority | File and function | Issue and impact | Recommended correction |
| --- | --- | --- | --- | --- |
| A01 | Confirmed / High / P0 | [file_storage.py](../app/utils/file_storage.py#L9) `save_resume_file`, `save_job_description_file` · [resume service](../app/services/resume_service.py#L57) `create_resume` · [JD service](../app/services/job_description_service.py#L57) `create_job_description` | Local paths are fixed by session and extension. A repeated same-extension upload can replace the original bytes before the unique database insert fails. Different-extension failure can leave orphan bytes. Saved metadata and interview inputs can disagree. | Write immutable objects, enforce allowed upload states, and clean up staged objects that lack committed references. Pin resume and JD versions on the attempt. |
| A02 | Confirmed / High / P0 | [session.py](../app/db/session.py#L5) `engine` | SQL echo is always on. Bound parameters can put candidate answers and resume-derived content into application logs. | Default echo off, hide bound parameters in diagnostics and review log retention before onboarding institutions. |
| A03 | Confirmed gap / High / P0 | [dependencies.py](../app/api/dependencies.py#L50) `require_owned_interview_session` · [session model](../app/models/interview_session.py) | Ownership checks isolate personal accounts. No tenant membership, institutional grants or tenant keys exist for organization workflows. | Require verified tenant context and resource-specific permissions in API, jobs, exports and downloads. Add tenant-consistent constraints before exposing organization routes. |
| A04 | Confirmed / High / P1 | [llm.py](../app/ai/llm.py#L86) `validate_provider_configuration` · [config.py](../app/core/config.py#L14) | The shipped `/v1` and conversation-model pair passes local version validation. The validator rejects `sarvam-105b-conversations` with `/v2`, a documented pairing. This blocks the v2 upgrade with that model. | Update capability validation and sample settings, preserve documented compatibility during migration, and verify schema behavior in staging. [Sarvam Chat Completion V2](https://docs.sarvam.ai/api-reference/chat/chat-completions-v2) |
| A05 | Confirmed / High / P0 | [evaluation_job_repository.py](../app/repositories/evaluation_job_repository.py#L52) `claim_next`, `retry_or_fail` · [evaluation_worker.py](../app/workers/evaluation_worker.py#L187) `_process_answer`, `_process_report` | New claims use row locking. Stale recovery reads unfenced rows, and the old worker can still write through job-ID lookups after reclaim. This can incur duplicate provider cost and overwrite output or job state. | Lock stale rows in bounded batches. Require a claim generation on all lease, failure and completion writes. Test with competing PostgreSQL workers. |
| A06 | Confirmed / High / P1 | [queue stale recovery](../app/repositories/evaluation_job_repository.py#L66) · [worker](../app/workers/evaluation_worker.py#L159) `process_one` | Lease expiry can mark a report job failed without running the terminal report projection. The student can see a permanently pending report. | Update the report projection atomically with terminal job state or reconcile it durably. Cap frontend polling and expose manual refresh. |
| A07 | Confirmed / High / P1 | [answer API](../app/api/v1/interview_sessions.py#L122) · [interview_service.py](../app/services/interview_service.py#L475) `submit_answer` | The request carries answer text and the server associates it with the current question. Overlap protection does not cover a retry after the first commit. A previous answer can become the next question's answer. | Require question ID, expected version and a client submission ID. Return the original committed receipt on retry, and reject stale submissions before inference. |
| A08 | Confirmed / High / P1 | [interview_service.py](../app/services/interview_service.py#L205) `start_interview` · [interview_repository.py](../app/repositories/interview_repository.py#L35) `claim_for_preparation` | Preparation is claimed before parser and AI calls. A process exit can leave `PARSING` with no recovery through the normal start path. | Lease preparation work or make it durable. Reconcile expiry and retry against versioned inputs. |
| A09 | Risk / High / P0 | [auth routes](../app/api/v1/auth.py), [application middleware](../app/main.py), [upload validation](../app/services/resume_service.py#L42) | No rate limiter or ingress policy is declared. File size is checked after multipart handling. Auth, uploads and paid inference can exhaust capacity. | Enforce ingress body/concurrency limits, authenticated tenant quotas, and identity/IP throttles. Require HTTPS and secure cookie settings in production. |
| A10 | Risk / High / P0 | [document_parser_service.py](../app/services/document_parser_service.py#L54) `extract_text` · [prompts.py](../app/ai/prompts.py#L43) profile prompt builders | Extension and byte limits leave parser CPU, decompression and extracted text insufficiently bounded. Untrusted text and extracted profiles can influence downstream reasoning. | Isolate parsers with archive/page/time/memory/output bounds. Separate instructions from source data, keep extraction and scoring tool-free, and verify semantic provenance along with schema. |
| A11 | Risk / High / P1 | [answer evaluation](../app/services/answer_evaluation_service.py) · [worker](../app/workers/evaluation_worker.py#L214) `_process_answer`, `_process_report` · [report schema](../app/schemas/report.py) | The worker accepts and counts unverified evidence. Report findings lack required transcript references, so bounded scores and valid shape can coexist with unsupported conclusions. | Require verified spans per finding, preserve uncertainty, and mark unsupported or unasked criteria unscored. Validate report references before publishing. |
| A12 | Risk / High / P1 | [api.ts](../frontend/src/services/api.ts) refresh interceptor · [auth_service.py](../app/services/auth_service.py#L108) `rotate_refresh_token` | Browser-stored bearer tokens are script-readable. Refresh single-flight is per tab while the cookie is shared. Legitimate cross-tab requests can look like token reuse. | Prefer same-origin deployment with memory-held bearer tokens and cross-tab coordination. Test concurrent refresh alongside revocation and reuse handling. |
| A13 | Confirmed gap / High / P0 for charging | [sarvam.py](../app/ai/providers/sarvam.py#L55) `generate_structured_output` · [provider interface](../app/ai/providers/base.py) | The adapter returns a validated result without a persistent usage receipt or financial attribution. Retries, interruptions and provider charges cannot be reconciled. | Return usage metadata, persist attempts and pricing versions, and create customer charges from independently deduplicated business events. |
| A14 | Optimization / Medium / P2 | [interview_service.py](../app/services/interview_service.py#L475) `submit_answer` · [report polling](../frontend/src/pages/ReportPage.tsx#L15) · [worker loop](../app/workers/evaluation_worker.py#L427) | Ordinary turns load full history before slicing context. Report polling loads session detail, and worker polling uses database capacity while idle. | Measure query bytes, pool waits and idle cost. Query recent context directly, assemble full transcript at completion and use a compact report status or adaptive polling. |
| A15 | Confirmed / Medium / P1 | [README](../README.md), [root route](../app/main.py), [worker entry](../app/workers/run.py), [dependencies](../requirements.txt) | Main docs describe obsolete AI/report behavior. No tracked CI/deployment manifests or API/worker readiness contracts were found. Parser dependencies are unpinned. | Update documentation, add reproducible dependencies and isolated integration CI, and publish readiness, queue age and failure signals. Rehearse restore and deployment rollback. |

History already uses cursor pagination. Review PostgreSQL plans and representative data for institutional dashboard and history queries. The audit established no N+1 regression.

## Feature gap analysis

| Capability | Status | Current behavior and remaining scope |
| --- | --- | --- |
| Personal auth, ownership and history | Implemented | Registration, refresh and owner-scoped interview APIs exist. |
| Platform and organization interfaces | Missing | Tenant lifecycle, configuration, role administration, dashboards, billing and operations. |
| Student interface | Partial | Interview setup, history and reports exist. Enrollment, profile, resume library, dashboard trends and preparation roadmap remain. |
| Institutional tenancy | Missing | Tenant keys, memberships, permissions, sensitive access audit, retention and policy controls. |
| Document extraction and matching | Partial | Extraction and structured profiles exist. Immutable versions, transparent matching, exact resume selection and campaign reuse remain. |
| Google Forms/Sheets/Drive | Missing | OAuth connections, cursor, deduplication, review queue and import retry. |
| Campaigns, invites and attempts | Missing | Campaign lifecycle, assignments, invitations, identity binding, email, preflight and governed repeated attempts. |
| Structured interviewing and voice | Partial | Persisted plans, adaptive question selection, answers and browser speech exist. Streaming, Sarvam speech, barge-in, event replay, reliable reconnect and measurement remain. |
| Asynchronous evaluation | Partial | Working tree includes durable jobs, rubric scoring and partial output. Evidence contracts, outcome coverage, feedback depth, release and notifications remain. |
| Billing and usage | Missing | Commercial plans, recharge, PAYG, cost accounting, invoices, payments, refund/reconciliation and exports. |
| Email and workflow automation | Missing | Templates, delivery events, reminders and recurring close jobs. |
| Analytics and operations | Partial | Owner history and local commands exist. Campaign/department trends, platform health, costs, delivery metrics, CI and hardening remain. |

## Target architecture

Keep one React application with lazy-loaded layouts for `/platform`, `/organization/:slug` and `/student`. Share identity, accessible primitives and API code. Gate all operations on the backend. Separate builds would duplicate the UI and release workflow today. An independently deployed admin portal remains an option if internal network policy requires it.

```mermaid
flowchart LR
  PA[Platform admin] --> UI[React app with three layouts]
  ORG[Organization portal] --> UI
  ST[Student portal and interview] --> UI
  UI -->|HTTPS and authenticated WebSocket| API[FastAPI modular monolith]
  API --> POLICY[Identity and authorization]
  API --> CORE[Students, campaigns, interviews and billing]
  POLICY --> DB[(Lakebase Postgres)]
  CORE --> DB
  CORE --> FILES[(Private object storage)]
  CORE --> SARVAM[Sarvam inference and speech adapters]
  DB --> WORK[Workers from the same codebase]
  WORK --> FILES
  WORK --> SARVAM
  WORK --> GOOGLE[Google Forms / Sheets / Drive]
  WORK --> EXT[Payment and email adapters]
  EXT -->|Verified callbacks| API
```

Deploy API and workers as separate processes from the same codebase. Start with PostgreSQL jobs and a transactional outbox, independent concurrency limits, indexed due work, recovery and bounded attempts. Add Redis or a broker when measured queue latency, fan-out, distributed limits or database wakeups justify it. Preserve the versioned deterministic runtime. Revisit LangGraph only if checkpointing and branching materially exceed what the state machine and job model cover.

### Permission model

| Principal | Proposed authority |
| --- | --- |
| Platform admin | Tenant lifecycle, flags, commercial configuration, health and aggregate cost. Sensitive support reads require purpose, approval, resource scope, expiry and immutable audit. |
| Organization owner | Ownership, membership, configuration, billing and scoped integrations. |
| Organization administrator | Organization users, students and campaigns. Billing, release, exports and sensitive reads use explicit permissions. |
| Placement coordinator | Roster, campaigns, invitations and reminders. View published outcomes and documents when granted. |
| Interviewer | Assigned campaigns and relevant interview configuration/outcomes. |
| Read-only viewer | Permitted aggregate views and published outcomes. Grant exports and sensitive reads separately. |
| Student | Own tenant profiles, resume versions, invitations, attempts and released reports. Only permitted profile fields are editable. |

Resolve tenant membership from the authenticated principal and the requested tenant selector. Enforce permission, ownership, assignment and release state for all resource accesses, including downloads, sockets and workers. Keep platform grants distinct and require MFA for privileged users. Organization suspension and membership revocation disable new actions. Apply row-level security as defense in depth with a non-owner runtime role, transaction-local tenant context and pooled-connection tests. Require short-lived signed downloads, private storage, encrypted integration secrets, configurable retention and audits without raw tokens, transcripts or documents.

### Schema and migration

| Domain | Proposed changes and invariants |
| --- | --- |
| Identity | Global users, organizations, unique per-tenant memberships, role grants, platform grants, institutional profiles and enrollment. Institutional identifiers are unique within a tenant. |
| Documents | Immutable objects, resumes and versions, JD revisions, parser jobs, profiles and match records. Keep checksum, origin, extraction version and provenance. |
| Campaigns and attempts | Campaigns, configurations, rubric versions, participant assignments, invitations, sessions, plans, transcript turns and events. Keep campaign, invitation and session distinct. Enforce attempt eligibility and cap transactionally. Pin resume, JD, rubric and plan revisions per attempt. |
| Evaluation | Job claim generation, unique evaluation-run and completion keys, criterion results, verified evidence spans, report versions and release state. |
| Commercial | Versioned plans/subscription periods, credit lots, append-only credit transactions, provider usage, rates, customer ledger, payments/webhook inbox, invoice lines, refunds and close versions. |
| Operations | Import cursors and row outcomes, integration connections, notification templates and delivery, outbox, audit and retention jobs. |

Use composite tenant-aware foreign keys and scoped indexes. Add tables and nullable links first. Keep known-owner legacy records on the existing personal access path. Assign historic data to institutions only after an approved mapping. Quarantine ownerless rows. Copy old local files using checksums and verify access before switching reads. Rehearse expand/backfill/verify/contract on an isolated Neon branch with sanitized or synthetic fixtures. Verify row counts and referential integrity before constraints tighten. Keep application rollback compatible with additive changes and rehearse snapshot restore. Use bounded pooled runtime connections where appropriate and a direct migration connection. [Neon branching](https://neon.com/branching) · [Neon connection and backup FAQ](https://neon.com/faqs)

### Google ingestion, matching and campaigns

Use Forms as the primary mapping when available since file-upload answers identify the Drive file. A configured linked Sheets range provides compatibility. Retrieve original bytes with institution-authorized Drive OAuth. Verify scopes against actual file ownership and sharing, starting with per-file access where viable. Persist cursors and row-level outcomes. Deduplicate by tenant, source/response/file identifiers and content hash as appropriate. Match exact verified institutional email or student ID within the tenant. Route conflicts, access failures and missing records for review. Manual upload uses the same versioning pipeline. [Forms responses](https://developers.google.com/workspace/forms/api/reference/rest/v1/forms.responses) · [Sheets values](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/get) · [Drive downloads](https://developers.google.com/workspace/drive/api/guides/manage-downloads) · [Drive scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)

Persist mandatory and preferred JD requirements, source references and versioned weights. Compute reproducible matching results with identified strengths, gaps and uncertainty. Use results for interview personalization. Store opaque invitation token digests, expiry, revocation and intended student/campaign bindings. Prevent raw token logging and referrer disclosure. Track invitation delivery separately from invitation validity and attempt state. Preflight shows role, format, timing, microphone test, consent and selected resume, with alternative upload and exact version pinning at start.

### Sarvam and real-time speech

The current v2 API is OpenAI-compatible and available through Sarvam's Python SDK. Validate the existing HTTP adapter against it before introducing a new SDK dependency. Separate inference, STT, TTS, embeddings and document interfaces. Keep long-lived API keys in backend provider processes and use documented server authentication. Use schema-validated outputs, bounded live context and tool-free extraction/scoring. Capture the terminal SSE usage chunk when available. [Token Factory](https://docs.sarvam.ai/api/token-factory) · [Chat completions v2](https://docs.sarvam.ai/api-reference/chat/chat-completions-v2)

| Model to benchmark | Proposed workload | Documented context and INR per million input / output tokens |
| --- | --- | --- |
| `sarvam-105b-conversations` | Live dialogue baseline | 32K, ₹10 / ₹25 introductory |
| `sarvam-105b` | Planning, extraction and evaluation baseline | 128K, ₹10 / ₹25 introductory |
| `gemma4` | Live latency and structured-output challenger | 256K, ₹35 / ₹90 |
| `glm5.3-flash` | Reasoning and rubric judgment challenger | About 1M, ₹13.5 / ₹45 |

The public model matrix lists streaming, structured output and tool calling for chat models. Measure first-token and full response latency, schema acceptance, rubric agreement, reasoning quality and cost per accepted result. Treat the tabulated rates as a time-sensitive documentation snapshot. [Model capability matrix](https://docs.sarvam.ai/api/token-factory/models) · [Sarvam pricing](https://docs.sarvam.ai/api/getting-started/pricing)

| Speech option | Pilot treatment |
| --- | --- |
| Browser recognition and synthesis | Benchmark as the low-infrastructure baseline with transcript transport and text fallback. Measure supported browsers, native voice quality, code-mixed accuracy and onset. Browser recognition has limited support and can use a browser-managed server. [MDN SpeechRecognition](https://developer.mozilla.org/en-US/docs/Web/API/SpeechRecognition) |
| Saaras v4 | Managed trial on the current realtime WebSocket, with actual partial and final transcripts and VAD. The legacy endpoint only provides final results. Test English, Hindi and target code-mixed languages, domain vocabulary and realistic audio. Public PAYG pricing is ₹0.49 per minute, billed per second. Reconcile measured audio duration with the selected transport’s usage. [Realtime STT](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming) · [Sarvam pricing](https://docs.sarvam.ai/api/getting-started/pricing) |
| Bulbul v4 Flash and v3 | Compare latency, naturalness, pronunciation and voice coverage. Pilot sentence-sized chunks over HTTP stream or persistent WebSocket. Public PAYG rates are ₹2 and ₹3 per 1,000 characters respectively. [TTS transport](https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/which-api-to-use) · [Sarvam pricing](https://docs.sarvam.ai/api/getting-started/pricing) |

Start with authenticated WebSockets for transcript events and the managed-audio trial. Retain HTTP/text fallback. Benchmark WebRTC if network impairment tests show a concrete need for media congestion and jitter controls. Own deadlines, turn detection policy, coverage, valid transitions and commitment in code. Use the model for plan and adaptive question content. Bound audio buffers, cancel old playback on barge-in, deduplicate submissions and restore from the last committed event sequence. Keep recording optional and subject to access and retention settings. Instrument p50/p95 speech-to-first-partial, end-of-utterance to final transcript, model first token, first audible response and complete turn latency, with error and reconnect rates by browser, language and network.

### Evaluation and student feedback

Freeze the transcript, plan and rubric at completion. Commit the completion outbox event and evaluation work atomically. Keep final evaluation independent of the live path. Evaluate role knowledge, correctness, coverage, reasoning, practical application, project understanding and communication against versioned criteria. Store question IDs, turn IDs, excerpt offsets and timestamps. Use code for scoring totals, evidence verification and coverage, with explicit states for unasked criteria, uncertain transcripts and abandoned interviews.

The final report contains overall assessment and coverage, evidenced strengths and weaknesses, question-level correctness and completeness, stronger-answer examples, prioritized practice and a preparation roadmap tied to observed gaps. Synthesis consumes validated findings and rejects unsupported transcript claims. Preserve queued, processing, complete, partial and failed states with fenced retries. Validate against human-rated examples across target roles, languages and incomplete cases. Publish versioned reports under student and organization release rules, then send authorized notifications.

### Billing, payments and communication

Allocate monthly, six-month and annual subscription credit lots and independent recharge lots. Reserve at attempt start, settle on an explicit billable event and release expired or interrupted reservations by policy. Configure lot order and expiry. Use unique keys for reservation, settlement, release, payment grants and reversals. For PAYG, meter eligible usage without a prepaid interview quota, reserve spend headroom, alert before limits and suspend new starts when billing controls require it.

Capture provider request ID, service/model, input/output/cached/reasoning tokens where available, STT audio units, TTS characters, and storage, parsing and embedding usage where relevant. Attribute usage to tenant, campaign, student and session as applicable. Attach timestamps, effective rate versions, currency, source and reconciliation state. Unknown usage on an interrupted stream stays unknown until reconciled. Track infrastructure expense, overhead, selling price and margin independently. Version per-tenant fees, markups, discounts, taxes and rates. Keep ledger entries append-only with explicit reversals and adjustments. Retain provider retry costs internally even when the commercial policy does not charge for them.

Assuming India-first sales, evaluate Razorpay first and Cashfree as an alternative. Verify supported mandates, intervals, methods, refunds, failure handling and merchant onboarding in sandbox. Keep a provider abstraction. Validate callbacks over raw data, persist a unique provider event, verify payment/order/currency/amount, and apply monotonic transitions with a separate unique business key for credit allocation. Display pending status until server-side verification. [Razorpay plan intervals](https://razorpay.com/docs/api/payments/subscriptions/create-plan/) · [Razorpay webhook verification](https://razorpay.com/blog/payment-gateway-webhooks-india/) · [Cashfree subscriptions](https://www.cashfree.com/devstudio/subs)

Run monthly close by tenant, period and version. Reconcile payments and provider totals and preserve closed snapshots. Organization views show interview counts, campaign/session usage, service units, credits, recharge, billable totals and invoices. Platform views also show provider spend, allocated overhead, revenue, markup and profitability. Generate authorized PDF invoices and CSV usage exports from the same snapshots. Apply late events or refunds as auditable adjustments.

Choose SES if AWS delivery operations fit the deployment. Compare Postmark for managed transactional templates and delivery callbacks. Use an outbox for onboarding, account/interview invites, reminders, rescheduling, completion, report release, renewals, low credit, recharge, failures, statements and invoices. Store delivery IDs, accepted/delivered/bounced/complained state, retries and suppression. [SES event destinations](https://docs.aws.amazon.com/ses/latest/dg/event-destinations-manage.html) · [Postmark developer guide](https://postmarkapp.com/developer/)

## Implementation roadmap

| Phase | Delivery order | Exit criteria |
| --- | --- | --- |
| **1 — Repository Audit, Architecture, and Technical Foundation** | Audit, risk register, gap analysis, architecture and prioritized plan. Record provider and data model verification boundaries. | Deliver findings before major changes. Record tests, frontend checks and offline migration baseline. |
| **2 — Multi-Tenant SaaS Foundation and Three Interfaces** | Address A01–A03 and relevant A09–A12 controls. Add tenancy, RBAC, legacy-compatible migrations, private storage, audit and the three portal layouts, with organization/student/platform dashboards and analytics foundations. | Two organizations operate in isolation across all roles. Student ownership, legacy access, grants, and download denials pass integration tests. |
| **3 — Organization Workflows, Campaigns, and Commercial Billing** | Implement Forms/Sheets/Drive and manual ingestion, immutable documents, matching, campaigns, bulk invitations and email, preflight and repeated attempts. Add plan periods, recharge, PAYG, pricing, usage accounting, payments and initial reports/invoices. | Import to invitation works. Replay, reconciliation, refund and concurrent-reservation tests preserve ledger balances. Tenant staff can see usage and purchase credits. |
| **4 — Sarvam-Powered Real-Time AI Interview Engine** | Address A04, A07 and A08. Validate v2, benchmark browser and Sarvam speech, add streaming TTS, turn detection, barge-in, preparation recovery, reconnect, persisted events and actual provider receipts. | A student can resume and finish a voice interview. Duplicate submissions return the same receipt. Pilot latency targets set from baseline are met on the agreed device/language matrix. |
| **5 — Asynchronous Evaluation, Student Reports, Analytics, and Production Readiness** | Address A05–A06, A11, A14 and A15. Fence claims, validate evidence and release full reports. Build institutional trends, platform margin dashboards, billing close/exports and deployment operations. | A tenant completes the full lifecycle with scoped reports, reconciled billing and recovery. Exercise tenant policies, worker failover, interrupted interviews, evidence failures, financial replay and restore. |

## Verification and limits

- **Python tests:** 134 passed with one PyMuPDF import deprecation warning. The first attempt hit Windows temp-directory permissions. Rerunning in writable scratch space cleared all seven setup errors.
- **Frontend lint:** Passed with three warnings. Two concern Fast Refresh exports in `InterviewContext.tsx`, and one concerns an effect dependency in `ReportPage.tsx`.
- **Frontend production build:** TypeScript and Vite passed. The largest emitted JS chunk was 497.33 kB before gzip and 157.20 kB compressed.
- **Migrations:** Alembic has one head and generated offline PostgreSQL SQL from base through `d4e6a1b8c903`. No live database migration or rollback was exercised.
- **External verification:** Provider findings use official documentation. Live Sarvam behavior, browser audio and latency, institutional OAuth/file sharing, real PostgreSQL worker timing, payment settlement and email deliverability require isolated staging verification.
