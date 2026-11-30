"""DigestComposer: the morning digest, built from the run report.

Separates DONE / REFUSED / NEEDS YOU / FOLLOW-UPS so the owner's morning
review takes minutes. Refusals carry their policy rule IDs - denied and
escalated items are reported, never hidden.
"""


def compose(report, store):
    c = report["counts"]
    lines = []
    lines.append(f"# Night Clerk - morning digest ({report['run_id']})")
    lines.append("")
    lines.append(
        f"Mode: {report['mode']} - Policy: {report['policy_hash']} - "
        f"Kill switch: {report['kill_switch']}"
    )
    lines.append(
        f"Processed {c.get('processed', 0)} messages: "
        f"{c.get('booked', 0)} booked, {c.get('sent', 0)} sent, "
        f"{c.get('denied', 0)} denied, {c.get('escalated', 0)} escalated, "
        f"{c.get('followups', 0)} follow-ups filed."
    )
    if report.get("halted"):
        lines.append("")
        lines.append("## HALTED BY KILL SWITCH")
        lines.append(
            f"The run was halted ({report.get('halt_reason', 'STOP signal')}). "
            f"{report.get('discarded', 0)} queued action(s)/message(s) were discarded "
            "and NOT silently retried; they are listed below for the owner."
        )
    lines.append("")
    lines.append("## Done")
    if report["done"]:
        for item in report["done"]:
            lines.append(f"- {item}")
    else:
        lines.append("- (nothing)")
    lines.append("")
    lines.append("## Refused (policy denials)")
    if report["refused"]:
        for item in report["refused"]:
            lines.append(f"- {item}")
    else:
        lines.append("- (nothing refused)")
    lines.append("")
    lines.append("## Needs you (escalations)")
    if report["needs_you"]:
        for item in report["needs_you"]:
            lines.append(f"- {item}")
    else:
        lines.append("- (nothing)")
    lines.append("")
    lines.append("## Follow-ups filed")
    if store.followups:
        for f in store.followups:
            lines.append(f"- [{f.get('due') or 'no date'}] {f.get('text')} (from {f['message_id']})")
    else:
        lines.append("- (none)")
    lines.append("")
    lines.append("## Bookings ledger")
    if store.bookings:
        for b in store.bookings:
            lines.append(
                f"- {b['event_id']}: \"{b['title']}\" {b['start']} .. {b['end']} "
                f"(organiser {b['organiser']}, from {b['source_message_id']})"
            )
    else:
        lines.append("- (none)")
    lines.append("")
    return "\n".join(lines)
