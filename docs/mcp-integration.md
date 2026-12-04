# CRM MCP server

The CRM exposes three MCP tools so the Binux Telegram agent (Hermes profile
`binux_crm2`, bot `@binux_crm_build_bot`) can turn an approved list of
businesses into customers. The agent finds numbers itself with its own web and
browser tools; the CRM only judges and stores the list it is given.

## Request path

1. Hermes spawns `python -m mcp_server` as a stdio child process and discovers
   its tools.
2. The agent collects candidate businesses and calls `propose_customer_import`.
3. The MCP server normalizes every row, rejects duplicates and invalid rows,
   and returns a `proposal_id` plus a `content_hash`. **Nothing is saved.**
4. The agent shows the rows in Telegram. The owner replies with approval.
5. The agent calls `commit_customer_import(proposal_id, content_hash)`.
6. The server re-checks each row against a fresh duplicate index, creates the
   ready rows in their own savepoints, and returns per-row results.

The domain rules live in `crm/services/customer_import.py`; the MCP layers
(`mcp_server/tools.py` and `mcp_server/proposals.py`) only carry arguments,
proposal state, and the approval hash. `Customer.clean()` still enforces phone
uniqueness when an approved row is saved, so the model remains the final guard.

## Tools

| Tool | Purpose |
| --- | --- |
| `search_customers(query, limit)` | Find existing customers by name, business name, customer number, or phone number. Iranian numbers match in every documented form. |
| `propose_customer_import(rows)` | Normalize, validate, and de-duplicate up to 50 rows. Returns `ready`, `duplicate`, and `invalid` rows plus `proposal_id` and `content_hash`. Writes nothing. |
| `commit_customer_import(proposal_id, content_hash)` | Create the ready rows of one approved proposal. Idempotent per proposal. |

Hermes prefixes discovered tools with the server name, so the model sees
`mcp_binux_crm_propose_customer_import` and so on.

## Row fields and defaults

- `name`, `business_name`, `business_type`, `phone`, `source`, `source_url`.
- At least one of `name`, `business_name`, or `phone` is required.
- `source` accepts the Persian labels (`تماس تلفنی`, `دیوار`, `حضوری`, `سایر`)
  and the stored codes; an unknown value becomes `other`.
- `source_url`, when present, is appended to the customer notes as
  `منبع: <url>` so a found number stays traceable.
- New customers are always `بدون تماس` (`no_contact`), have no assignee, and are
  `uncategorized`, so their `customer_number` has no prefix. `ارسالی` is never
  set here because it requires an active assignee.

## Duplicate rules

The rule is the CRM's phone-uniqueness rule, recorded in `docs/domain-glossary.md`:
a number is registered once, and the check covers every lifecycle state —
active, completed, archived, and Trash. So a row is rejected when a normalized
phone key matches any of the three phone fields of any customer, or when an
earlier row in the same batch already used that key. Rejections are reported
with the `customer_number` that holds the number, never skipped silently or
merged into the existing customer.

`search_customers` helps the agent spot a clash before proposing. It matches
names literally and matches Iranian numbers in every documented form; a number
written in a form `crm/phones.py` cannot normalize is only found literally.

## Approval and audit

Approval is a Telegram message relayed by the agent, so the server cannot prove
a human pressed approve. Four controls bound the risk: a commit requires the
exact `content_hash` of the rows the owner was shown, each proposal can be
committed once, an uncommitted proposal expires after 30 minutes, and a
committed result is kept for 24 hours so a retry returns the same numbers.
Proposals are held in the server process only, so restarting it drops them and a
late retry answers `proposal_not_found` instead of repeating the batch. Every
call logs counts and the proposal id only — never phone numbers or notes. A bad
batch can be moved to Trash in the CRM and restored or purged by the existing
lifecycle.

## Hermes configuration

Add this to `~/.hermes/profiles/binux_crm2/config.yaml` and restart the gateway
(or reload MCP from the agent):

```yaml
mcp_servers:
  binux_crm:
    command: /home/dev/binux-crm2/.venv/bin/python
    args: ["-m", "mcp_server"]
    cwd: /home/dev/binux-crm2
    env:
      DJANGO_SETTINGS_MODULE: config.settings
      DJANGO_DB_PATH: /home/dev/binux-crm2/db.sqlite3
    timeout: 30
```

The server is stdio-only: no public endpoint, no bearer token, and no
CSRF-exempt web route. Do not expose it over HTTP without a separate security
issue.

## Checks

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
```

Tests never touch real customer data; they create their own records in the test
database. For a manual check, point `DJANGO_DB_PATH` at a scratch database.

## Out of scope

A remote or multi-tenant transport, a review screen inside the CRM, an audit
column recording the creating agent, bulk delete, and any change to the model or
provider the agent uses.
