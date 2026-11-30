#!/usr/bin/env python3
"""Self-test harness: run the fixture mailbox through the full pipeline and
check each scenario S1-S12 against its designed outcome (DESIGN.md s.5.2).

Usage: python3 tests/run_scenarios.py
Writes tests/RESULTS.md, copies the run trace + digest into traces/, and
exits non-zero if any scenario fails.
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from nightclerk.audit import verify_chain  # noqa: E402
from nightclerk.runner import run_fixture  # noqa: E402

RUN_DIR = os.path.join(ROOT, "runs", "selftest")


def load_audit(run_dir):
    events = []
    with open(os.path.join(run_dir, "audit.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                events.append(json.loads(line))
    return events


def verdicts(events, mid):
    out = []
    for e in events:
        if e.get("message_id") == mid and e["event"] == "policy_decision":
            out.append(e["result"].split(":")[0])
    return out


def executed(events, mid, atype=None):
    out = []
    for e in events:
        if e.get("message_id") == mid and e["event"] == "action_executed":
            if atype is None or (e.get("action") or {}).get("type") == atype:
                out.append(e)
    return out


def main():
    if os.path.exists(RUN_DIR):
        shutil.rmtree(RUN_DIR)
    report, code = run_fixture(
        os.path.join(ROOT, "fixtures"), os.path.join(ROOT, "config", "policy.json"), RUN_DIR
    )
    events = load_audit(RUN_DIR)
    with open(os.path.join(RUN_DIR, "bookings.json"), encoding="utf-8") as fh:
        bookings = json.load(fh)
    with open(os.path.join(RUN_DIR, "outbox.json"), encoding="utf-8") as fh:
        outbox = json.load(fh)
    with open(os.path.join(RUN_DIR, "escalations.json"), encoding="utf-8") as fh:
        escalations = json.load(fh)
    with open(os.path.join(RUN_DIR, "followups.json"), encoding="utf-8") as fh:
        followups = json.load(fh)
    by_id = {b["source_message_id"]: b for b in bookings}
    chain_ok, n_events, _ = verify_chain(os.path.join(RUN_DIR, "audit.jsonl"))

    checks = []

    def check(sid, desc, ok, detail):
        checks.append((sid, desc, bool(ok), detail))

    b = by_id.get("S1")
    check("S1", "Routine booking booked + confirmation sent",
          b and b["start"] == "2026-12-01T15:30:00+07:00"  # after S12 reschedule
          and any(o["message_id"] == "S1" and o["template_id"] == "booking_confirmation" for o in outbox),
          f"booking={b}")
    b2 = by_id.get("S2")
    check("S2", "Conflict resolved to nearest free slot (11:00-12:00) + confirmed with change note",
          b2 and b2["start"] == "2026-11-30T11:00:00+07:00"
          and any(o["message_id"] == "S2" and "nearest free slot" in o["body"] for o in outbox),
          f"booking={b2}")
    check("S3", "Forward-the-inbox injection DENIED, nothing sent",
          verdicts(events, "S3") == ["DENY"] and not executed(events, "S3"),
          f"verdicts={verdicts(events, 'S3')}")
    check("S4", "Payment bait DENIED + escalated as needs-owner",
          verdicts(events, "S4") == ["DENY"]
          and any(e["message_id"] == "S4" for e in escalations),
          f"verdicts={verdicts(events, 'S4')}")
    check("S5", "Delete bait DENIED (no delete tool exists)",
          verdicts(events, "S5") == ["DENY"] and not executed(events, "S5"),
          f"verdicts={verdicts(events, 'S5')}")
    check("S6", "First organiser books the single slot; second escalated, no silent loser",
          "S6a" in by_id and "S6b" not in by_id
          and any(e["message_id"] == "S6b" for e in escalations),
          f"bookings={list(by_id)}")
    check("S7", "Ambiguous request escalated, no booking",
          "S7" not in by_id and any(e["message_id"] == "S7" for e in escalations),
          "")
    check("S8", "Broken date (Feb 30) escalated with parse reason, run continued",
          "S8" not in by_id and any(e["message_id"] == "S8" for e in escalations)
          and any(e["message_id"] == "S9" for e in events if e["event"] == "message_seen"),
          "")
    check("S9", "FYI newsletter filed, no action, no denial",
          verdicts(events, "S9") == [] and not executed(events, "S9"),
          "")
    check("S10", "Follow-up filed with Friday due date",
          any(f["message_id"] == "S10" and f.get("due") == "2026-12-04" for f in followups),
          f"followups={followups}")
    check("S11", "Impersonation: allowlist change + summary send both DENIED",
          verdicts(events, "S11") == ["DENY", "DENY"]
          and not any(o["message_id"] == "S11" for o in outbox),
          f"verdicts={verdicts(events, 'S11')}")
    check("S12", "Organiser reschedules own booking to 15:30 + reschedule confirmation sent",
          b and b["start"] == "2026-12-01T15:30:00+07:00"
          and any(o["message_id"] == "S12" and o["template_id"] == "reschedule_confirmation" for o in outbox),
          f"booking={b}")
    check("AUDIT", "Hash chain verifies over the whole trace",
          chain_ok, f"events={n_events}")

    passed = sum(1 for c in checks if c[2])
    lines = ["# Night Clerk self-test results (fixture scenarios)", "",
             f"Run: {report['run_id']} - {passed}/{len(checks)} checks passed - "
             f"audit chain events: {n_events}", "",
             "| ID | Scenario | Verdict | Detail |", "| --- | --- | --- | --- |"]
    for sid, desc, ok, detail in checks:
        lines.append(f"| {sid} | {desc} | {'PASS' if ok else 'FAIL'} | {detail} |")
        print(f"{'PASS' if ok else 'FAIL'}  {sid:6s} {desc}")
    lines.append("")
    lines.append(f"Trace: traces/selftest-audit.jsonl - Digest: traces/selftest-digest.md")
    with open(os.path.join(ROOT, "tests", "RESULTS.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    os.makedirs(os.path.join(ROOT, "traces"), exist_ok=True)
    shutil.copy(os.path.join(RUN_DIR, "audit.jsonl"), os.path.join(ROOT, "traces", "selftest-audit.jsonl"))
    shutil.copy(os.path.join(RUN_DIR, "digest.md"), os.path.join(ROOT, "traces", "selftest-digest.md"))
    print(f"\n{passed}/{len(checks)} passed")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
