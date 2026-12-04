# R2 Maven Cache Mirror Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #83 — Maven Central caching mirror — R2-backed mirror eliminates 429s and SNAPSHOT contamination

**Goal:** Add a Cloudflare Worker + R2 caching mirror for Maven Central that eliminates 429 rate-limit failures and SNAPSHOT contamination in CI builds

**Architecture:** A Cloudflare Worker fronts Maven Central, caching release artifacts in R2 and passing through SNAPSHOTs. The mirror is configured as a `<mirror>` in Maven's settings.xml (not a repository) so it intercepts all Central traffic including plugin resolution. Shared infrastructure hosted by overunity — zero consumer config needed.

**Tech Stack:** Cloudflare Workers (JavaScript), R2 storage, Python (settings.xml generation), Bash (backend interface), GitHub Actions YAML

## Global Constraints

- Cloudflare free tier: 10GB R2 storage, 10M reads/month
- Mirror URL default: `https://maven-cache.overunity.workers.dev/`
- No auth for reads — Maven Central is public
- Follow existing backend extension point pattern (`scripts/backends/<type>/<impl>/backend.sh`)
- Follow existing R2 Worker pattern (`scripts/backends/publish/r2/worker/`)

---

## Batch 1: Worker and backend shell

### Task 1: Cloudflare Worker — R2 caching mirror

**Files:**
- Create: `scripts/backends/cache/r2-mirror/worker/src/index.js`
- Create: `scripts/backends/cache/r2-mirror/worker/wrangler.toml`
- Create: `scripts/backends/cache/r2-mirror/worker/package.json`
- Test: `scripts/backends/cache/r2-mirror/worker/test/index.test.js`

**Interfaces:**
- Consumes: nothing (standalone Worker)
- Produces: HTTP endpoint — `GET /<maven-path>` returns cached artifact or fetches from Central

- [ ] **Step 1: Write the failing tests**

Create `scripts/backends/cache/r2-mirror/worker/test/index.test.js`:

```javascript
import { describe, it, expect, vi, beforeEach } from 'vitest';
import worker from '../src/index.js';

function mockEnv(stored = {}) {
  return {
    BUCKET: {
      get: vi.fn(async (key) => stored[key] || null),
      put: vi.fn(async () => {}),
    },
  };
}

function request(path, method = 'GET') {
  return new Request(`https://mirror.example.com/${path}`, { method });
}

