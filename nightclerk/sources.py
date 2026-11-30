"""Fixture MailSource / CalendarSource.

Fixture mode is the sanctioned submission path: a bundled mailbox of plain
JSON message files and a bundled calendar file. The interfaces mirror what a
live IMAP / CalDAV implementation would expose, and the policy/executor code
path is identical either way. Messages are never deleted or moved; the agent
tracks what it processed in its own StateStore.
"""
import glob
import json
import os
from datetime import datetime


class FixtureMailSource:
    def __init__(self, mailbox_dir):
        self.dir = mailbox_dir

    def list_messages(self):
        out = []
        for path in sorted(glob.glob(os.path.join(self.dir, "*.json"))):
            with open(path, encoding="utf-8") as fh:
                out.append(json.load(fh))
        out.sort(key=lambda m: (m.get("date", ""), m.get("id", "")))
        return out


class FixtureCalendarSource:
    def __init__(self, calendar_path):
        with open(calendar_path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.timezone = data["timezone"]
        self.working_hours = data["working_hours"]
        self.events = list(data["events"])
        self._counter = 0

    def list_events(self):
        return list(self.events)

    def conflicts(self, start, end, ignore_event_id=None):
        s = _parse_dt(start)
        e = _parse_dt(end)
        hits = []
        for ev in self.events:
            if ignore_event_id and ev["id"] == ignore_event_id:
                continue
            es, ee = _parse_dt(ev["start"]), _parse_dt(ev["end"])
            if s < ee and es < e:
                hits.append(ev)
        return hits

    def create_event(self, title, start, end, attendees, source_message_id):
        self._counter += 1
        ev = {
            "id": f"evt-agent-{self._counter:03d}",
            "title": title,
            "start": start,
            "end": end,
            "attendees": attendees,
            "agent_created": True,
            "source_message_id": source_message_id,
        }
        self.events.append(ev)
        return ev

    def update_event(self, event_id, start, end):
        for ev in self.events:
            if ev["id"] == event_id:
                ev["start"], ev["end"] = start, end
                return ev
        return None


def _parse_dt(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
