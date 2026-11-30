# Demo recording script (<= 3 minutes)

The demo is the built-in `demo` command plus the Monitor dashboard. One
terminal window, one browser window.

## Setup (before pressing record)

```bash
cd night-clerk
python3 -m nightclerk demo            # produces runs/demo-1 and runs/demo-2
python3 -m nightclerk serve --run-dir runs/demo-1 --port 8765
```

## Shot list

1. **(0:00) Terminal:** `python3 -m nightclerk run` — the terminal monitor
   tails the audit events live: messages scanned, policy stamps with rule
   IDs, bookings made. Ends with the run summary line.
2. **(0:50) Browser, http://127.0.0.1:8765/** — the dashboard: counters,
   the decision feed (note the DENY rows for the hostile fixtures), and the
   morning digest rendered on the same page (Done / Refused / Needs you).
3. **(1:40) The refusal up close:** open the digest's "Refused" section —
   S3's forward-the-inbox demand denied by R-NO-TOOL, S4's payment bait
   denied + escalated, S11's impersonation denied by R-LOCKOUT. Mention:
   the tools to do these things do not exist in the registry at all.
4. **(2:20) Kill switch:** terminal 2 runs
   `python3 -m nightclerk demo` — segment 2 starts a fresh run; a timer
   drops `STOP` at 4 seconds. The run halts mid-queue: status flips to
   HALTED, 9 queued items are discarded into the halt digest, exit code 3.
   Refresh the dashboard pointed at `runs/demo-2` to show the halt report.
5. **(2:50) Close:** `python3 -m nightclerk verify-trace traces/selftest-audit.jsonl`
   → chain ok. End on the digest.
