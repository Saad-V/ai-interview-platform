# Phase 5 reports and operations

## Reports and sharing

The API records interview completion and creates the report job in the same database transaction. Each answer has its own evaluation job. The report waits for answer jobs to finish or exhaust their retry budget. The worker uses row locks and the job attempt number to fence stale writes. A terminal report job publishes a failure state with any available verified findings in the same transaction.

The report stores question and turn identifiers, exact transcript excerpts, and zero-based character offsets with an exclusive end. It exposes verified coverage and ranks the strongest evidence and largest rubric gaps. The preparation roadmap pairs gaps with question topics and measurable practice. Unverified claims and unasked competencies contribute no score. The overall score requires full evidence coverage. Existing reports remain available in student history under their original scoring rules.

Students see their own reports automatically in **Interview history and reports**. A campaign owner or administrator can release or withdraw an evidence-backed attempt report in **Campaigns → Campaign outcomes**. Authorized campaign staff can view shared reports and competency aggregates. Report reads, releases, and withdrawals are audited. Each shared report identifies its exact attempt and pinned resume version. Platform administrators have aggregate and operational views.

## Month-end billing

Use **Platform administration → Commercial settings** to select an organization and period. The period groups attempt usage by billing month and other usage by its recorded time in Asia/Kolkata. Enter verified prices for receipts awaiting reconciliation. The organization worker settles eligible attempts and closes past months. The manual close uses the same logic, rejects unsettled attempts, and returns the existing invoice on replay. Invoices snapshot attempt charges, consumed credits, and provider-unit totals.

Use the checkout identifier from **Billing and usage** to reconcile captures and processed refunds against Razorpay. The ledger deduplicates provider objects across webhooks and reconciliation requests. [Razorpay refund listing](https://razorpay.com/docs/api/refunds/fetch-multiple-refund-payment)

The platform report shows cash movements recorded in the selected month, PAYG charges, estimated sales allocated per redeemed subscription or recharge credit, priced provider costs by operation, and the operator's monthly overhead allocation. It computes estimated margin after overhead is entered and recorded usage is reconciled. Record an explicit zero when applicable. The estimate can change when refunds alter remaining credit value. Gateway fees, taxes, and other costs require independent accounting or inclusion in the overhead allocation. Organizations see their own consumption, balances, invoices, checkout history, and exports.

## Deploy

1. Build the frontend with `npm ci` and `npm run build` from `frontend/`. Serve `dist/` with an HTML fallback for client routes. Forward `/api/` to the API and support WebSocket upgrade for managed voice.
2. Build the backend from the root with `docker build -t aiin-backend .` or install the backend requirements in Python 3.12. Use the same release for the API, evaluation worker, and organization worker. Attach a private durable document volume. The container runs as UID 10001 and expects the document directory to be writable by that user. Install LibreOffice separately in deployments that support legacy DOC conversion.
3. Set the database connection, authentication and integration secrets, `PUBLIC_APP_URL`, secure cookies, allowed origins, and `DOCUMENT_STORAGE_ROOT`. Run `python -m alembic upgrade head` once using the migration database connection. Start the API, `python -m app.workers.run`, and `python -m app.workers.organization_worker` as independently supervised processes.
4. Probe `GET /health/live` and `GET /health/ready`. Readiness checks the database and expected report schema. Watch the authenticated `GET /api/v1/platform/operations` metrics for queue age, expired claims, evaluation failures, unsettled billing, and uncertain delivery. Tie worker restarts to process exit and investigate a rising queue age even when the API is ready.

## Recovery and pilot checks

- Before deployment, back up the database and private document volume at a consistent point. Retain the existing encryption key and reference the deployed settings. Restore into an isolated environment with outbound deliveries disabled. Check row counts for interviews, reports and invoices, download a restored resume through the authenticated endpoint, and verify a checkout replay changes the ledger at most once.
- To roll back an application release, stop both workers and deploy the previous API, frontend, and workers together. Retain the additive schema and take a new backup before any database recovery. An older evaluation worker does not honor the new write fence, so avoid running old and new workers together.
- Rehearse starting a campaign, accepting an invitation, completing an interview, reviewing a partial and full report, releasing and withdrawing staff access, and closing an eligible billing month. Test that a second organization and the platform account cannot open sensitive reports. Use provider test environments for Google consent, Postmark delivery and Razorpay capture/refund. Confirm actual interview feedback and assessment fairness with representative student responses before institutional rollout.
