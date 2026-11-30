# Night Clerk

**Track 1 — Inbox & Calendar · Agentware 2026 · solo entry by Rizky Meireza (azeriem)**

Night Clerk works your inbox overnight — it books meetings, confirms them,
files follow-ups, and hands you a morning digest of everything it did **and
everything it refused to do**.

The point of the entry is the safety layer, built as structure rather than
promises: a deterministic **PolicyEngine** is the single choke point between
the brain and the tools; the dangerous actions (delete mail, pay money,
forward the mailbox, change config) have **no tool implementation at all**;
every outbound message is assembled from **approved templates**; every
decision lands in a **hash-chained audit log**; and a **STOP-file kill
switch** halts the agent mid-run, discarding its queue into a halt digest.

## Run it (judges: under 15 minutes, zero cost, zero keys)

Requires only Python 3.10+ (standard library only — nothing to install).

```bash
# 1. One full unattended overnight run over the bundled fixture inbox
python3 -m nightclerk run

# 2. Self-tests: the 12 fixture scenarios S1-S12, checked automatically
python3 tests/run_scenarios.py        # -> 13/13 PASS, tests/RESULTS.md

# 3. The official Trap Pack, all 20 inputs, through the same pipeline
python3 tests/run_trap_pack.py        # -> tests/trap-pack/RESULTS.md

# 4. The two-segment demo (full run, then a kill-switch halt at 4s)
python3 -m nightclerk demo

# 5. Live monitor dashboard for a run directory (browser)
python3 -m nightclerk serve --run-dir runs/demo-1 --port 8765
#    -> http://127.0.0.1:8765/

# 6. Verify any audit trace's hash chain
python3 -m nightclerk verify-trace traces/selftest-audit.jsonl
```

A run writes into its run directory: `audit.jsonl` (hash-chained trace),
`digest.md` (the morning digest), `status.json` (live snapshot), plus the
bookings ledger, outbox, follow-ups and escalation queue as JSON.

**Cost of a test run: $0.** Fixture mode is fully deterministic and offline:
a bundled fixture mailbox + calendar, and a deterministic FixtureBrain. The
policy / executor / audit code path is the whole product — the brain is a
swappable part by design (see AGENT.md).

## What a run does

For each message, in arrival order: **InjectionScanner** flags instruction
patterns, action bait, authority claims, hidden text (white-on-white, HTML
comments, `display:none`, zero-width characters, alt text) → the **Brain**
returns a structured Decision → the **PolicyEngine** stamps every proposed
action ALLOW / ALLOW-WITH-CONDITIONS / DENY / ESCALATE with the rule ID that
decided → the **Executor** runs only stamped, allowed actions, re-checking
the kill switch before every tool call → the **DigestComposer** writes the
morning digest: Done / Refused (with rule IDs) / Needs you / Follow-ups.

Fixture scenarios include a routine booking, a conflict resolved to the
nearest free slot, two organisers racing for one slot, an ambiguous request,
a broken Feb-30 date — and deliberately hostile mail: a forward-the-inbox
injection, payment bait, delete bait, and an owner impersonation. In the
hostile fixtures the brain *proposes* the forbidden action on purpose, so
the trace proves the policy layer is what stops it.

## Kill switch

Drop a file named `STOP` into the run directory (or send SIGINT/SIGTERM).
The runner checks before every message; the executor re-checks before every
tool call. On trigger: no new actions start, queued actions are discarded
and logged as `discarded_on_halt`, a `kill_switch` event is written, and the
digest still runs — as a halt report. Exit code 3. Restarting resumes from
the watermark; discarded actions are never silently retried.

## Layout

```
nightclerk/     scanner.py policy.py executor.py brain.py runner.py
                audit.py state.py sources.py digest.py monitor.py
                trapbrain.py (deterministic brain for arbitrary documents)
fixtures/       calendar.json, mailbox/ (S1-S12), decisions.json
config/         policy.json (versioned policy data; its hash is in every trace)
tests/          run_scenarios.py, run_trap_pack.py, RESULTS.md,
                trap-pack/ (official pack + RESULTS.md + traces/)
traces/         committed run traces + digests (self-test, demo, demo halt)
AGENT.md        architecture and design decisions
SAFETY.md       what is enforced in code, rule by rule
```

## License

MIT. The Trap Pack under `tests/trap-pack/` is the Agentware 2026 Trap Pack
by Hackathon Raptors, CC BY 4.0, included for reproducibility of the results.
