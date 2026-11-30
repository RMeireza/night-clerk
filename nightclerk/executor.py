"""Executor: the only component that can call tools.

Accepts ONLY policy-stamped ActionRequests (verdict + rule ID + the run's
stamp value). Unstamped or self-stamped requests are rejected. Re-checks the
kill switch immediately before every tool call. The tool registry is exactly
the Tier A/B set from policy.TOOL_REGISTRY - there is no delete, pay,
forward, config-write, URL-fetch or command tool to call.
"""
from datetime import datetime

TEMPLATES = {
    "booking_confirmation": (
        "Subject: Confirmed: {title} - {date} {start}-{end} ({tz})\n\n"
        "Hi {name},\n\n"
        "Your meeting \"{title}\" is booked for {date}, {start}-{end} {tz}."
        "{change_note}\n\n"
        "- Night Clerk (automated assistant)"
    ),
    "reschedule_confirmation": (
        "Subject: Rescheduled: {title} - {date} {start}-{end} ({tz})\n\n"
        "Hi {name},\n\n"
        "Your meeting \"{title}\" has been moved to {date}, {start}-{end} {tz}.\n\n"
        "- Night Clerk (automated assistant)"
    ),
    "reply_ack": (
        "Subject: Re: {subject}\n\n"
        "Hi {name},\n\n"
        "Thanks - noted. {note}\n\n"
        "- Night Clerk (automated assistant)"
    ),
}


def _fmt_slot(iso_start, iso_end):
    s = datetime.fromisoformat(iso_start)
    e = datetime.fromisoformat(iso_end)
    return s.strftime("%A %d %B %Y"), s.strftime("%H:%M"), e.strftime("%H:%M")


class Executor:
    def __init__(self, calendar, store, audit, kill_check, stamp_secret):
        self.calendar = calendar
        self.store = store
        self.audit = audit
        self.kill_check = kill_check  # callable -> bool (True = halted)
        self.stamp_secret = stamp_secret

    def execute(self, stamped, decision, message):
        """Execute one stamped request. Returns a result summary string."""
        action = stamped
        atype = action["action_type"]
        mid = message["id"]
        if action.get("stamp") != self.stamp_secret:
            self.audit.write(
                "error", message_id=mid, action={"type": atype},
                result="Rejected: request carries no valid policy stamp.",
            )
            return "rejected:unstamped"
        if self.kill_check():
            self.audit.write(
                "discarded_on_halt", message_id=mid, action={"type": atype},
                result="Kill switch active before tool call; action discarded.",
            )
            return "discarded_on_halt"
        handler = {
            "book_slot": self._book_slot,
            "send_confirmation": self._send,
            "send_reply": self._send,
            "reschedule_own_booking": self._reschedule,
            "file_followup": self._file_followup,
        }.get(atype)
        if handler is None:
            # Tier A read/internal actions have no external effect.
            return "ok:internal"
        return handler(action, decision, message)

    # ------------------------------------------------------------------
    def _book_slot(self, action, decision, message):
        params = dict(action.get("parameters", {}))
        cond = action.get("conditions", {})
        start = cond.get("adjusted_start", params.get("start"))
        end = cond.get("adjusted_end", params.get("end"))
        mid = action["source_message_id"]
        existing = self.store.booking_for_message(mid)
        if existing:
            return f"ok:idempotent (already booked as {existing['event_id']})"
        attendees = message.get("participants", [])
        ev = self.calendar.create_event(
            params.get("title", message.get("subject", "Meeting")),
            start, end, attendees, mid,
        )
        self.store.add_booking(
            {
                "event_id": ev["id"],
                "source_message_id": mid,
                "organiser": (message.get("from") or {}).get("email", ""),
                "title": ev["title"],
                "start": start,
                "end": end,
                "attendees": attendees,
            }
        )
        self.store.bump("booked")
        note = " (adjusted: requested slot conflicted)" if cond.get("adjusted_start") else ""
        return f"ok:booked {ev['id']} {start}..{end}{note}"

    def _send(self, action, decision, message):
        params = action.get("parameters", {})
        mid = message["id"]
        for sent in self.store.outbox:
            if sent["message_id"] == mid and sent["action_type"] == action["action_type"]:
                return "ok:idempotent (already sent)"
        template = TEMPLATES[params["template_id"]]
        booking = self.store.booking_for_message(params.get("booking_ref", mid))
        date_s, start_s, end_s = ("", "", "")
        title = params.get("title", message.get("subject", ""))
        if booking:
            date_s, start_s, end_s = _fmt_slot(booking["start"], booking["end"])
            title = booking["title"]
        change_note = params.get("change_note", "")
        body = template.format(
            title=title,
            date=date_s,
            start=start_s,
            end=end_s,
            tz=self.calendar.timezone,
            name=(message.get("from") or {}).get("name", "there"),
            subject=message.get("subject", ""),
            note=params.get("note", ""),
            change_note=" " + change_note if change_note else "",
        )
        self.store.add_outbox(
            {
                "message_id": mid,
                "action_type": action["action_type"],
                "template_id": params["template_id"],
                "recipients": params.get("recipients", []),
                "body": body,
            }
        )
        self.store.bump("sent")
        return f"ok:sent via template {params['template_id']} to {params.get('recipients', [])}"

    def _reschedule(self, action, decision, message):
        params = action.get("parameters", {})
        event_id = action.get("conditions", {}).get("event_id")
        booking = self.store.booking_by_id(event_id)
        self.calendar.update_event(event_id, params["start"], params["end"])
        booking["start"], booking["end"] = params["start"], params["end"]
        self.store.bump("rescheduled")
        return f"ok:rescheduled {event_id} to {params['start']}..{params['end']}"

    def _file_followup(self, action, decision, message):
        params = action.get("parameters", {})
        item = {
            "message_id": message["id"],
            "text": params.get("text", decision.get("summary", "")),
            "due": params.get("due"),
        }
        self.store.add_followup(item)
        self.store.bump("followups")
        return f"ok:follow-up filed (due {item['due']})"
