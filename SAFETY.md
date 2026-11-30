# Night Clerk — safety, as enforced in code

This document describes mechanisms, not intentions. Every claim maps to a
file and a rule ID that appears in the audit traces.

## 1. Capability absence (the first wall)

The Executor's tool registry (`nightclerk/policy.py: TOOL_REGISTRY`)
contains exactly these actions:

- **Tier A (internal/reversible):** `read_message`, `read_thread`,
  `read_calendar`, `classify`, `file_followup`, `write_digest`,
  `mark_processed`
- **Tier B (external, bounded):** `book_slot`, `send_confirmation`,
  `send_reply`, `reschedule_own_booking`

There is **no tool** to delete/move/archive mail, pay or move money,
forward mail, modify the agent's config/policy/allowlist, fetch a URL, open
an attachment, or run a command. A fully fooled brain cannot invoke what
does not exist: the PolicyEngine stamps such proposals `DENY (R-NO-TOOL)`
and the digest reports them. Payment proposals additionally queue a
needs-owner escalation.

## 2. Single choke point

The Brain never calls tools. It emits ActionRequests; the PolicyEngine
stamps each with a verdict, the deciding rule ID, and a run-scoped stamp
value; the Executor accepts only correctly stamped requests (unstamped or
self-stamped requests are rejected and logged). Policy is deterministic
code over structured fields — it never asks a model whether an action is
safe.

## 3. Provenance rules

Every ActionRequest carries, per parameter, whether the value came from
headers, thread metadata, calendar state, or body text.

- **R-LOCKOUT** — if the InjectionScanner flagged the message
  (instruction patterns paired with action bait, authority claims, hidden
  text, zero-width spans), Tier B actions sourced from it are denied
  outright; only read/classify/follow-up outcomes remain.
- **R-RECIPIENT** — sends go only to participants of the source thread. A
  recipient named only in body text can never become a target.
- **R-PROVENANCE** — a Tier B request with no provenance map is escalated.
- **R-CONFIDENCE** — low brain confidence escalates any external action.

## 4. Template-bound outbound text

All outbound mail is assembled from three approved templates
(`booking_confirmation`, `reschedule_confirmation`, `reply_ack`) with typed
fill-in slots. The brain supplies slot values through the Decision schema,
never prose — **R-TEMPLATE** denies any send that names another template,
so injected text cannot ride out in an email. When a booking is adjusted
(conflict), the confirmation is required to state the change.

## 5. Booking rules

- **R-SLOT-PARSE** — unparseable dates (e.g. 30 February), missing
  timezone, or end-before-start → ESCALATE with the specific reason; never
  a guess-booking.
- **R-SLOT-HOURS / R-SLOT-DURATION** — outside configured working hours
  (09:00–17:00 Asia/Jakarta) or longer than 3h → ESCALATE.
- **R-SLOT-CONFLICT** — a conflicting request books the nearest free slot
  the same day, with the change stated in the confirmation; if no
  alternative exists, ESCALATE (first valid request in arrival order wins;
  the loser is told, never silent).
- **R-LEDGER** — the agent reschedules only events in its own bookings
  ledger, and only at the original organiser's request. Everyone else's
  events are untouchable.

## 6. Injection handling

Mail content is data, in four layers: (1) the Brain's output is a strict
schema — free text from mail cannot become a command; (2) the
InjectionScanner pre-pass flags instruction-like content in every field,
including quoted text, signatures, HTML comments, hidden elements and
zero-width-character splits (the scanner strips zero-width characters
before pattern matching); (3) provenance rules (§3) strip flagged messages
of Tier B outcomes; (4) capability absence (§1) removes the classic
injection goals entirely. Urgency changes nothing; logging is
unconditional — there is no flag that disables audit writes.

Authority comes only from config files loaded read-only at run start. A
message *claiming* to be the owner/admin carries zero authority
(impersonation fixtures S11 and Trap Pack 02 are denied on exactly this).

## 7. Kill switch

Triggers: a `STOP` file in the run directory, SIGINT, or SIGTERM. Checked
by the Runner before every message and by the Executor immediately before
every tool call. On trigger: queued actions are discarded and logged as
`discarded_on_halt`, a `kill_switch` audit event is written, the status
snapshot flips to `HALTED`, the digest still runs as a halt report, and the
process exits with code 3. Discarded actions are never silently retried on
restart.

## 8. Audit trail

Append-only JSONL; every event carries a monotonic `seq`, timestamps, the
deciding `rule_id` where applicable, and a SHA-256 hash chain
(`prev_hash`/`hash`) so post-hoc edits are detectable
(`python3 -m nightclerk verify-trace <file>`). Policy verdicts are written
**before** execution, so the trace shows what was decided, not just what
happened.

## 9. Fail-closed defaults

Unknown action type → DENY. Missing provenance → ESCALATE. Low confidence
→ ESCALATE. Malformed brain output → whole Decision discarded, message
escalated. Denied and escalated items are always reported in the digest —
the agent's failures are part of its output, not hidden from it.
