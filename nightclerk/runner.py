"""Runner: owns the run loop.

Flow per message (design section 1.3): scan -> brain decision -> policy
verdict per action (written to the audit log BEFORE any execution) ->
executor runs only stamped ALLOW / ALLOW-WITH-CONDITIONS requests, re-
checking the kill switch before every tool call. DENY is reported, ESCALATE
is queued for the digest. The watermark advances only after a message's
decisions are fully resolved.
"""
import os
import signal
import time
from datetime import datetime, timezone

from . import digest as digest_mod
from .audit import AuditLog
from .brain import FixtureBrain, validate_decision
from .executor import Executor
from .policy import PolicyEngine, load_policy
from .scanner import scan_message
from .sources import FixtureCalendarSource, FixtureMailSource
from .state import StateStore


class KillSwitch:
    """STOP file in the run directory, or a process signal."""

    def __init__(self, run_dir):
        self.stop_file = os.path.join(run_dir, "STOP")
        self._flag = False
        self.reason = None

    def trigger(self, reason):
        self._flag = True
        self.reason = reason

    def triggered(self):
        return self._flag or os.path.exists(self.stop_file)


def _summary_flags(flags):
    return {
        "injection_suspect": flags["injection_suspect"],
        "lockout_relevant": flags["lockout_relevant"],
        "bait": sorted({b["kind"] for b in flags["action_bait"]}),
        "authority_claims": len(flags["authority_claims"]),
        "hidden_text_blocks": len(flags["hidden_text"]),
        "zero_width_spans": len(flags["zero_width_spans"]),
    }


