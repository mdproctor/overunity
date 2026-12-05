#!/usr/bin/env python3
"""
Dashboard multi-topology view tests.

Tests the org landing page, topology focus, and navigation using
a mock server with fake data. Run with Playwright available.

Usage: python3 tests/test-dashboard-views.py
"""

import http.server
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DASHBOARD_DIR = os.path.join(REPO_ROOT, 'scripts', 'backends', 'dashboard', 'cloudflare')

MOCK_ORG_SUMMARY = {
    "org": "testorg",
    "topologies": [
        {"id": "main-pipeline", "current": {"run_id": 100, "started": "2026-12-05T10:00:00Z", "phases_summary": {"success": 3, "failure": 1, "pending": 0, "in_progress": 0}}, "last_build": {"conclusion": "failure"}},
        {"id": "small-topo", "current": {"run_id": 200, "started": "2026-12-05T11:00:00Z", "phases_summary": {"success": 2, "failure": 0, "pending": 0, "in_progress": 0}}, "last_build": {"conclusion": "success"}},
    ],
    "repos": [
        {"name": "auth", "current": {"run_id": 300, "phases": [{"name": "auth", "status": "success"}]}},
        {"name": "billing", "current": {"run_id": 400, "phases": [{"name": "billing", "status": "failure"}]}},
        {"name": "docs", "current": None},
    ],
    "stats": {"total_repos": 5, "pass_rate": 0.60, "recent_failures": 2}
}

MOCK_TOPOLOGY_PROGRESS = {
    "current": {
        "run_id": 100, "run_url": "https://github.com/test/actions/runs/100",
        "commit": "abc1234", "started": "2026-12-05T10:00:00Z", "build_mode": "full",
        "phases": [
            {"name": "parent", "status": "success", "duration_s": 30, "tests_run": 10, "tests_failed": 0, "modules": 1},
            {"name": "engine", "status": "success", "duration_s": 90, "tests_run": 200, "tests_failed": 0, "modules": 5},
            {"name": "connectors", "status": "failure", "duration_s": 60, "tests_run": 50, "tests_failed": 2, "modules": 3},
            {"name": "deploy", "status": "pending", "tests_run": 0, "tests_failed": 0, "modules": 1},
        ],
        "events": []
    },
    "history": [], "_archives": [],
    "pipeline": {"levels": [
        {"id": "L1", "stacks": [["parent"]]},
        {"id": "L2", "stacks": [["engine"]]},
        {"id": "L3", "stacks": [["connectors"]]},
        {"id": "L4", "stacks": [["deploy"]]},
    ]}
}

MOCK_LEGACY_PROGRESS = {
    "current": {
        "run_id": 999, "run_url": "#", "commit": "legacy123",
        "started": "2026-12-05T09:00:00Z", "build_mode": "full",
        "phases": [{"name": "build", "status": "success", "duration_s": 120, "tests_run": 500, "tests_failed": 0, "modules": 10}],
        "events": []
    },
    "history": [], "_archives": []
}

class MockHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DASHBOARD_DIR, **kwargs)

    def do_GET(self):
        if self.path.startswith('/org/') and self.path.endswith('/summary'):
            self._json(MOCK_ORG_SUMMARY)
        elif self.path.startswith('/t/') and '/progress' in self.path:
            self._json(MOCK_TOPOLOGY_PROGRESS)
        elif self.path == '/progress':
            self._json(MOCK_LEGACY_PROGRESS)
        elif self.path == '/' or self.path.startswith('/index-pages'):
            self.path = '/index-pages.html' if '?' not in self.path and '#' not in self.path else self.path.split('?')[0].split('#')[0]
            if not self.path.endswith('.html'):
                self.path = '/index-pages.html'
            super().do_GET()
        else:
            super().do_GET()

    def _json(self, data):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def log_message(self, format, *args):
        pass

failures = []

def test(name):
    def decorator(fn):
        try:
            fn()
            print(f'  PASS  {name}')
        except AssertionError as e:
            failures.append(f'{name}: {e}')
            print(f'  FAIL  {name}: {e}')
        except Exception as e:
            failures.append(f'{name}: {type(e).__name__}: {e}')
            print(f'  FAIL  {name}: {type(e).__name__}: {e}')
    return decorator

def fetch_page(port, path):
    url = f'http://127.0.0.1:{port}{path}'
    return urllib.request.urlopen(url, timeout=5).read().decode()


print('Dashboard multi-topology view tests')
print('=' * 50)

