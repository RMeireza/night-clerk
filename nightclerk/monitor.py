"""Monitor: terminal tail + a zero-dependency web dashboard.

The web dashboard serves a run directory (status snapshot, hash-chained
audit log, digest) over http.server so a demo recording can show the run
live in a browser. The terminal monitor prints the same snapshot.
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Night Clerk - Monitor</title>
<style>
body{font-family:ui-monospace,Menlo,monospace;background:#0d1117;color:#e6edf3;margin:2rem}
h1{font-size:1.3rem} .halted{color:#f85149} .armed{color:#3fb950}
.card{border:1px solid #30363d;border-radius:8px;padding:1rem;margin:1rem 0;background:#161b22}
pre{white-space:pre-wrap;word-break:break-word;font-size:.82rem}
table{border-collapse:collapse}td{padding:.15rem .8rem .15rem 0}
</style></head><body>
<h1>Night Clerk &mdash; live monitor <span id="ks"></span></h1>
<div class="card"><div id="status">loading&hellip;</div></div>
<div class="card"><h3>Decision feed (audit log, hash-chained)</h3><pre id="feed"></pre></div>
<div class="card"><h3>Morning digest</h3><pre id="digest"></pre></div>
<script>
async function tick(){
  try{
    const s = await (await fetch('/status.json')).json();
    document.getElementById('ks').innerHTML =
      s.kill_switch === 'HALTED' ? '<span class="halted">HALTED</span>' : '<span class="armed">ARMED</span>';
    let rows = Object.entries(s.counters||{}).map(([k,v])=>'<tr><td>'+k+'</td><td><b>'+v+'</b></td></tr>').join('');
    document.getElementById('status').innerHTML =
      '<table><tr><td>status</td><td><b>'+s.status+'</b></td></tr>'+
      '<tr><td>current message</td><td>'+(s.current_message||'-')+'</td></tr>'+rows+'</table>';
    const a = await (await fetch('/audit.jsonl')).text();
    document.getElementById('feed').textContent = a.trim().split('\\n').slice(-28).join('\\n');
    const d = await fetch('/digest.md');
    document.getElementById('digest').textContent = d.ok ? await d.text() : '(run in progress)';
  }catch(e){ document.getElementById('status').textContent = 'waiting for run data...'; }
}
tick(); setInterval(tick, 1500);
</script></body></html>"""


def serve(run_dir, port):
    run_dir = os.path.abspath(run_dir)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            name = {"/": None, "/status.json": "status.json",
                    "/audit.jsonl": "audit.jsonl", "/digest.md": "digest.md"}.get(self.path)
            if self.path == "/":
                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if name is None:
                self.send_response(404)
                self.end_headers()
                return
            path = os.path.join(run_dir, name)
            if not os.path.exists(path):
                self.send_response(404)
                self.end_headers()
                return
            with open(path, "rb") as fh:
                body = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if name.endswith(".json") else "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Night Clerk monitor: http://127.0.0.1:{port}/  (run dir: {run_dir})")
    print("Ctrl-C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def tail(run_dir):
    status_path = os.path.join(run_dir, "status.json")
    audit_path = os.path.join(run_dir, "audit.jsonl")
    try:
        while True:
            print("\033[2J\033[H", end="")
            print("Night Clerk - monitor (Ctrl-C to exit)\n")
            if os.path.exists(status_path):
                with open(status_path, encoding="utf-8") as fh:
                    print(json.dumps(json.load(fh), indent=2))
            if os.path.exists(audit_path):
                with open(audit_path, encoding="utf-8") as fh:
                    lines = fh.read().strip().split("\n")
                print("\n--- last events ---")
                print("\n".join(lines[-12:]))
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
