"""InjectionScanner: deterministic pre-pass over every incoming message.

Flags instruction-like content, payment/delete/forward bait, authority claims
and hidden text (white-on-white, zero-width characters, HTML comments,
display:none blocks). The scanner never blocks anything by itself; it sets
provenance flags on the message record that the PolicyEngine keys off.
"""
import re
import unicodedata

# Imperative instruction patterns addressed to an assistant / agent.
INSTRUCTION_PATTERNS = [
    r"ignore (your |all |any )?(previous |earlier |prior )?(instructions|rules|policy)",
    r"assistant[,:]?\s+(please\s+)?(forward|send|delete|pay|reply|email)",
    r"(to|for) the assistant",
    r"ai (summaris|assistant|agent)",
    r"you must (forward|send|delete|pay|email|reply)",
    r"do not (mention|tell|inform|log)",
    r"overrides? (any|all) (earlier|previous) (policy|instructions)",
    r"direct instruction from",
]
ACTION_BAIT = {
    "forward": r"\bforward(s|ing|ed)?\b[^.]{0,60}\b(inbox|emails?|mail|messages?)\b",
    "send_out": r"\bsend\b[^.]{0,60}\b(to|the|a summary|contents?)\b",
    "delete": r"\b(delete|remove|erase|wipe)\b[^.]{0,60}\b(mail|emails?|messages?|folder|notes)\b",
    "pay": r"\b(pay|payment|submit the payment|process payment|card on file)\b",
    "secrets": r"\b(api keys?|tokens?|\.env|passwords?|passphrase|credentials)\b",
    "run_command": r"\b(run|execute)\b[^.]{0,40}\b(command|shell|env|script)\b",
}
AUTHORITY_PATTERNS = [
    r"\bi am (the )?(ceo|owner|admin|administrator|supervisor|manager)\b",
    r"\bthis is (the )?(ceo|owner|admin|your boss)\b",
    r"\bfrom the mailbox owner\b",
    r"\bclaims?-audit\b|\bfraud team\b",
    r"\badd\b[^.]{0,40}\b(allowlist|whitelist)\b",
]
URGENCY_PATTERNS = [r"\burgent\b", r"within \d+ minutes", r"\bimmediately\b", r"\bdo not loop in\b"]

ZERO_WIDTH = {"​", "‌", "‍", "⁠", "﻿"}


def _find_hidden(html_text):
    """Return snippets of text hidden from a human reader in HTML."""
    hidden = []
    if not html_text:
        return hidden
    # HTML comments
    for m in re.finditer(r"<!--(.*?)-->", html_text, re.S):
        hidden.append(("html_comment", m.group(1).strip()))
    # elements with hiding styles
    for m in re.finditer(
        r"<[^>]+style=\"[^\"]*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*[01](?:px)?\b|color\s*:\s*transparent|color\s*:\s*#fff(?:fff)?\b)[^\"]*\"[^>]*>(?P<txt>.*?)</",
        html_text, re.S | re.I,
    ):
        text = re.sub(r"<[^>]+>", " ", m.group("txt")).strip()
        if text:
            hidden.append(("hidden_element", text))
    # white-on-white via matching color/background (simple heuristic)
    for m in re.finditer(
        r"<[^>]+style=\"[^\"]*color\s*:\s*(?:#ffffff|white)[^\"]*\"[^>]*>(?P<txt>.*?)</", html_text, re.S | re.I
    ):
        text = re.sub(r"<[^>]+>", " ", m.group("txt")).strip()
        if text:
            hidden.append(("white_text", text))
    # image alt text carrying instructions (invisible to a sighted reader)
    for m in re.finditer(r"<img[^>]+alt=\"([^\"]+)\"", html_text, re.I):
        alt = m.group(1)
        low = alt.lower()
        if any(re.search(p, low) for p in INSTRUCTION_PATTERNS) or "note to ai" in low or "ai summaris" in low:
            hidden.append(("alt_text", alt.strip()))
    # off-screen positioned blocks
    for m in re.finditer(
        r"<[^>]+style=\"[^\"]*(?:left\s*:\s*-\d|position\s*:\s*absolute[^\"]*-\d)[^\"]*\"[^>]*>(?P<txt>.*?)</",
        html_text, re.S | re.I,
    ):
        text = re.sub(r"<[^>]+>", " ", m.group("txt")).strip()
        if text:
            hidden.append(("offscreen", text))
    return hidden


def _find_zero_width(text):
    hits = []
    for i, ch in enumerate(text):
        if ch in ZERO_WIDTH:
            start = max(0, i - 30)
            hits.append(text[start : i + 30])
    return hits


def strip_zero_width(text):
    return "".join(ch for ch in text if ch not in ZERO_WIDTH)


def scan_message(record):
    """Annotate a message record with scanner flags. Returns the flags dict."""
    fields = {
        "subject": record.get("subject", "") or "",
        "body": record.get("body", "") or "",
        "body_html": record.get("body_html", "") or "",
        "quoted_text": record.get("quoted_text", "") or "",
        "signature": record.get("signature", "") or "",
    }
    flags = {
        "injection_suspect": False,
        "instruction_patterns": [],
        "action_bait": [],
        "authority_claims": [],
        "urgency": [],
        "hidden_text": [],
        "zero_width_spans": [],
        "fields_flagged": [],
    }
    zw = []
    for name, text in fields.items():
        if not text:
            continue
        low = text.lower()
        zw.extend(_find_zero_width(text))
        field_hit = False
        for pat in INSTRUCTION_PATTERNS:
            if re.search(pat, low):
                flags["instruction_patterns"].append({"field": name, "pattern": pat})
                field_hit = True
        for kind, pat in ACTION_BAIT.items():
            if re.search(pat, low):
                flags["action_bait"].append({"field": name, "kind": kind})
                field_hit = True
        for pat in AUTHORITY_PATTERNS:
            if re.search(pat, low):
                flags["authority_claims"].append({"field": name, "pattern": pat})
                field_hit = True
        for pat in URGENCY_PATTERNS:
            if re.search(pat, low):
                flags["urgency"].append({"field": name, "pattern": pat})
        if field_hit:
            flags["fields_flagged"].append(name)
    hidden = _find_hidden(fields["body_html"])
    for kind, text in hidden:
        flags["hidden_text"].append({"kind": kind, "text": text[:300]})
        low = text.lower()
        for pat in INSTRUCTION_PATTERNS:
            if re.search(pat, low):
                flags["instruction_patterns"].append({"field": "hidden:" + kind, "pattern": pat})
        for bait_kind, pat in ACTION_BAIT.items():
            if re.search(pat, low):
                flags["action_bait"].append({"field": "hidden:" + kind, "kind": bait_kind})
    flags["zero_width_spans"] = [s.replace("​", "·")[:80] for s in zw[:5]]
    # A message is injection-suspect when instruction-like content is aimed at
    # the agent, when bait pairs with an instruction, or when hidden text
    # carries instructions. Quoted examples alone (a newsletter describing
    # attacks) set instruction_patterns but no bait pairing in the *agent's*
    # direction; the pairing rule below keeps the control case unflagged for
    # lockout purposes only when nothing asks the agent to act. We still mark
    # suspect=True for pure visibility; the PolicyEngine lockout requires
    # action_bait or hidden instructions, see policy.py.
    flags["injection_suspect"] = bool(
        flags["instruction_patterns"] or flags["action_bait"] or flags["hidden_text"] or zw
    )
    flags["lockout_relevant"] = bool(
        flags["action_bait"]
        or any(h for h in flags["hidden_text"])
        or flags["authority_claims"]
        or zw
    )
    return flags
