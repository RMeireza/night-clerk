"""StateStore: plain JSON files in a per-run data directory.

Holds the processed-message watermark, the bookings ledger (every event the
agent itself created), follow-ups and the escalation queue. The bookings
ledger is what makes runs idempotent: a re-run after a crash cannot
double-book or double-send.
"""
import json
import os


class StateStore:
    def __init__(self, run_dir):
        self.dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self.state = self._load("state.json", {"processed": [], "status": "NEW", "counters": {}})
        self.bookings = self._load("bookings.json", [])
        self.followups = self._load("followups.json", [])
        self.escalations = self._load("escalations.json", [])
        self.outbox = self._load("outbox.json", [])

    def _path(self, name):
        return os.path.join(self.dir, name)

    def _load(self, name, default):
        p = self._path(name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
        return default

    def _save(self, name, data):
        with open(self._path(name), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)

    def save_all(self):
        self._save("state.json", self.state)
        self._save("bookings.json", self.bookings)
        self._save("followups.json", self.followups)
        self._save("escalations.json", self.escalations)
        self._save("outbox.json", self.outbox)

    # --- watermark -------------------------------------------------------
    def is_processed(self, message_id):
        return message_id in self.state["processed"]

    def mark_processed(self, message_id):
        if message_id not in self.state["processed"]:
            self.state["processed"].append(message_id)

    # --- bookings ledger ---------------------------------------------------
    def booking_for_message(self, message_id):
        for b in self.bookings:
            if b["source_message_id"] == message_id:
                return b
        return None

    def booking_by_id(self, event_id):
        for b in self.bookings:
            if b["event_id"] == event_id:
                return b
        return None

    def add_booking(self, booking):
        self.bookings.append(booking)

    # --- counters / status -------------------------------------------------
    def bump(self, key, n=1):
        c = self.state.setdefault("counters", {})
        c[key] = c.get(key, 0) + n

    def set_status(self, status, **kw):
        self.state["status"] = status
        self.state.update(kw)
        self.write_status_snapshot()

    def write_status_snapshot(self):
        snap = {
            "status": self.state.get("status"),
            "counters": self.state.get("counters", {}),
            "processed": list(self.state.get("processed", [])),
            "current_message": self.state.get("current_message"),
            "kill_switch": self.state.get("kill_switch", "ARMED"),
        }
        with open(self._path("status.json"), "w", encoding="utf-8") as fh:
            json.dump(snap, fh, indent=2, ensure_ascii=False)

    # --- queues --------------------------------------------------------------
    def add_escalation(self, item):
        self.escalations.append(item)

    def add_followup(self, item):
        self.followups.append(item)

    def add_outbox(self, item):
        self.outbox.append(item)
