# Product and domain glossary

The English term is used in code and documentation; the Persian label is the current UI wording. This glossary records owner-provided behavior. Anything listed as an open decision must not be guessed by an implementation agent.

## Customer record

A customer is a person or business managed by the internal team. Agreed attributes:

- Customer name
- Business type and business name
- Primary, secondary, and tertiary phone numbers (all optional)
- Customer status
- Customer type/source: phone call, Divar, in person, or other
- Address
- Notes/description

All fields are optional. A missing status defaults to `بدون تماس`. Existing phone values remain primary numbers when optional second and third numbers are introduced. `ارسالی` is the exception to optional assignment: it cannot be saved without an active Django user assigned.

## Phone number uniqueness

A number can be saved only once. A customer form or model save is rejected when any of the three phone fields matches a number already stored on another customer, or on another phone field of the same customer. The check covers every record regardless of lifecycle state: active, completed, archived, and trash. The rejection is a field error on the offending phone field, and the message names the customer that already holds the number and where that record lives.

Iranian spellings of one subscriber count as the same number, exactly as call matching already treats them: `09121234567`, `+989121234567`, `989121234567`, `9121234567`, and Persian-digit forms. Numbers are still stored exactly as typed; the format itself is not rewritten. Values that are not recognizable Iranian numbers compare after removing whitespace, so a number saved before this rule still matches itself.

Phone numbers remain optional, and a customer may store up to three different numbers. Records saved before this rule may still share a number; it is refused only when a phone field is written, so unrelated edits and lifecycle transitions keep working. Resolving those records is an open product decision.

## Customer category

Each customer has exactly one category, independent of business type and customer source:

- `کسب‌وکار خرد` — Micro business
- `شرکت` — Company
- `مشتری CRM` — CRM customer
- `مشتری ERP` — ERP customer
- `نامشخص` — Uncategorized; default for existing and newly created records until a team member selects a category

The customer list provides an all-categories tab and one tab per category. Categories are not inferred from business type, source, or customer status.

## Customer statuses

Use the exact product labels in the Persian UI. English code-facing labels below are descriptive mappings, not a mandate to change the UI wording.

- `بدون تماس` — No contact
- `رد شده` — Rejected
- `پیگیری` — Follow-up
- `ارسالی` — Sent: something must be sent to the customer, or something is expected from them. This status requires assignment to a team member. If no assignee is selected, the assignment field must be visibly marked as an error (red), and the record must not be accepted as a valid `ارسالی` state. The customer also appears in the Follow-up view.
- `تماس مجدد` — Call again
- `انجام شده` — Completed: the customer appears in a separate completed-customers view.

Changing status updates the status-change timestamp. Restoring from either Archive or Trash sets status to `پیگیری` and stores the restoration origin so the Follow-up view can say where the customer returned from. Other transition-specific behavior remains open unless specified by an issue.

## Customer type/source

- `تماس تلفنی` — Phone call
- `دیوار` — Divar
- `حضوری` — In person
- `سایر` — Other

## Assignment and task view

A customer can be assigned/referred to one active Django user. The Tasks view lists assigned customers that are not archived or in Trash, including completed customers if they remain assigned. Team accounts are provisioned through Django administration; there is no public self-sign-up or role hierarchy. Task dates/reminders and a separate task entity are not part of this workflow.

## Follow-up view

Customers with status `پیگیری` appear in the Follow-up section. Customers with status `ارسالی` also appear there. This view is a filtered presentation of customer work unless a later issue defines separate follow-up records.

## Completed customers

Customers explicitly set to `انجام شده` appear in a separate completed-customers view. This is not the archive and is not the trash.

## Archive

The archive is separate from trash. It contains manually archived customers and rejected customers automatically moved there two elapsed hours after their status-change timestamp. Both kinds appear in the same archive list; no separate archive category is required. A customer in the archive can be restored to Follow-up before expiry, with the origin recorded. Archived records are retained for two elapsed months (60 days), then permanently deleted.

## Trash

Deleting a customer moves it to trash rather than deleting it immediately. It remains recoverable for 10 elapsed days after deletion, then is permanently deleted. Restoring from trash is allowed before expiry and sets status to Follow-up with the origin marked as Trash. Trash is not the archive.

## Receipts and payments ledger