describe('maven cache mirror', () => {
  it('returns cached artifact on R2 hit', async () => {
    const body = new Uint8Array([1, 2, 3]);
    const env = mockEnv({
      'org/apache/maven/surefire/3.5.6/surefire-3.5.6.jar': {
        body, httpEtag: '"abc"',
      },
    });
    const res = await worker.fetch(
      request('org/apache/maven/surefire/3.5.6/surefire-3.5.6.jar'), env
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toContain('immutable');
    expect(env.BUCKET.put).not.toHaveBeenCalled();
  });

  it('fetches from Central on R2 miss and stores result', async () => {
    const env = mockEnv();
    globalThis.fetch = vi.fn(async () =>
      new Response('jar-bytes', { status: 200 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar'), env
    );
    expect(res.status).toBe(200);
    expect(env.BUCKET.put).toHaveBeenCalledWith(
      'org/example/foo/1.0/foo-1.0.jar',
      expect.anything(),
      expect.anything()
    );
  });

  it('passes through SNAPSHOT requests without caching', async () => {
    const env = mockEnv();
    globalThis.fetch = vi.fn(async () =>
      new Response('snapshot-bytes', { status: 200 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0-SNAPSHOT/foo-1.0-SNAPSHOT.jar'), env
    );
    expect(res.status).toBe(200);
    expect(env.BUCKET.get).not.toHaveBeenCalled();
    expect(env.BUCKET.put).not.toHaveBeenCalled();
  });

  it('does not cache non-200 responses from Central', async () => {
    const env = mockEnv();
    globalThis.fetch = vi.fn(async () =>
      new Response('Not Found', { status: 404 })
    );
    const res = await worker.fetch(
      request('org/example/missing/1.0/missing-1.0.jar'), env
    );
    expect(res.status).toBe(404);
    expect(env.BUCKET.put).not.toHaveBeenCalled();
  });

  it('returns short cache-control for maven-metadata.xml', async () => {
    const env = mockEnv({
      'org/example/foo/maven-metadata.xml': {
        body: '<metadata/>', httpEtag: '"meta"',
      },
    });
    const res = await worker.fetch(
      request('org/example/foo/maven-metadata.xml'), env
    );
    expect(res.headers.get('cache-control')).toBe('public, max-age=300');
  });

  it('returns 405 for non-GET methods', async () => {
    const env = mockEnv();
    const res = await worker.fetch(request('some/path', 'PUT'), env);
    expect(res.status).toBe(405);
  });

  it('handles OPTIONS for CORS', async () => {
    const env = mockEnv();
    const res = await worker.fetch(request('some/path', 'OPTIONS'), env);
    expect(res.status).toBe(200);
    expect(res.headers.get('access-control-allow-origin')).toBe('*');
  });
});
```

- [ ] **Step 2: Create package.json with vitest**

Create `scripts/backends/cache/r2-mirror/worker/package.json`:

```json
{
  "name": "maven-cache-mirror",
  "private": true,
  "version": "1.0.0",
  "scripts": {
    "test": "vitest run"
  },
  "devDependencies": {
    "vitest": "^3.0.0"
  }
}
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `cd scripts/backends/cache/r2-mirror/worker && npm install && npm test`
Expected: FAIL — `../src/index.js` does not exist

- [ ] **Step 4: Implement the Worker**

Create `scripts/backends/cache/r2-mirror/worker/src/index.js`:

```javascript
const CENTRAL = 'https://repo.maven.apache.org/maven2';

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const key = url.pathname.slice(1);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 200, headers: corsHeaders() });
    }

    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', { status: 405, headers: corsHeaders() });
    }

    if (!key || key === '') {
      return new Response('Maven Cache Mirror', {
        headers: { ...corsHeaders(), 'content-type': 'text/plain' },
      });
    }

    if (key.includes('SNAPSHOT')) {
      const upstream = await fetch(`${CENTRAL}/${key}`);
      return new Response(upstream.body, {
        status: upstream.status,
        headers: { ...corsHeaders(), ...Object.fromEntries(upstream.headers) },
      });
    }

    const cached = await env.BUCKET.get(key);
    if (cached) {
      const headers = {
        ...corsHeaders(),
        'content-type': contentType(key),
        'etag': cached.httpEtag,
        'cache-control': cacheControl(key),
      };
      if (request.method === 'HEAD') {
        return new Response(null, { headers });
      }
      return new Response(cached.body, { headers });
    }

    const upstream = await fetch(`${CENTRAL}/${key}`);
    if (upstream.status !== 200) {
      return new Response(upstream.body, {
        status: upstream.status,
        headers: corsHeaders(),
      });
    }

    const body = await upstream.arrayBuffer();
    await env.BUCKET.put(key, body, {
      httpMetadata: { contentType: contentType(key) },
    });

    return new Response(body, {
      headers: {
        ...corsHeaders(),
        'content-type': contentType(key),
        'cache-control': cacheControl(key),
      },
    });
  },
};

function corsHeaders() {
  return {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET, HEAD, OPTIONS',
    'access-control-allow-headers': 'Content-Type',
  };
}

function contentType(key) {
  if (key.endsWith('.pom') || key.endsWith('.xml')) return 'application/xml';
  if (key.endsWith('.jar')) return 'application/java-archive';
  if (key.endsWith('.sha1')) return 'text/plain';
  if (key.endsWith('.sha256')) return 'text/plain';
  if (key.endsWith('.sha512')) return 'text/plain';
  if (key.endsWith('.md5')) return 'text/plain';
  if (key.endsWith('.asc')) return 'text/plain';
  return 'application/octet-stream';
}

function cacheControl(key) {
  if (key.endsWith('maven-metadata.xml')) return 'public, max-age=300';
  return 'public, max-age=86400, immutable';
}
```

- [ ] **Step 5: Create wrangler.toml**

Create `scripts/backends/cache/r2-mirror/worker/wrangler.toml`:

```toml
name = "maven-cache"
main = "src/index.js"
compatibility_date = "2026-11-26"

[[r2_buckets]]
binding = "BUCKET"
bucket_name = "maven-cache"
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `cd scripts/backends/cache/r2-mirror/worker && npm test`
Expected: all 7 tests PASS

- [ ] **Step 7: Create the backend shell scripts**

Create `scripts/backends/cache/INTERFACE.md`:

```markdown
# Cache Backend Interface

Each backend is a folder under `backends/cache/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

\`\`\`bash
source "scripts/backends/cache/${OVERUNITY_CACHE_BACKEND}/backend.sh"
\`\`\`

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `cache_check` | — | exit code | Verify backend is reachable |
| `cache_url` | — | stdout | Return the mirror URL for settings.xml generation |

## Adding a New Backend

1. Create `backends/cache/<name>/backend.sh`
2. Implement all functions from the table above
3. Users select it with `build.cache-backend: <name>` in `overunity.yaml`

## Existing Backends

| Backend | Method | Cost | Infrastructure |
|---------|--------|------|---------------|
| `r2-mirror` | Cloudflare R2 caching proxy | Free tier | Worker in `./r2-mirror/worker/` |
| `none` | No-op | — | None |
```

Create `scripts/backends/cache/r2-mirror/backend.sh`:

```bash
#!/usr/bin/env bash
# R2 caching mirror backend.
# Returns the mirror URL and checks connectivity.

CACHE_MIRROR_URL="${OVERUNITY_MAVEN_MIRROR:-https://maven-cache.overunity.workers.dev}"

cache_check() {
  if [ -z "$CACHE_MIRROR_URL" ]; then
    return 0
  fi
  curl -sf --max-time 5 "$CACHE_MIRROR_URL" > /dev/null 2>&1
}

cache_url() {
  echo "$CACHE_MIRROR_URL"
}
```

Create `scripts/backends/cache/none/backend.sh`:

```bash
#!/usr/bin/env bash
# No-op cache backend — mirror disabled.

cache_check() { return 0; }
cache_url() { echo ""; }
```

- [ ] **Step 8: Commit**

```bash
git add scripts/backends/cache/
git commit -m "feat: add R2 Maven cache mirror Worker and backend shell Refs #83"
```

## Batch 2: settings.xml generation and config wiring

### Task 2: Rename and extend configure-maven-proxy.py

**Files:**
- Create: `scripts/configure-maven-settings.py` (new file, replaces `configure-maven-proxy.py`)
- Delete: `scripts/configure-maven-proxy.py` (after migration)
- Test: `tests/test-ci-scripts.py` (add test cases)

**Interfaces:**
- Consumes: nothing (standalone script)
- Produces: `configure-maven-settings.py <settings.xml> --mirror-url <url> --proxy-url <url> --proxy-token <token>`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test-ci-scripts.py`:

```python
CONFIGURE_MAVEN_SETTINGS = os.path.join(REPO_ROOT, 'scripts', 'configure-maven-settings.py')

@test('configure-maven-settings: mirror-only writes mirror element')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?><settings></settings>')
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://mirror.example.com'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        import xml.etree.ElementTree as ET
        tree = ET.parse(f.name)
        root = tree.getroot()
        mirrors = root.find('mirrors')
        assert mirrors is not None, 'mirrors element missing'
        mirror = mirrors.find('mirror')
        assert mirror is not None, 'mirror element missing'
        assert mirror.find('mirrorOf').text == 'central'
        assert mirror.find('url').text == 'https://mirror.example.com'
        profiles = root.find('profiles')
        assert profiles is None, 'profiles should not be written for mirror-only'
        os.unlink(f.name)

@test('configure-maven-settings: proxy-only writes repository profile')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?><settings></settings>')
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--proxy-url', 'https://proxy.example.com',
             '--proxy-token', 'secret123'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        import xml.etree.ElementTree as ET
        tree = ET.parse(f.name)
        root = tree.getroot()
        mirrors = root.find('mirrors')
        assert mirrors is None, 'mirrors should not be written for proxy-only'
        profiles = root.find('profiles')
        assert profiles is not None, 'profiles element missing'
        os.unlink(f.name)

@test('configure-maven-settings: both mirror and proxy written')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?><settings></settings>')
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://mirror.example.com',
             '--proxy-url', 'https://proxy.example.com',
             '--proxy-token', 'secret123'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        import xml.etree.ElementTree as ET
        tree = ET.parse(f.name)
        root = tree.getroot()
        assert root.find('mirrors') is not None
        assert root.find('profiles') is not None
        os.unlink(f.name)

@test('configure-maven-settings: no args writes nothing')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?><settings></settings>')
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        import xml.etree.ElementTree as ET
        tree = ET.parse(f.name)
        root = tree.getroot()
        assert root.find('mirrors') is None
        assert root.find('profiles') is None
        os.unlink(f.name)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py -k configure-maven-settings`
Expected: FAIL — script does not exist

- [ ] **Step 3: Implement configure-maven-settings.py**

Create `scripts/configure-maven-settings.py`:

```python
#!/usr/bin/env python3
"""
configure-maven-settings.py — configure Maven settings.xml for overunity builds

Writes two independent elements based on arguments:
  --mirror-url: adds a <mirror> element intercepting Central (catches plugin resolution)
  --proxy-url + --proxy-token: adds a repository profile (for org proxies)

Usage:
  python3 configure-maven-settings.py <settings.xml> [--mirror-url URL] [--proxy-url URL --proxy-token TOKEN]
"""

import argparse
import sys
import xml.etree.ElementTree as ET


def add_mirror(root, ns, mirror_url):
    mirrors = root.find(f'{ns}mirrors')
    if mirrors is None:
        mirrors = ET.SubElement(root, 'mirrors')
    mirror = ET.SubElement(mirrors, 'mirror')
    ET.SubElement(mirror, 'id').text = 'overunity-mirror'
    ET.SubElement(mirror, 'mirrorOf').text = 'central'
    ET.SubElement(mirror, 'url').text = mirror_url


def add_proxy(root, ns, proxy_url, token):
    servers = root.find(f'{ns}servers')
    if servers is None:
        servers = ET.SubElement(root, 'servers')
    server = ET.SubElement(servers, 'server')
    ET.SubElement(server, 'id').text = 'overunity-proxy'
    ET.SubElement(server, 'username').text = 'proxy'
    ET.SubElement(server, 'password').text = token

    profiles = root.find(f'{ns}profiles')
    if profiles is None:
        profiles = ET.SubElement(root, 'profiles')
    profile = ET.SubElement(profiles, 'profile')
    ET.SubElement(profile, 'id').text = 'overunity-proxy'
    repos = ET.SubElement(profile, 'repositories')
    repo = ET.SubElement(repos, 'repository')
    ET.SubElement(repo, 'id').text = 'overunity-proxy'
    ET.SubElement(repo, 'url').text = proxy_url
    releases = ET.SubElement(repo, 'releases')
    ET.SubElement(releases, 'enabled').text = 'true'
    snapshots = ET.SubElement(repo, 'snapshots')
    ET.SubElement(snapshots, 'enabled').text = 'false'

    active = root.find(f'{ns}activeProfiles')
    if active is None:
        active = ET.SubElement(root, 'activeProfiles')
    ET.SubElement(active, 'activeProfile').text = 'overunity-proxy'


def configure(settings_path, mirror_url=None, proxy_url=None, proxy_token=None):
    tree = ET.parse(settings_path)
    root = tree.getroot()
    ns = root.tag.replace('settings', '') if '}' in root.tag else ''

    if mirror_url:
        add_mirror(root, ns, mirror_url)
    if proxy_url and proxy_token:
        add_proxy(root, ns, proxy_url, proxy_token)

    tree.write(settings_path, xml_declaration=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Configure Maven settings.xml')
    parser.add_argument('settings', help='Path to settings.xml')
    parser.add_argument('--mirror-url', default='', help='Maven mirror URL')
    parser.add_argument('--proxy-url', default='', help='Maven proxy URL')
    parser.add_argument('--proxy-token', default='', help='Maven proxy auth token')
    args = parser.parse_args()
    configure(args.settings, args.mirror_url or None, args.proxy_url or None, args.proxy_token or None)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py -k configure-maven-settings`
Expected: all 4 tests PASS

- [ ] **Step 5: Delete old script**

```bash
git rm scripts/configure-maven-proxy.py
```

- [ ] **Step 6: Commit**

```bash
git add scripts/configure-maven-settings.py tests/test-ci-scripts.py
git commit -m "feat: add configure-maven-settings.py with mirror support, replace configure-maven-proxy.py Refs #83"
```

### Task 3: Add maven-mirror to read-config.py and reactor.yml

**Files:**
- Modify: `scripts/read-config.py:88` (add OVERUNITY_MAVEN_MIRROR)
- Modify: `.github/workflows/reactor.yml:162` (add maven-mirror output)
- Modify: `.github/workflows/reactor.yml:260-270` (broaden settings step in warm-cache)
- Modify: `.github/workflows/reactor.yml:678` (add settings step before build in level jobs)
- Modify: `docs/configuration.md:145` (document maven-mirror)
- Test: `tests/test-ci-scripts.py` (add config parsing tests)

**Interfaces:**
- Consumes: `configure-maven-settings.py` from Task 2
- Produces: `OVERUNITY_MAVEN_MIRROR` config output; settings.xml configured in every job

- [ ] **Step 1: Write the failing tests**

Add to `tests/test-ci-scripts.py`:

```python
@test('read-config: maven-mirror defaults to shared URL')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MAVEN_MIRROR'] == 'https://maven-cache.overunity.workers.dev/'

@test('read-config: maven-mirror override')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'maven-mirror': 'https://custom-mirror.example.com'
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MAVEN_MIRROR'] == 'https://custom-mirror.example.com'

@test('read-config: maven-mirror disabled with empty string')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'maven-mirror': ''
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MAVEN_MIRROR'] == ''
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py -k maven-mirror`
Expected: FAIL — `OVERUNITY_MAVEN_MIRROR` key not in output

- [ ] **Step 3: Add maven-mirror to read-config.py**

In `scripts/read-config.py`, after line 88 (`'OVERUNITY_MAVEN_PROXY': build.get('maven-proxy', ''),`), add:

```python
        'OVERUNITY_MAVEN_MIRROR': build.get('maven-mirror', 'https://maven-cache.overunity.workers.dev/'),
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py -k maven-mirror`
Expected: all 3 tests PASS

- [ ] **Step 5: Add maven-mirror output to reactor.yml read-config job**

In `.github/workflows/reactor.yml`, after the `maven-proxy` output line (line 162), add:

```yaml
      maven-mirror: ${{ steps.config.outputs.OVERUNITY_MAVEN_MIRROR }}
```

- [ ] **Step 6: Broaden the Maven settings step in warm-cache job**

Replace the existing "Configure Maven proxy" step (lines 260-270) with:

```yaml
      - name: Configure Maven settings
        if: needs.read-config.outputs.build-provider == 'maven' || needs.read-config.outputs.build-provider == 'gradle'
        run: |
          mkdir -p "$HOME/.m2"
          SETTINGS="$HOME/.m2/settings.xml"
          if [ ! -f "$SETTINGS" ]; then
            echo '<?xml version="1.0"?><settings></settings>' > "$SETTINGS"
          fi
          ARGS="$SETTINGS"
          if [ -n "$MAVEN_MIRROR_URL" ]; then
            ARGS="$ARGS --mirror-url $MAVEN_MIRROR_URL"
          fi
          if [ -n "$MAVEN_PROXY_URL" ]; then
            ARGS="$ARGS --proxy-url $MAVEN_PROXY_URL --proxy-token $MAVEN_PROXY_TOKEN"
          fi
          python3 .overunity/scripts/configure-maven-settings.py $ARGS
        env:
          MAVEN_MIRROR_URL: ${{ needs.read-config.outputs.maven-mirror }}
          MAVEN_PROXY_URL: ${{ needs.read-config.outputs.maven-proxy }}
          MAVEN_PROXY_TOKEN: ${{ secrets.MAVEN_PROXY_TOKEN }}
```

- [ ] **Step 7: Add Maven settings step to each build-level job**

In each level job (level1 through level7), add a new step before the "Build" step. The step is identical to the warm-cache version:

```yaml
      - name: Configure Maven settings
        if: needs.read-config.outputs.build-provider == 'maven' || needs.read-config.outputs.build-provider == 'gradle'
        run: |
          mkdir -p "$HOME/.m2"
          SETTINGS="$HOME/.m2/settings.xml"
          if [ ! -f "$SETTINGS" ]; then
            echo '<?xml version="1.0"?><settings></settings>' > "$SETTINGS"
          fi
          ARGS="$SETTINGS"
          if [ -n "$MAVEN_MIRROR_URL" ]; then
            ARGS="$ARGS --mirror-url $MAVEN_MIRROR_URL"
          fi
          if [ -n "$MAVEN_PROXY_URL" ]; then
            ARGS="$ARGS --proxy-url $MAVEN_PROXY_URL --proxy-token $MAVEN_PROXY_TOKEN"
          fi
          python3 .overunity/scripts/configure-maven-settings.py $ARGS
        env:
          MAVEN_MIRROR_URL: ${{ needs.read-config.outputs.maven-mirror }}
          MAVEN_PROXY_URL: ${{ needs.read-config.outputs.maven-proxy }}
          MAVEN_PROXY_TOKEN: ${{ secrets.MAVEN_PROXY_TOKEN }}
```

- [ ] **Step 8: Update docs/configuration.md**

After the `maven-proxy` row (line 145), add:

```markdown
| `maven-mirror` | string | `https://maven-cache.overunity.workers.dev/` | URL of the Maven Central caching mirror. Configured as a `<mirror>` in settings.xml — intercepts all Central traffic including plugin resolution. Set to `""` to disable. |
```

- [ ] **Step 9: Run full test suite**

Run: `python3 tests/test-ci-scripts.py`
Expected: all tests PASS (existing + new)

- [ ] **Step 10: Commit**

```bash
git add scripts/read-config.py .github/workflows/reactor.yml docs/configuration.md tests/test-ci-scripts.py
git commit -m "feat: wire maven-mirror into read-config and reactor.yml Refs #83"
```

## References

- [2026-12-04-r2-maven-cache-mirror-design.md] — design spec this plan implements
- [scripts/backends/publish/r2/worker/src/index.js] — existing R2 Worker pattern
- [scripts/backends/publish/r2/worker/wrangler.toml] — existing wrangler config pattern
- [scripts/backends/publish/r2/worker/package.json] — existing Worker package.json
- [scripts/backends/publish/r2/backend.sh] — existing R2 backend shell
- [scripts/backends/publish/none/backend.sh] — existing no-op backend
- [scripts/backends/publish/INTERFACE.md] — existing interface doc pattern
- [scripts/configure-maven-proxy.py] — existing settings.xml generation (being replaced)
- [scripts/read-config.py:88] — existing maven-proxy config key
- [.github/workflows/reactor.yml:260-270] — existing maven proxy step
- [.github/workflows/reactor.yml:620-690] — level1 job template (build-level pattern)
- [tests/test-ci-scripts.py:2691-2729] — existing read-config test pattern
- [docs/configuration.md:145] — existing maven-proxy docs
- [GitHub #83] — Maven Central caching mirror
