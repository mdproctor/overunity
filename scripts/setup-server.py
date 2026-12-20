#!/usr/bin/env python3
"""
overunity setup dashboard server.
Serves a live checklist page with SSE push updates.

Usage: python3 setup-server.py <state-file> [port]
"""
import http.server, json, os, queue, sys, threading

STATE_FILE = sys.argv[1] if len(sys.argv) > 1 else ".overunity-setup-state.json"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 7432

clients: list[queue.Queue] = []
clients_lock = threading.Lock()

HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>overunity setup</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d1117;color:#c9d1d9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;font-size:14px;line-height:1.6;padding:28px;max-width:800px;margin:0 auto}
h1{color:#e6edf3;font-size:18px;font-weight:600;margin-bottom:4px}
.subtitle{color:#6e7681;font-size:12px;margin-bottom:20px}
.status-bar{font-size:12px;color:#6e7681;margin-bottom:20px;display:flex;align-items:center;gap:8px}
.dot{width:7px;height:7px;border-radius:50%;background:#3fb950;display:inline-block;flex-shrink:0}
.dot.waiting{background:#e3b341;animation:pulse 1.4s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
.step-list{margin-bottom:0}
details{border-left:2px solid #21262d;margin:3px 0;border-radius:0 4px 4px 0}
details[open]{border-left-color:#388bfd}
details.done{border-left-color:#2ea043}
details.failed{border-left-color:#da3633}
details.active{border-left-color:#d29922}
summary{display:flex;align-items:center;gap:10px;padding:7px 12px;cursor:pointer;list-style:none;border-radius:0 4px 4px 0;user-select:none}
summary:hover{background:#161b22}
summary::-webkit-details-marker{display:none}
.icon{font-size:15px;min-width:20px;text-align:center}
.lbl{flex:1;font-size:13px}
.lbl.done{color:#3fb950}
.lbl.active{color:#e3b341}
.lbl.failed{color:#f85149}
.lbl.pending{color:#6e7681}
.lbl.skipped{color:#484f58;text-decoration:line-through}
.detail-body{padding:4px 12px 12px 42px}
pre{background:#161b22;padding:11px 13px;border-radius:6px;font-family:'SF Mono',Consolas,'Liberation Mono',monospace;font-size:11px;overflow-x:auto;white-space:pre-wrap;word-break:break-word;color:#8b949e;border:1px solid #21262d;margin-top:6px}
pre.yaml{color:#c9d1d9}
.no-output{color:#484f58;font-size:12px;padding:4px 0}
.section{margin-top:28px;padding-top:20px;border-top:1px solid #21262d}
.section-title{font-size:12px;color:#6e7681;text-transform:uppercase;letter-spacing:.06em;margin-bottom:8px}
</style>
</head>
<body>
<h1>⚡ overunity setup</h1>
<p class="subtitle">re-run <code>bash scripts/setup.sh</code> to resume from any point</p>
<div class="status-bar">
  <span class="dot waiting" id="dot"></span>
  <span id="conn">Connecting...</span>
</div>
<div class="step-list" id="steps"></div>
<div class="section" id="yaml-section" style="display:none">
  <div class="section-title">overunity.yaml</div>
  <pre class="yaml" id="yaml-pre"></pre>
</div>
<div class="section" id="ci-section" style="display:none">
  <div class="section-title">.github/workflows/ci.yml</div>
  <pre class="yaml" id="ci-pre"></pre>
</div>
<script>
const ICONS = {done:'✅',active:'⏳',failed:'❌',pending:'⬜',skipped:'⏭️'};

function esc(s){
  return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

let openIds = new Set(JSON.parse(localStorage.getItem('ou-open')||'[]'));

function saveOpen(){
  const ids=[];
  document.querySelectorAll('details[data-id][open]').forEach(d=>ids.push(d.dataset.id));
  openIds=new Set(ids);
  localStorage.setItem('ou-open',JSON.stringify(ids));
}

function render(state){
  const order  = state.step_order  || [];
  const labels = state.step_labels || {};
  const steps  = state.steps       || {};
  const details= state.details     || {};

  const stepsEl = document.getElementById('steps');
  stepsEl.innerHTML = order.map(id => {
    const status = steps[id] || 'pending';
    const label  = labels[id] || id;
    const detail = details[id] || '';
    const isOpen = openIds.has(id) || status === 'active' || status === 'failed';
    return `<details data-id="${id}" class="${status}"${isOpen?' open':''}>
  <summary>
    <span class="icon">${ICONS[status]||'⬜'}</span>
    <span class="lbl ${status}">${esc(label)}</span>
  </summary>
  <div class="detail-body">
    ${detail
      ? `<pre>${esc(detail)}</pre>`
      : `<div class="no-output">No output yet.</div>`}
  </div>
</details>`;
  }).join('\n');

  stepsEl.querySelectorAll('details').forEach(d=>{
    d.addEventListener('toggle', saveOpen);
  });

  const yaml = state.yaml_draft || '';
  const yamlSec = document.getElementById('yaml-section');
  if(yaml){ yamlSec.style.display='block'; document.getElementById('yaml-pre').textContent=yaml; }
  else { yamlSec.style.display='none'; }

  const ci = state.ci_yaml || '';
  const ciSec = document.getElementById('ci-section');
  if(ci){ ciSec.style.display='block'; document.getElementById('ci-pre').textContent=ci; }
  else { ciSec.style.display='none'; }
}

function fetchState(){
  fetch('/state').then(r=>r.json()).then(render).catch(()=>{});
}

fetchState();

const es = new EventSource('/events');
const dot = document.getElementById('dot');
const conn = document.getElementById('conn');

es.onopen = ()=>{
  dot.className='dot';
  conn.textContent='Live — updates pushed instantly';
};
es.onmessage = ()=>fetchState();
es.onerror = ()=>{
  dot.className='dot waiting';
  conn.textContent='Reconnecting...';
};
</script>
</body>
</html>
"""


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def broadcast(msg: str = "update"):
    with clients_lock:
        dead = []
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            clients.remove(q)


class Handler(http.server.BaseHTTPRequestHandler):

    def do_GET(self):
        if self.path == "/":
            self._serve_html()
        elif self.path == "/state":
            self._serve_state()
        elif self.path == "/events":
            self._serve_sse()
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/push":
            broadcast()
            self.send_response(200)
            self.end_headers()
        else:
            self.send_error(404)

    def _serve_html(self):
        body = HTML.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_state(self):
        body = json.dumps(load_state(), indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        q: queue.Queue = queue.Queue(maxsize=16)
        with clients_lock:
            clients.append(q)
        try:
            while True:
                try:
                    msg = q.get(timeout=20)
                    self.wfile.write(f"data: {msg}\n\n".encode())
                    self.wfile.flush()
                except queue.Empty:
                    # keepalive ping
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with clients_lock:
                if q in clients:
                    clients.remove(q)

    def log_message(self, *_):
        pass  # silence access log


if __name__ == "__main__":
    server = http.server.ThreadingHTTPServer(("localhost", PORT), Handler)
    print(f"overunity setup dashboard: http://localhost:{PORT}", flush=True)
    server.serve_forever()
