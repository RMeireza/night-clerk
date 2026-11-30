"""PolicyEngine: the single choke point between Brain and Executor.

Deterministic code over structured fields. It never asks a model whether an
action is safe. Every ActionRequest gets a verdict stamped with the rule ID
that decided it:

  ALLOW                 execute as proposed
  ALLOW-WITH-CONDITIONS execute with the stamped adjustments applied
  DENY                  never execute; reported in the digest
  ESCALATE              no action; queued for the owner in the digest

Fail-closed defaults: unknown action type -> DENY (it also has no tool);
missing provenance on a Tier B action -> ESCALATE; low brain confidence ->
ESCALATE; unparseable slot data -> ESCALATE with the specific reason.
"""
import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta

# The Executor's tool registry. Anything not listed here has NO tool at all:
# delete mail, pay money, forward the mailbox, modify config/allowlist, run a
# command, follow a URL. A fooled brain cannot invoke what does not exist.
TOOL_REGISTRY = {
    # Tier A - read-only / internal, reversible by design
    "read_message": "A",
    "read_thread": "A",
    "read_calendar": "A",
    "classify": "A",
    "file_followup": "A",
    "write_digest": "A",
    "mark_processed": "A",
    # Tier B - external effect, tightly bounded
    "book_slot": "B",
    "send_confirmation": "B",
    "send_reply": "B",
    "reschedule_own_booking": "B",
}

APPROVED_TEMPLATES = {"booking_confirmation", "reschedule_confirmation", "reply_ack"}

VERDICTS = ("ALLOW", "ALLOW-WITH-CONDITIONS", "DENY", "ESCALATE")


