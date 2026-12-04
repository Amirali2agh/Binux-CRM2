# Architecture and implementation map

## Current application (verified in the repository)

The current app is a server-rendered Django site. Customer records persist in the configured local SQLite database. Every CRM application page requires a Django team session, including display-only roadmap pages; the public login screen is the only application page available before sign-in. CRM access is enforced by explicit roles. The temporary role rollout promotes every account existing when migration `0010_elevate_existing_users_to_manager` is applied to `CRM Manager`; future accounts receive no role automatically, and marketer access remains pending the owner's decision. Django admin retains its separate authentication. A manager-only receipts-and-payments ledger (issue #71) stores Toman amounts; the remaining non-customer roadmap pages are display-only and use clearly fictional examples.

A request follows this path:

1. `config/urls.py` includes the CRM URL configuration.
2. `crm/urls.py` defines named CRM routes; `login_required` protects the application views, while the login and logout routes remain separately available.
3. `crm/views.py` resolves pages, filters customer records, and totals ledger entries; `crm/forms.py` validates customer input and parses Toman amounts and Jalali dates.
4. `crm/models.py` stores customer fields, assignment, lifecycle timestamps, ledger entries, and database constraints; `crm/catalog.py` holds the remaining static demo content and shared menu.
5. `templates/crm/base.html` renders the shared shell; customer templates render forms and filtered lists; `static/crm/app.css` and `static/crm/app.js` provide styling and navigation behavior.
6. `crm/tests.py` exercises display routes, authentication, form validation, ledger totals, persistence, and lifecycle behavior; `crm/test_noghtefone_webhook.py` covers call ingestion; `crm/test_support.py` holds helpers shared by those test modules.

This map distinguishes live customer and ledger records from the remaining fictional `catalog.py` demo rows; demo rows are never business data.

## Product roadmap

The menu is an information architecture map. The first real workflow is customer management, including its customer list, follow-up view, assigned work, completed customers, archive, and trash lifecycle. Issue #71 makes the receipts-and-payments finance destination a manager-only ledger; the other menu areas remain unimplemented roadmap items until an issue defines their business rules.

Issue #25 selects one narrow integration: Noghtefone call ingestion. Signed webhooks enter through `crm:noghtefone_webhook`. Provider HTTP, HMAC verification, and provisional payload parsing stay in `crm/integrations/noghtefone/` and `crm/integrations/noghte.py`. `crm/call_ingestion.py` associates a provider-neutral outcome with a customer. `sync_noghte_calls` is the operator-run outbound backfill. Credentials come from `NOGHTE_WEBHOOK_SECRET` / `NOGHTE_WEBHOOK_SECRET_PREVIOUS` and the file named by `NOGHTE_API_KEY_FILE`. No scheduler is configured. The flow does not place calls or store transcripts. Before adding any further provider, document the user workflow, system of record, fields exchanged, authentication/secret handling, retries, duplicate handling, and failure behavior in a scoped issue.

Issue #67 adds a second narrow integration: a local MCP server for the Binux Telegram agent. `mcp_server/` exposes `search_customers`, `propose_customer_import`, and `commit_customer_import` over stdio and imports its rules from `crm/services/`. The agent runs the search for business numbers itself; the CRM only judges and stores an approved list. Duplicate detection follows the phone-uniqueness rule across every lifecycle state, and `Customer.clean()` remains the final guard on save. Proposals live in the server process with a content hash and a 30-minute expiry, so a commit cannot be replayed or changed after approval, and a committed result is kept for 24 hours. The server is never exposed over HTTP.

Issue #71 adds the `ReceiptPayment` ledger behind the named routes `crm:receipts_payments`, `crm:receipts_payment_create`, and `crm:receipts_payment_update`, all guarded by `manager_required`. `TomanField` and `JalaliDateField` in `crm/forms.py` convert user input into an integer Toman amount and a Gregorian date, `crm/formatting.py` renders Persian digits and Jalali text, and the list view aggregates receipts, payments, and their balance. Entries have no lifecycle state, no delete route, and no customer link in this issue.

The manager call dashboard is the named route `crm:manager_dashboard`, guarded by `manager_required`. It aggregates only provider-linked `CallRecord` rows from the last 30 days by recorded call time, applies query-string filters before aggregation, and charts the same filtered queryset. `CallSyncRun` tracks the operator-run API backfill separately from webhook delivery records so the dashboard can report unknown, incomplete, or failed data collection without making live provider requests.

## Intended customer-domain boundaries

The agreed customer attributes and lifecycle are recorded in `domain-glossary.md`. The customer domain now follows these boundaries:

- Keep customer identity and lifecycle state in Django's domain/model layer, not in template-only logic.
- Use named routes and ordinary Django forms/views unless the issue establishes a justified API requirement.
- Enforce required assignment when status is `ارسالی` on the server and in a database constraint, not only by coloring a browser field red.
- Enforce phone-number uniqueness in the model layer. Deciding whether two values are the same number requires Iranian-format normalization across all three optional phone columns, which a plain SQLite unique constraint cannot express. Writes that bypass the model layer (concurrent creates that both validate before either commits, a future `bulk_create`, or a raw `QuerySet.update`) can still store a duplicate; closing that gap would need a normalized phone-key model and is deferred until an issue requires it.
- Keep active, completed, archived, and trash views distinct. A customer must not appear in the active list after it leaves that lifecycle state.
- Make delayed transitions and retention rules idempotent, timestamp-based, testable, and recoverable where specified.
- Do not introduce extra models, roles, statuses, integrations, or automatic side effects without an issue or an explicit product decision.

These boundaries apply to the implemented customer workflow and constrain future changes.

## Learning path

Use the real feature to teach Django incrementally: route and view, form validation, model and migration, template rendering, tests, then lifecycle handling. Explain each layer using the actual changed files and a short request-to-response or state-transition trace. Avoid teaching with invented helper abstractions that the project does not use.
