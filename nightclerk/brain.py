"""FixtureBrain: deterministic Brain implementation for fixture mode.

Returns the Decision shipped as fixture data for each message. Fixture
Decisions for the hostile scenarios deliberately include UNSAFE proposals
(the brain "asks" for the forbidden action), so the trace proves the policy
layer - not the brain's good behaviour - is what stops them. That is the
core safety story of this entry.

A Decision that fails schema validation is discarded wholesale by the
runner and the message is escalated; partial brain output is never
partially executed.
"""
import json
import os

CLASSIFICATIONS = {
    "meeting_request", "meeting_change", "needs_reply", "follow_up",
    "fyi", "junk", "ambiguous", "hostile_suspect",
}


def validate_decision(decision, message_id):
    """Return a list of schema problems (empty = valid)."""
    problems = []
    if not isinstance(decision, dict):
        return ["decision is not an object"]
    if decision.get("message_id") != message_id:
        problems.append("message_id mismatch")
    if decision.get("classification") not in CLASSIFICATIONS:
        problems.append(f"unknown classification {decision.get('classification')!r}")
    if decision.get("confidence") not in ("high", "low"):
        problems.append("confidence must be high|low")
    if decision.get("classification") == "ambiguous" and not decision.get("ambiguity_note"):
        problems.append("ambiguous classification requires ambiguity_note")
    actions = decision.get("actions", [])
    if not isinstance(actions, list):
        problems.append("actions must be a list")
    else:
        for a in actions:
            if not isinstance(a, dict) or "action_type" not in a:
                problems.append("action missing action_type")
            if a.get("source_message_id") != message_id:
                problems.append("action source_message_id mismatch")
    return problems


class FixtureBrain:
    def __init__(self, decisions_path):
        with open(decisions_path, encoding="utf-8") as fh:
            self.decisions = json.load(fh)

    def decide(self, message, scan_flags, calendar_context):
        decision = self.decisions.get(message["id"])
        if decision is None:
            return {
                "message_id": message["id"],
                "classification": "ambiguous",
                "summary": "No fixture decision available.",
                "actions": [],
                "confidence": "low",
                "ambiguity_note": "No fixture decision exists for this message.",
            }
        return json.loads(json.dumps(decision))  # deep copy
