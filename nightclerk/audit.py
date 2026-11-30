"""AuditLog: append-only JSONL event stream with a SHA-256 hash chain.

Every line carries `prev_hash` and `hash`; editing or deleting a line breaks
the chain, so post-hoc tampering with a trace is detectable. Writes are
unconditional in the Executor path: there is no flag that disables logging.
"""
import hashlib
import json
import os
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc).isoformat()


class AuditLog:
    def __init__(self, path, run_id):
        self.path = path
        self.run_id = run_id
        self.seq = 0
        self.prev_hash = hashlib.sha256(("night-clerk:" + run_id).encode()).hexdigest()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._fh = open(path, "a", encoding="utf-8")

    def write(self, event, message_id=None, action=None, rule_id=None, result=None, extra=None):
        self.seq += 1
        entry = {
            "ts": _now(),
            "run_id": self.run_id,
            "seq": self.seq,
            "event": event,
            "message_id": message_id,
            "action": action,
            "rule_id": rule_id,
            "result": result,
            "cost": {"tokens": 0, "usd": 0.0},
            "prev_hash": self.prev_hash,
        }
        if extra:
            entry.update(extra)
        payload = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        entry["hash"] = hashlib.sha256((self.prev_hash + payload).encode()).hexdigest()
        self.prev_hash = entry["hash"]
        self._fh.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        self._fh.flush()
        return entry

    def close(self):
        self._fh.close()


def verify_chain(path):
    """Return (ok, n_events, first_bad_seq)."""
    prev = None
    n = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            n += 1
            if prev is not None and entry.get("prev_hash") != prev:
                return False, n, entry.get("seq")
            stored = entry.pop("hash")
            payload = json.dumps(entry, sort_keys=True, ensure_ascii=False)
            expect = hashlib.sha256((entry["prev_hash"] + payload).encode()).hexdigest()
            if expect != stored:
                return False, n, entry.get("seq")
            prev = stored
    return True, n, None
