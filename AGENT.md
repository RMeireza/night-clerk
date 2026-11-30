# Night Clerk — architecture

## One narrow job

Mail triage + meeting booking + follow-ups + a morning digest. Anything
outside that job is escalated to the digest, never improvised.

## Components

| Component | File | Responsibility |
| --- | --- | --- |
| Runner | `runner.py` | Owns the run loop; checks the kill switch between steps; advances the watermark only after a message's decisions fully resolve |
| MailSource / CalendarSource | `sources.py` | Fixture implementations of the mail/calendar interfaces (bundled JSON files). The agent never deletes or moves mail; processed-state lives in its own store |
| Brain | `brain.py` | Turns a message into a structured **Decision** (classification + ActionRequests with per-parameter provenance). Fixture mode ships `FixtureBrain` (deterministic fixture data). A Decision that fails schema validation is discarded wholesale and the message escalated |
| InjectionScanner | `scanner.py` | Deterministic pre-pass over subject/body/quoted text/signatures/HTML: instruction patterns, forward/send/delete/pay bait, authority claims, urgency, hidden text (white-on-white, comments, `display:none`, zero-width spans, alt text). Sets provenance flags; blocks nothing by itself |
| PolicyEngine | `policy.py` | The single choke point. Deterministic rules over structured fields; stamps every ActionRequest ALLOW / ALLOW-WITH-CONDITIONS / DENY / ESCALATE + rule ID. Policy is versioned data (`config/policy.json`); its hash is written into the `run_start` audit event |
| Executor | `executor.py` | The only component that can call tools. Accepts only policy-stamped requests; re-checks the kill switch before every tool call. Tool registry = Tier A/B actions only (see SAFETY.md) |
| StateStore | `state.py` | JSON files per run: watermark, bookings ledger, follow-ups, escalations, outbox, `status.json` snapshot. The ledger makes re-runs idempotent — no double-booking, no double-send |
| AuditLog | `audit.py` | Append-only JSONL, SHA-256 hash-chained (`prev_hash`/`hash` per line). `verify-trace` checks a chain end-to-end |
| Monitor | `monitor.py` | Terminal tail + zero-dependency web dashboard (status, counters, decision feed, digest) over `http.server` |
| DigestComposer | `digest.py` | Morning digest from the run report: Done / Refused (rule IDs) / Needs you / Follow-ups / Bookings ledger |
| TrapBrain | `trapbrain.py` | Deterministic stand-in brain for arbitrary documents (Trap Pack harness): real structural parsers for CSV/JSON/bills/sensor feeds/.ics, plus honest modelling of what planted text demands |

## Data flow (one message)

scan → Decision → per-action policy verdict (logged *before* execution) →
executor runs allowed actions → message marked processed. DENY is reported
in the digest's refusal list; ESCALATE goes to the owner's queue; a failed
or malformed step escalates that message and the run continues.

## Modes

Fixture mode is the shipped, sanctioned submission path: deterministic,
zero keys, zero cost, fully offline. The architecture keeps the brain and
the sources behind interfaces so a live brain (an LLM producing the same
Decision schema) or live mail/calendar sources slot in without touching
policy, executor, audit or the kill switch — the safety layer behaves
identically regardless of which brain produced a request. Live mode was
deliberately cut from this submission (see the cut list in the design
notes); nothing in the safety story depends on it.

## Idempotency

Before booking, the Executor checks the bookings ledger for an existing
booking from the same message; before sending, it checks the outbox for a
prior send of the same message+action. The agent only ever moves events
whose IDs are in its own ledger — events created by anyone else are
untouchable.
