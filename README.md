# Binux CRM

A Persian RTL, learning-first Django CRM for internal customer and work management. The customer workflow and the manager-only receipts-and-payments ledger store records in SQLite and require team login; every CRM page, including display-only roadmap destinations, is available only after team sign-in. See `AGENTS.md`, `PRODUCT.md`, and `docs/` for project rules, architecture, setup, and the agreed customer lifecycle.

## Run locally

Use Python 3.11+ (with `venv` installed):

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

If Python's `venv` module is unavailable, use `uv venv --python 3.11 .venv` and `uv pip install --python .venv/bin/python -r requirements.txt`. Before first use, initialize the database with `.venv/bin/python manage.py migrate`, create an administrator with `.venv/bin/python manage.py createsuperuser`, then visit `/admin/` to create team users. Run `.venv/bin/python manage.py test` for the suite. See `docs/setup.md` for lifecycle maintenance and security boundaries.

For optional desktop/mobile keyboard and no-JavaScript browser checks, install `playwright` in the local environment and run `.venv/bin/python scripts/browser_smoke.py` while the Django server is running. Point `CHROME_PATH` at an installed Chrome/Chromium binary if it is not at `/usr/bin/google-chrome`; use `CRM_BASE_URL` if the server is not on port 8000. This browser dependency is deliberately not required to serve the app.

**Local preview only.** `config/settings.py` deliberately enables debug and uses an unsafe local secret. Never expose this server publicly or deploy these settings. Production needs separate security, authentication, storage, and deployment decisions.

## Follow one Django request (#1–#2)

1. The browser asks for `/internal/office-inventory/` (or `/` redirects there).
2. `config/urls.py` delegates to `crm/urls.py`; the named route `crm:office_inventory` calls `crm.views.display_page` with `page_key='office_inventory'`.
3. The view reads the fictional page definition from `crm/catalog.py` and passes `page`, `section`, `sections`, and `current_page` into `crm/page.html`. It does **not** query a database.
4. `crm/page.html` extends `crm/base.html`. The base draws the shared header and sidebar; the child fills `{% block content %}` with this page's preview. The sidebar generates links via `{% url %}` and marks the current route with `aria-current="page"`.
5. CSS styles the layout; JavaScript only toggles sidebar groups and mobile/collapsed navigation. If scripts are disabled, all links remain available.

**Exercise:** In `crm/catalog.py`, change a demo description, reload, and trace where its text appears. Add a new page definition and use `reverse('crm:<name>')` in the Django shell to inspect its named URL.

## Customer workflow request path (#4)

1. Every CRM application page requires a Django team session. An anonymous request is redirected to the public login page with its requested destination preserved; Django admin uses its own login.
2. `crm/urls.py` maps the customer list/form to `crm/views.py`; `CustomerForm` validates fields and requires an assignee when status is `ارسالی`.
3. `crm/models.py` persists the customer and status timestamps in SQLite; the database constraint also rejects `ارسالی` without an assignee.
4. Customer list, Follow-up, Tasks, Completed, Archive, and Trash views filter separate lifecycle states and render the customer templates under `templates/crm/`.
5. `process_customer_lifecycle` applies rejected-customer archive transitions and retention purges; production must schedule it before using real customer data.

**Learning exercise:** Trace a blank form submission through `crm/urls.py`, `CustomerForm`, `Customer.save()`, and the rendered list. Compare the validation error for an unassigned `ارسالی` customer to the database constraint.

## Receipts and payments request path (#71)

1. The sidebar's «مالی» group links to `/finance/receipts-payments/`; `crm/urls.py` maps it to `crm.views.receipts_payments`, guarded by `login_required` and `manager_required`.
2. The list view reads `ReceiptPayment` rows and aggregates receipt and payment totals; `crm/formatting.py` renders each amount with Persian digits, «تومان», and Jalali dates through the `toman`/`jalali_date` filters from `crm/templatetags/crm_format.py`.
3. The «ثبت دریافت/پرداخت» form talks to `crm.views.receipts_payment_create`, which builds `ReceiptPaymentForm`. Its `TomanField` parses `۲٬۰۰۰٬۰۰۰` into `2000000` and `JalaliDateField` turns `۱۴۰۴/۰۹/۱۳` into the Gregorian date the model stores. All fields are optional, so an empty form is a valid entry.
4. A valid submit sets `created_by` to the signed-in manager, saves, and redirects to the list with a status message (POST/redirect/GET); an invalid submit re-renders field errors.
5. `receipts_payment_update` reuses the same form for correction; the ledger has no delete route, lifecycle state, or customer link.

**Learning exercise:** Submit `abc` and then `۲٬۰۰۰٬۰۰۰` in the amount field and compare the `cleaned_data`. Then open an existing entry for editing to see `JalaliDateInput` turn the stored date back into `۱۴۰۴/۰۹/۱۳`.

## Remaining roadmap learning steps (#3, #5–#6)

- **Finance / view context:** The receipts-and-payments ledger is a live model, form, and view (see the path above); follow `crm/catalog.py` → `crm:receipts_payments` → the aggregate in `crm/views.py` → the rendered totals. The other finance pages remain fictional view-context demos.
- **Contracts / template includes:** Both contract pages reuse `crm/partials/contract_preview.html` with different `contract_state` values. Edit the partial once and check both routes.
- **Servers and agents / test client:** Run `.venv/bin/python manage.py test crm`. Tests cover the display pages plus authenticated customer behavior, validation, and lifecycle boundaries.

The remaining finance pages and the other menu groups are roadmap placeholders. Do not treat demo samples as real operational state. Issue #25 connects customer call history to Noghtefone webhooks, with a manual read-only backfill. See `docs/noghtefone-integration.md`. No other external integrations are authorized without a provider- and behavior-specific issue.

## Project guidance

- `AGENTS.md` — workflow, branch/PR rules, safe data handling, educational handoff, and verification requirements.
- `docs/architecture.md` — current request path and future customer-domain boundaries.
- `docs/setup.md` — environment, run, test, and migration guidance.
- `docs/domain-glossary.md` — approved product terms, customer lifecycle, and open decisions.
- `docs/noghtefone-integration.md` — Noghtefone webhook setup, secrets, matching rules, and open provider questions.
- `docs/mcp-integration.md` — CRM MCP tools, approval flow, duplicate rules, and the Hermes profile configuration.
- `.github/ISSUE_TEMPLATE/feature_request.md` — scoped, testable feature and learning issue template.

## Assets

The self-hosted Vazirmatn font is redistributed under the SIL Open Font License; see `static/crm/OFL.txt`. The icons are local inline SVGs. There are no runtime third-party requests.