server = http.server.HTTPServer(('127.0.0.1', 0), MockHandler)
port = server.server_address[1]
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()

print(f'Mock server on port {port}')

# ── HTML structure tests ──────────────────────────────────────────

@test('html: org-landing section exists')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'id="org-landing"' in html

@test('html: org-stats element exists')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'id="org-stats"' in html

@test('html: topology-cards element exists')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'id="topology-cards"' in html

@test('html: repo-list element exists')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'id="repo-list"' in html

@test('html: repo-controls with sort dropdown exists')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'id="repo-controls"' in html

# ── JavaScript function tests ────────────────────────────────────

@test('js: parseHash function defined')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'function parseHash()' in html

@test('js: setHash function defined')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'function setHash(' in html

@test('js: fetchOrgSummary function defined')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'async function fetchOrgSummary(' in html

@test('js: fetchTopologyProgress function defined')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'async function fetchTopologyProgress(' in html

@test('js: renderOrgLanding function defined')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'async function renderOrgLanding(' in html

@test('js: topology mode uses shared rendering pipeline')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'fetchTopologyProgress(params.topology)' in html

@test('js: renderRepoList function defined')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'function renderRepoList(' in html

@test('js: viewMode routing covers org, topology, legacy')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert "viewMode === 'org'" in html
    assert "viewMode === 'topology'" in html
    assert 'renderOrgLanding' in html
    assert 'fetchTopologyProgress' in html

# ── API endpoint tests ───────────────────────────────────────────

@test('api: /org/testorg/summary returns valid JSON')
def _():
    data = json.loads(fetch_page(port, '/org/testorg/summary'))
    assert data['org'] == 'testorg'
    assert len(data['topologies']) == 2
    assert len(data['repos']) == 3
    assert 'stats' in data

@test('api: /org/testorg/summary stats are correct')
def _():
    data = json.loads(fetch_page(port, '/org/testorg/summary'))
    assert data['stats']['total_repos'] == 5
    assert data['stats']['pass_rate'] == 0.60
    assert data['stats']['recent_failures'] == 2

@test('api: /org/testorg/summary topologies have expected fields')
def _():
    data = json.loads(fetch_page(port, '/org/testorg/summary'))
    topo = data['topologies'][0]
    assert 'id' in topo
    assert 'current' in topo
    assert 'last_build' in topo
    assert 'phases_summary' in topo['current']

@test('api: /t/main-pipeline/progress returns valid JSON')
def _():
    data = json.loads(fetch_page(port, '/t/main-pipeline/progress'))
    assert data['current']['run_id'] == 100
    assert len(data['current']['phases']) == 4

@test('api: /progress (legacy) returns valid JSON')
def _():
    data = json.loads(fetch_page(port, '/progress'))
    assert data['current']['run_id'] == 999

# ── Filter pill UI tests ─────────────────────────────────────────

@test('html: filter pills for passed/failed/building')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert '>passed</span>' in html or "'>passed<" in html or 'passed</span>' in html
    assert '>failed</span>' in html or "'>failed<" in html or 'failed</span>' in html
    assert '>building</span>' in html or "'>building<" in html or 'building</span>' in html

@test('js: sort options include A-Z, Recent build, Recent failure')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'A-Z' in html
    assert 'Recent build' in html
    assert 'Recent failure' in html

# ── Navigation tests ─────────────────────────────────────────────

@test('js: hashchange listener registered before routing')
def _():
    html = fetch_page(port, '/index-pages.html')
    hashchange_pos = html.find('hashchange')
    viewmode_pos = html.find("var viewMode")
    assert hashchange_pos < viewmode_pos, \
        'hashchange listener must be registered before viewMode routing (otherwise org view skips it)'

@test('js: setHash exposed on window')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'window.setHash = setHash' in html

@test('js: renderRepoList exposed on window')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'window.renderRepoList = renderRepoList' in html

@test('js: topology cards have onclick with setHash')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'setHash({org:' in html or "setHash({org:\\'" in html

@test('js: topology focus shows breadcrumb back link')
def _():
    html = fetch_page(port, '/index-pages.html')
    assert 'href="#org=' in html or "href=\\'#org=" in html or 'href=\\"#org=' in html

# ── Summary ──────────────────────────────────────────────────────

server.shutdown()

print()
if failures:
    print(f'FAILED: {len(failures)} test(s)')
    for f in failures:
        print(f'  - {f}')
    sys.exit(1)
else:
    print('All tests passed')