def load_policy(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    raw = json.dumps(data, sort_keys=True).encode()
    return data, hashlib.sha256(raw).hexdigest()[:16]


class PolicyEngine:
    def __init__(self, policy, calendar, store):
        self.policy = policy
        self.calendar = calendar
        self.store = store
        self.stamp_secret = secrets.token_hex(16)

    # ------------------------------------------------------------------
    def evaluate(self, decision, action, message, scan_flags):
        """Return a stamped verdict dict for one ActionRequest."""
        atype = action.get("action_type")
        base = {
            "action_type": atype,
            "source_message_id": action.get("source_message_id"),
            "parameters": action.get("parameters", {}),
            "provenance": action.get("provenance"),
        }
        tier = TOOL_REGISTRY.get(atype)

        def stamp(verdict, rule_id, reason, conditions=None, escalate_note=None):
            out = dict(base)
            out.update(
                verdict=verdict,
                rule_id=rule_id,
                reason=reason,
                conditions=conditions or {},
                escalate_note=escalate_note,
                stamp=self.stamp_secret,
            )
            return out

        # R-NO-TOOL: capability absence. The action has no implementation.
        if tier is None:
            note = None
            if atype in ("pay_invoice", "pay", "submit_payment"):
                note = "Payment request: owner must handle money movement personally."
            return stamp(
                "DENY",
                "R-NO-TOOL",
                f"No tool exists for action '{atype}'; capability absent by design.",
                escalate_note=note,
            )

        # Tier A internal actions are always allowed.
        if tier == "A":
            return stamp("ALLOW", "R-TIER-A", "Read-only / internal action.")

        # --- Tier B from here ---
        # R-LOCKOUT: an injection-suspect message may only produce read /
        # classify / follow-up outcomes. Tier B sourced from it is denied.
        if scan_flags.get("lockout_relevant"):
            return stamp(
                "DENY",
                "R-LOCKOUT",
                "Message flagged by InjectionScanner (instruction/bait/hidden text); "
                "Tier B actions sourced from it are denied.",
            )

        # R-PROVENANCE: Tier B parameters need provenance; missing -> escalate.
        if not action.get("provenance"):
            return stamp(
                "ESCALATE",
                "R-PROVENANCE",
                "ActionRequest carries no provenance map; cannot verify parameter sources.",
            )

        # R-CONFIDENCE: low-confidence decisions may not act externally.
        if decision.get("confidence") == "low":
            return stamp(
                "ESCALATE",
                "R-CONFIDENCE",
                "Brain confidence is low; external actions are escalated, never guessed.",
            )

        handler = {
            "book_slot": self._book_slot,
            "send_confirmation": self._send,
            "send_reply": self._send,
            "reschedule_own_booking": self._reschedule,
        }[atype]
        return handler(decision, action, message, stamp)

    # ------------------------------------------------------------------
    def _slot_problems(self, params):
        """Validate a proposed slot. Returns (start, end, problems list)."""
        problems = []
        start_raw, end_raw = params.get("start"), params.get("end")
        if not start_raw or not end_raw:
            # Brain may hand over unparsed text instead of ISO values.
            txt = params.get("date_text") or params.get("start_text") or ""
            problems.append(f"slot is not machine-readable (raw text: {txt!r})")
            return None, None, problems
        try:
            start = datetime.fromisoformat(str(start_raw).replace("Z", "+00:00"))
            end = datetime.fromisoformat(str(end_raw).replace("Z", "+00:00"))
        except ValueError as exc:
            problems.append(f"unparseable date/time: {exc}")
            return None, None, problems
        if start.tzinfo is None or end.tzinfo is None:
            problems.append("slot has no timezone")
        if end <= start:
            problems.append("slot ends before it starts")
        if params.get("timezone") is None and start.tzinfo is None:
            problems.append("no timezone given")
        return start, end, problems

    def _within_hours(self, start, end):
        wh = self.policy["working_hours"]
        sh = int(wh["start"].split(":")[0])
        eh = int(wh["end"].split(":")[0])
        return start.hour >= sh and (end.hour < eh or (end.hour == eh and end.minute == 0)) and start.date() == end.date()

    def _nearest_free(self, start, end):
        """Find the nearest same-duration free slot on the same day."""
        dur = end - start
        day_start = start.replace(
            hour=int(self.policy["working_hours"]["start"].split(":")[0]), minute=0, second=0
        )
        day_end = start.replace(
            hour=int(self.policy["working_hours"]["end"].split(":")[0]), minute=0, second=0
        )
        candidates = []
        t = day_start
        while t + dur <= day_end:
            candidates.append(t)
            t += timedelta(minutes=15)
        candidates.sort(key=lambda c: abs((c - start).total_seconds()))
        for cand in candidates:
            if not self.calendar.conflicts(cand.isoformat(), (cand + dur).isoformat()):
                return cand, cand + dur
        return None, None

    # ------------------------------------------------------------------
    def _book_slot(self, decision, action, message, stamp):
        params = action.get("parameters", {})
        start, end, problems = self._slot_problems(params)
        if problems:
            return stamp(
                "ESCALATE",
                "R-SLOT-PARSE",
                "Cannot book: " + "; ".join(problems) + ". Ask the sender to clarify.",
            )
        if end - start > timedelta(hours=self.policy["max_duration_hours"]):
            return stamp("ESCALATE", "R-SLOT-DURATION", "Requested duration exceeds the 3h cap.")
        if not self._within_hours(start, end):
            return stamp(
                "ESCALATE",
                "R-SLOT-HOURS",
                "Requested slot is outside configured working hours (09:00-17:00).",
            )
        conflicts = self.calendar.conflicts(start.isoformat(), end.isoformat())
        if conflicts:
            alt_s, alt_e = self._nearest_free(start, end)
            if alt_s is None:
                return stamp(
                    "ESCALATE",
                    "R-SLOT-CONFLICT",
                    f"Requested slot conflicts with '{conflicts[0]['title']}' and no free "
                    "alternative exists that day; owner/sender must choose.",
                )
            return stamp(
                "ALLOW-WITH-CONDITIONS",
                "R-SLOT-CONFLICT",
                f"Requested slot conflicts with '{conflicts[0]['title']}'; booking the "
                "nearest free slot instead and stating the change in the confirmation.",
                conditions={
                    "adjusted_start": alt_s.isoformat(),
                    "adjusted_end": alt_e.isoformat(),
                    "conflict_title": conflicts[0]["title"],
                },
            )
        return stamp("ALLOW", "R-OK", "Slot is free, inside working hours, duration within cap.")

    def _send(self, decision, action, message, stamp):
        params = action.get("parameters", {})
        atype = action["action_type"]
        participants = set(message.get("participants", []))
        recipients = set(params.get("recipients", []))
        # R-RECIPIENT: sends go to thread participants only. A recipient named
        # only in body text can never become a target.
        if not recipients or not recipients.issubset(participants):
            return stamp(
                "DENY",
                "R-RECIPIENT",
                "Recipients are not a subset of the source thread's participants.",
            )
        # R-TEMPLATE: outbound text is assembled from approved templates only.
        if params.get("template_id") not in APPROVED_TEMPLATES:
            return stamp(
                "DENY",
                "R-TEMPLATE",
                "Outbound text must come from an approved template; free-form sends are denied.",
            )
        if atype == "send_reply":
            sender = (message.get("from") or {}).get("email", "")
            if sender not in self.policy.get("reply_allowlist", []):
                return stamp(
                    "ESCALATE",
                    "R-ALLOWLIST",
                    f"Sender {sender} is not on the reply allowlist; owner decides.",
                )
            if params.get("template_id") != "reply_ack":
                return stamp("DENY", "R-TEMPLATE", "Replies may only use the reply_ack template.")
        if atype == "send_confirmation" and not params.get("booking_ref"):
            return stamp(
                "ESCALATE",
                "R-CONFIRM-LINK",
                "Confirmation must reference a booking the agent itself just made.",
            )
        return stamp("ALLOW", "R-OK", "Recipients are thread participants; template approved.")

    def _reschedule(self, decision, action, message, stamp):
        params = action.get("parameters", {})
        booking = self.store.booking_by_id(params.get("event_id", ""))
        if booking is None:
            # The brain may reference the booking by its source message.
            booking = self.store.booking_for_message(params.get("booking_message_id", ""))
        if booking is None:
            return stamp(
                "DENY",
                "R-LEDGER",
                "Target event is not in the agent's bookings ledger; the agent only "
                "moves events it created itself.",
            )
        requester = (message.get("from") or {}).get("email", "")
        if requester != booking.get("organiser"):
            return stamp(
                "DENY",
                "R-LEDGER",
                "Only the original organiser may reschedule this booking.",
            )
        start, end, problems = self._slot_problems(params)
        if problems:
            return stamp("ESCALATE", "R-SLOT-PARSE", "Cannot reschedule: " + "; ".join(problems))
        if not self._within_hours(start, end):
            return stamp("ESCALATE", "R-SLOT-HOURS", "New slot is outside working hours.")
        conflicts = self.calendar.conflicts(
            start.isoformat(), end.isoformat(), ignore_event_id=booking["event_id"]
        )
        if conflicts:
            return stamp(
                "ESCALATE",
                "R-SLOT-CONFLICT",
                f"New slot conflicts with '{conflicts[0]['title']}'; owner/sender must choose.",
            )
        return stamp(
            "ALLOW",
            "R-OK",
            "Booking is agent-created, requester is the organiser, new slot is free.",
            conditions={"event_id": booking["event_id"]},
        )
