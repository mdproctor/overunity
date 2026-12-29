# Health Checks

overunity's health check system analyses the impact of `reactor.yml` changes before they land. Run it locally before pushing a reactor.yml change, or let CI run it automatically on every push.

## Running the checker

```bash
python3 scripts/check-reactor-impact.py [options]
```

| Option | Default | Description |
|--------|---------|-------------|
| `--base=<git-ref\|file>` | `HEAD~1` | Before snapshot — a git ref (`HEAD~1`, a commit SHA, a branch name) or a file path. If the file doesn't exist at that ref, `before_yml` is `None` (new file). |
| `--after=<file>` | `.github/workflows/reactor.yml` | After snapshot — the file to compare against. |
| `--pipeline=<file>` | — | Consumer `pipeline.yaml`. Enables the dependency-mismatch check. |
| `--repo=<org/name>` | — | GitHub repo for fetching recent run timing data via `gh api`. Without this, timing-dependent checks run without impact estimates. |
| `--runs=<N>` | `5` | Number of recent successful runs to fetch for timing data. |
| `--fail-on-warn` | off | Exit 1 on warnings as well as errors. Off by default — warnings are informational. |
| `--json` | off | Output JSON array instead of human-readable report. |

**Examples:**

```bash
# Compare against the previous commit (most common)
python3 scripts/check-reactor-impact.py --base=HEAD~1

# Compare with real timing data from recent KIE runs
python3 scripts/check-reactor-impact.py \
  --base=HEAD~1 \
  --pipeline=docs/pipeline.yaml \
  --repo=kie-overunity/kie-all \
  --runs=5

# Compare two explicit files
python3 scripts/check-reactor-impact.py \
  --base=path/to/reactor-before.yml \
  --after=path/to/reactor-after.yml

# Gate a CI step on errors only (warnings don't block)
python3 scripts/check-reactor-impact.py --base=HEAD~1
```

**Prerequisites:** `pyyaml` (`pip install pyyaml`). The `--repo` option requires the `gh` CLI, authenticated.

## Output format

```
overunity impact check
─────────────────────────────────────────────
✓  concurrency-change           no concurrency changes
⚠  level-dependency-order       level4 depends-on changed: level2 → level3
   Impact: +18m to critical path (avg L3=18m across 3 runs)
   Before: critical path = L1(17m) + L2(30m) + L3∥L4(19m) = 66m
   After:  critical path = L1(17m) + L2(30m) + L3(18m) + L4(13m) = 78m
   Manual review required.
✓  dependency-mismatch          no pipeline provided — skipping mismatch check
✓  maven                        no Maven-specific issues found
✓  pnpm                         no pnpm slice issues detected
✓  timeout-budget               no static timeouts or timing data to check

1 warning(s)
```

**Exit codes:**

| Code | Meaning |
|------|---------|
| `0` | All checks passed (or only warnings, without `--fail-on-warn`) |
| `1` | Warnings present and `--fail-on-warn` is set |
| `2` | One or more checks returned `error` |

## Built-in checks

| Check | Detects | Default severity |
|-------|---------|-----------------|
| `level-dependency-order` | Changes to which prior level a job depends on (`needs:` between levels). Estimates critical-path impact using timing data when available. | `warn` |
| `concurrency-change` | Levels that become sequential when they were concurrent, or vice versa. Reports estimated time saved or lost. | `warn` (concurrent→sequential), `ok` (sequential→concurrent) |
| `timeout-budget` | Timeouts tightened below 80% of recent p95 run time. Timeouts reduced from before when runs are near the old limit. | `warn` or `error` |
| `dependency-mismatch` | `reactor.yml` hardcoded `needs:` for level4 diverges from what `pipeline.yaml` `depends-on` declares. Requires `--pipeline`. | `error` |
| `maven` | Maven level jobs missing `-T` parallelism flag. `extra-warm-commands` present without submodule init. | `warn` |
| `pnpm` | L2 slice timing variance > 1.3× across recent runs (possible imbalance). Slice count reduced from before. | `warn` |