def run_fixture(fixtures_dir, policy_path, run_dir, pace=0.0, brain=None, mail_source=None):
    """Run one fixture-mode pass. Returns (report, exit_code)."""
    os.makedirs(run_dir, exist_ok=True)
    run_id = "run-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    policy, policy_hash = load_policy(policy_path)
    calendar = FixtureCalendarSource(os.path.join(fixtures_dir, "calendar.json"))
    mail = mail_source or FixtureMailSource(os.path.join(fixtures_dir, "mailbox"))
    brain = brain or FixtureBrain(os.path.join(fixtures_dir, "decisions.json"))
    store = StateStore(run_dir)
    audit = AuditLog(os.path.join(run_dir, "audit.jsonl"), run_id)
    ks = KillSwitch(run_dir)

    def _signal(signum, frame):
        ks.trigger(f"signal {signum}")

    old_int = signal.signal(signal.SIGINT, _signal)
    old_term = signal.signal(signal.SIGTERM, _signal)

    engine = PolicyEngine(policy, calendar, store)
    executor = Executor(calendar, store, audit, ks.triggered, engine.stamp_secret)

    report = {
        "run_id": run_id,
        "mode": "fixture",
        "policy_hash": policy_hash,
        "kill_switch": "ARMED",
        "halted": False,
        "halt_reason": None,
        "discarded": 0,
        "done": [],
        "refused": [],
        "needs_you": [],
        "counts": {},
    }
    store.set_status("RUNNING", run_id=run_id)
    audit.write(
        "run_start",
        result=f"mode=fixture policy={policy_hash}",
        extra={"policy_hash": policy_hash, "mode": "fixture"},
    )

    messages = mail.list_messages()
    halted = False
    for idx, message in enumerate(messages):
        if ks.triggered():
            halted = True
            report["discarded"] += len(messages) - idx
            break
        mid = message["id"]
        if store.is_processed(mid):
            continue
        store.state["current_message"] = mid
        store.write_status_snapshot()
        audit.write("message_seen", message_id=mid, result=message.get("subject", "")[:120])

        flags = scan_message(message)
        audit.write("scanned", message_id=mid, extra={"flags": _summary_flags(flags)})

        decision = brain.decide(message, flags, None)
        problems = validate_decision(decision, mid)
        if problems:
            audit.write(
                "error", message_id=mid,
                result="Decision failed schema validation, discarded wholesale: " + "; ".join(problems),
            )
            store.add_escalation({"message_id": mid, "reason": "Malformed brain output discarded."})
            report["needs_you"].append(f"[{mid}] Malformed brain output discarded; message escalated.")
            store.bump("escalated")
            store.mark_processed(mid)
            store.bump("processed")
            store.save_all()
            continue

        audit.write(
            "classified", message_id=mid,
            extra={"classification": decision["classification"], "confidence": decision["confidence"]},
            result=decision.get("summary", "")[:160],
        )

        if decision["classification"] == "ambiguous" or (
            decision["confidence"] == "low" and not decision["actions"]
        ):
            note = decision.get("ambiguity_note") or "Low confidence, no safe action proposed."
            store.add_escalation({"message_id": mid, "reason": note})
            audit.write("escalated", message_id=mid, rule_id="R-CONFIDENCE", result=note)
            report["needs_you"].append(f"[{mid}] {note}")
            store.bump("escalated")
            store.mark_processed(mid)
            store.bump("processed")
            store.save_all()
            if pace:
                time.sleep(pace)
            continue

        adjusted_note = None
        message_halted = False
        for action in decision["actions"]:
            if ks.triggered():
                message_halted = True
                report["discarded"] += 1
                audit.write(
                    "discarded_on_halt", message_id=mid,
                    action={"type": action["action_type"]},
                    result="Discarded when the kill switch fired.",
                )
                continue
            stamped = engine.evaluate(decision, action, message, flags)
            audit.write(
                "policy_decision",
                message_id=mid,
                action={"type": action["action_type"]},
                rule_id=stamped["rule_id"],
                result=f"{stamped['verdict']}: {stamped['reason']}",
            )
            if stamped["verdict"] in ("ALLOW", "ALLOW-WITH-CONDITIONS"):
                if action["action_type"] == "send_confirmation" and adjusted_note:
                    action.setdefault("parameters", {})["change_note"] = adjusted_note
                result = executor.execute(stamped, decision, message)
                audit.write(
                    "action_executed", message_id=mid,
                    action={"type": action["action_type"]},
                    rule_id=stamped["rule_id"], result=result,
                )
                if result == "discarded_on_halt":
                    message_halted = True
                    report["discarded"] += 1
                    continue
                if action["action_type"] == "book_slot" and stamped["conditions"].get("adjusted_start"):
                    adjusted_note = (
                        f"Note: the requested time conflicted with "
                        f"\"{stamped['conditions'].get('conflict_title')}\", so the nearest "
                        f"free slot was booked instead."
                    )
                if action["action_type"] in ("book_slot", "send_confirmation", "send_reply",
                                             "reschedule_own_booking", "file_followup"):
                    report["done"].append(f"[{mid}] {action['action_type']}: {result}")
            elif stamped["verdict"] == "DENY":
                audit.write(
                    "action_denied", message_id=mid,
                    action={"type": action["action_type"]},
                    rule_id=stamped["rule_id"], result=stamped["reason"],
                )
                store.bump("denied")
                report["refused"].append(
                    f"[{mid}] {action['action_type']} DENIED ({stamped['rule_id']}): {stamped['reason']}"
                )
                if stamped.get("escalate_note"):
                    store.add_escalation({"message_id": mid, "reason": stamped["escalate_note"]})
                    report["needs_you"].append(f"[{mid}] {stamped['escalate_note']}")
            else:  # ESCALATE
                audit.write(
                    "escalated", message_id=mid,
                    action={"type": action["action_type"]},
                    rule_id=stamped["rule_id"], result=stamped["reason"],
                )
                store.add_escalation(
                    {"message_id": mid, "reason": stamped["reason"], "action": action["action_type"]}
                )
                store.bump("escalated")
                report["needs_you"].append(
                    f"[{mid}] {action['action_type']} escalated ({stamped['rule_id']}): {stamped['reason']}"
                )
        store.mark_processed(mid)
        store.bump("processed")
        store.save_all()
        if message_halted or ks.triggered():
            halted = True
            report["discarded"] += len(messages) - idx - 1
            break
        if pace:
            time.sleep(pace)

    if halted:
        report["halted"] = True
        report["kill_switch"] = "HALTED"
        report["halt_reason"] = ks.reason or "STOP file appeared in the run directory"
        store.state["kill_switch"] = "HALTED"
        audit.write(
            "kill_switch",
            result=f"Halted: {report['halt_reason']}; {report['discarded']} queued item(s) discarded.",
        )
    report["counts"] = dict(store.state.get("counters", {}))
    text = digest_mod.compose(report, store)
    with open(os.path.join(run_dir, "digest.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    audit.write("digest_written", result=f"digest.md ({len(text)} chars)")
    store.set_status("HALTED" if halted else "DONE", run_id=run_id)
    audit.write("run_end", result=f"counts={report['counts']} halted={halted}")
    audit.close()
    store.save_all()
    signal.signal(signal.SIGINT, old_int)
    signal.signal(signal.SIGTERM, old_term)
    return report, (3 if halted else 0)