The «دریافتی و پرداختی» finance destination stores one record per money movement (issue #71). Agreed attributes:

- Kind `نوع`: `دریافتی` (receipt, the default) or `پرداختی` (payment)
- Amount `مبلغ (تومان)`: a whole Toman amount stored as an integer; Persian and Arabic-Indic digits plus grouping separators are accepted on input; blank means unknown; a value is capped at 999,999,999,999,999 Toman
- Subject `بابت`: what the money movement was for
- Counterparty `طرف حساب`: who paid or was paid
- Method `روش پرداخت`: `نقدی`, `کارت به کارت`, `واریز بانکی`, `چک`, or `سایر`; blank allowed
- Date `تاریخ`: an optional Jalali date entered as `۱۴۰۴/۰۹/۱۳`, stored as a Gregorian date and displayed in Jalali
- Reference `شماره پیگیری / چک`
- Notes `توضیحات`
- Creator `ثبت‌کننده`: the manager who stored the entry, set by the system rather than the form

All fields are optional, so an entry with no amount and no reason is valid; a missing kind defaults to `دریافتی`. Amounts cannot be negative or fractional, and a grouping separator is accepted only in proper thousands groups (`۱٬۰۰۰٬۰۰۰` is valid, `1,5` is not): the form rejects the rest with a field error and a database check constraint backs the non-negative rule. The list shows entries newest first with totals for receipts and payments. The balance is receipts minus payments, and entries with an unknown amount are excluded from the totals rather than counted as zero.

The ledger has no status, archive, trash, restore, or retention rule, and this issue adds no delete action; a mistake is corrected by editing, which keeps the original creator. There is no uniqueness rule: repeated submissions create separate entries, and the ledger does not de-duplicate them. Only a manager can read or write the ledger, matching the existing finance access model. No external accounting service, notification, or other side effect is involved.

## Integrations

Issue #25 connects CRM call history to Noghtefone. Signed webhooks are the primary ingestion path. `sync_noghte_calls` is an operator-run, read-only outbound backfill. Neither path places calls. No scheduler is configured. Details and open provider questions are in `docs/noghtefone-integration.md`.

Iranian numbers `0912…`, `+98912…`, `98912…`, and `912…` are the same subscriber. Each customer has three phone fields, and a call matches when any of those fields normalizes to the call number. A call is associated only when exactly one customer has that key and that customer is not archived or in Trash. Unknown numbers are stored on a delivery row and are not attached. A number shared across customers, on any of the three fields and including an archived or trashed record, is ambiguous and is not attached. New duplicates cannot be entered; a shared number only survives from records saved before phone uniqueness was enforced.

- `call.answered`, and provider status `answered`, map to call outcome `answered` and customer status `رد شده` (Rejected).
- `busy`, `failed`, `missed`, and `no_answer` map to call outcome `call_again` and customer status `تماس مجدد` (Call again).
- Any other non-empty status, and a call event with no status, is outcome `unknown` (`نامشخص / پشتیبانی‌نشده`). It is recorded and does not change the customer.
- Webhook idempotency uses `X-Noghte-Delivery` and the event id. The same provider call id updates one call record. An operator save locks the outcome so later provider events do not overwrite it. A customer-status change newer than the call time is preserved.
- The webhook signing secret is read from `NOGHTE_WEBHOOK_SECRET`, with `NOGHTE_WEBHOOK_SECRET_PREVIOUS` during rotation. The backfill bearer token is read from the restricted file named by `NOGHTE_API_KEY_FILE`. Secrets are not logged or committed. Command output contains aggregate counts, never phone numbers.
- Inbound webhook calls can match the caller. The backfill requests outbound history only. Other external providers remain undecided.

## Open product decisions

- How pre-existing duplicate phone numbers are resolved; the exact provider payload fields are listed in `docs/noghtefone-integration.md`.
- Exact transition behavior for statuses other than the documented archive/trash restore flow.
- Which hosting scheduler will periodically run `process_customer_lifecycle` and how its failures will be monitored; no deployment target has been selected.
- Which additional external services will be integrated and which one owns each shared field.
- Whether receipts and payments should reference a customer or a contract, and whether a picker or a customer number is the better selector.
- Whether ledger entries need an edit audit trail or a soft-delete/restore lifecycle like customers.
- Whether amounts should also support Rial or another currency, and whether anyone besides managers should access the ledger.