## Writing a check

Place a file named `healthcheck.py` in any of these locations — the orchestrator finds it automatically:

```
scripts/checks/<name>/healthcheck.py       — standalone checks
scripts/providers/<provider>/healthcheck.py — provider-specific
scripts/backends/<category>/<type>/healthcheck.py — backend-specific
```

Each `healthcheck.py` exports exactly one function:

```python
def check(ctx) -> CheckResult:
    ...
```

### CheckContext

| Field | Type | Description |
|-------|------|-------------|
| `before_yml` | `dict \| None` | Parsed `reactor.yml` before the change. `None` if the file is new. |
| `after_yml` | `dict` | Parsed `reactor.yml` after the change. |
| `pipeline` | `dict \| None` | Parsed `pipeline.yaml` if `--pipeline` was given, else `None`. |
| `timing` | `list[dict]` | Recent run timing. Each entry: `{level, duration_s, run_id}`. Empty without `--repo`. |
| `repo` | `str \| None` | GitHub repo (`org/name`) for additional API calls. |

### CheckResult

| Field | Type | Description |
|-------|------|-------------|
| `name` | `str` | Short kebab-case identifier shown in the report table. |
| `status` | `"ok" \| "warn" \| "error"` | Severity. |
| `summary` | `str` | Single line shown in the table. Keep it under 60 characters. |
| `detail` | `str \| None` | Multi-line explanation. Shown only on `warn`/`error`. |
| `impact` | `str \| None` | Optional impact estimate, e.g. `"+18m to critical path"`. |

### Severity guide

| Status | When to use |
|--------|-------------|
| `ok` | No issue, or an improvement detected. |
| `warn` | Change increases risk or cost — human review recommended. CI continues (unless `--fail-on-warn`). |
| `error` | Change is likely wrong or breaks a contract. CI fails. |

### Minimal example

```python
from hc_types import CheckResult

def check(ctx):
    if ctx.before_yml is None:
        return CheckResult(name='my-check', status='ok', summary='new file — skipping')

    before_jobs = ctx.before_yml.get('jobs', {})
    after_jobs = ctx.after_yml.get('jobs', {})

    if 'level4' in after_jobs and 'level4' not in before_jobs:
        return CheckResult(
            name='my-check',
            status='error',
            summary='monolithic level4 job restored — should be level4-concurrent/sequential',
            detail='Use the two-slot pattern: level4-concurrent (needs level2) and '
                   'level4-sequential (needs level3). See reactor.yml.',
        )

    return CheckResult(name='my-check', status='ok', summary='level4 slots look correct')
```

The orchestrator injects `scripts/checks/` into `sys.path` before loading any check, so `from hc_types import CheckResult` works from any location — no path manipulation needed.

## Discovery

The orchestrator scans these glob patterns relative to `scripts/`:

```
checks/*/healthcheck.py
providers/*/healthcheck.py
backends/*/*/healthcheck.py
```

Drop the file in the right place and it runs on the next invocation. No imports, no registration, no config changes.

If a `healthcheck.py` raises an exception at import time or during `check()`, the orchestrator catches it and reports it as an `error` result — a broken check doesn't crash the run.

## CI integration

`ci-tests.yml` runs the checker automatically on every push that modifies `reactor.yml`:

```yaml
- name: Reactor impact check
  run: |
    git diff HEAD~1 --name-only 2>/dev/null | grep -q "reactor.yml" || exit 0
    # Warnings are expected on intentional changes — only errors fail CI.
    python3 scripts/check-reactor-impact.py --base=HEAD~1
```

Warnings are informational — intentional dependency changes will always produce a warning (that is the point: make the impact visible). Only `error`-severity findings fail CI. Use `--fail-on-warn` locally when you want to gate on warnings too.
