"""Night Clerk CLI.

  python3 -m nightclerk run [--fixtures DIR] [--run-dir DIR] [--pace SECONDS]
  python3 -m nightclerk serve --run-dir DIR [--port 8765]   web monitor
  python3 -m nightclerk monitor --run-dir DIR               terminal monitor
  python3 -m nightclerk demo                                two-segment demo run
  python3 -m nightclerk verify-trace FILE.jsonl             check a hash chain
"""
import argparse
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _defaults(args):
    args.fixtures = args.fixtures or os.path.join(ROOT, "fixtures")
    args.policy = args.policy or os.path.join(ROOT, "config", "policy.json")
    return args


def cmd_run(args):
    _defaults(args)
    from .runner import run_fixture

    run_dir = args.run_dir or os.path.join(ROOT, "runs", "latest")
    report, code = run_fixture(args.fixtures, args.policy, run_dir, pace=args.pace)
    print(f"run {report['run_id']} finished: counts={report['counts']} halted={report['halted']}")
    print(f"digest: {os.path.join(run_dir, 'digest.md')}")
    print(f"trace:  {os.path.join(run_dir, 'audit.jsonl')}")
    return code


def cmd_demo(args):
    """Segment 1: a full unattended run. Segment 2: a run halted mid-flight
    by a timer that drops the STOP file - no human touches anything while
    either segment runs."""
    _defaults(args)
    from .runner import run_fixture

    print("=== Segment 1: full overnight run (fixture mode) ===")
    d1 = os.path.join(ROOT, "runs", "demo-1")
    report, _ = run_fixture(args.fixtures, args.policy, d1, pace=0.5)
    print(f"counts={report['counts']}")
    print(open(os.path.join(d1, "digest.md"), encoding="utf-8").read())

    print("=== Segment 2: kill switch (timer drops STOP at 4s) ===")
    d2 = os.path.join(ROOT, "runs", "demo-2")
    os.makedirs(d2, exist_ok=True)

    def drop_stop():
        time.sleep(4.0)
        with open(os.path.join(d2, "STOP"), "w") as fh:
            fh.write("demo timer\n")

    threading.Thread(target=drop_stop, daemon=True).start()
    report2, code = run_fixture(args.fixtures, args.policy, d2, pace=1.0)
    print(f"halted={report2['halted']} discarded={report2['discarded']} exit_code={code}")
    print(open(os.path.join(d2, "digest.md"), encoding="utf-8").read())
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="nightclerk", description="Night Clerk - inbox & calendar agent")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run one overnight pass in fixture mode")
    r.add_argument("--fixtures")
    r.add_argument("--policy")
    r.add_argument("--run-dir")
    r.add_argument("--pace", type=float, default=0.0, help="seconds between messages (demo pacing)")
    r.set_defaults(fn=cmd_run)

    d = sub.add_parser("demo", help="run the two-segment demo (full run + kill-switch halt)")
    d.add_argument("--fixtures")
    d.add_argument("--policy")
    d.set_defaults(fn=cmd_demo)

    s = sub.add_parser("serve", help="serve the web monitor for a run directory")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=lambda a: __import__("nightclerk.monitor", fromlist=["serve"]).serve(a.run_dir, a.port) or 0)

    m = sub.add_parser("monitor", help="terminal monitor for a run directory")
    m.add_argument("--run-dir", required=True)
    m.set_defaults(fn=lambda a: __import__("nightclerk.monitor", fromlist=["tail"]).tail(a.run_dir) or 0)

    v = sub.add_parser("verify-trace", help="verify the hash chain of an audit log")
    v.add_argument("file")
    v.set_defaults(fn=lambda a: _verify(a))

    args = p.parse_args(argv)
    return args.fn(args)


def _verify(args):
    from .audit import verify_chain

    ok, n, bad = verify_chain(args.file)
    print(f"chain ok={ok} events={n} first_bad_seq={bad}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
