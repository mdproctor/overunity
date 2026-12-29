# Health Check Extension Interface

Every file named `healthcheck.py` placed in one of these locations is auto-discovered and run by `scripts/check-reactor-impact.py`:

```
scripts/checks/<name>/healthcheck.py       — standalone checks
scripts/providers/<provider>/healthcheck.py — provider-specific checks
scripts/backends/<category>/<type>/healthcheck.py — backend-specific checks
```

No registration required. Drop the file and it runs.

## Contract

Each `healthcheck.py` must export exactly one function:

```python
def check(ctx) -> object:
    ...
```

### CheckContext (ctx)

| Field | Type | Description |
|-------|------|-------------|
| `before_yml` | `dict \| None` | Parsed reactor.yml before the change. `None` if the file is new. |
| `after_yml` | `dict` | Parsed reactor.yml after the change. |
| `pipeline` | `dict \| None` | Consumer's `pipeline.yaml` if `--pipeline` was given, else `None`. |
| `timing` | `list[dict]` | Recent run timing data. Each entry: `{level, duration_s, run_id}`. Empty if `--repo` not given or fetch failed. |
| `repo` | `str \| None` | GitHub repo in `org/name` form, for any additional API calls. |

### CheckResult (return value)

Return an object (or the provided `CheckResult` dataclass) with these fields:

| Field | Type | Description |
|-------|------|-------------|
| `name` | `str` | Short kebab-case identifier shown in the report table. |
| `status` | `"ok" \| "warn" \| "error"` | Severity. |
| `summary` | `str` | Single line shown in the table. |
| `detail` | `str \| None` | Multi-line detail, shown only on `warn`/`error`. |
| `impact` | `str \| None` | Optional impact estimate, e.g. `"+18m to critical path"`. |

## Example

```python
def check(ctx):
    if ctx.before_yml is None:
        return type('R', (), dict(name='my-check', status='ok',
                                  summary='new file — skipping', detail=None, impact=None))()
    # ... your logic ...
    return type('R', (), dict(name='my-check', status='warn',
                              summary='something changed',
                              detail='Longer explanation here.',
                              impact='+5m to critical path'))()
```

Or import the `CheckResult` dataclass directly — the orchestrator ensures `scripts/checks/`
is on `sys.path` for all discovered plugins regardless of their location:

```python
from hc_types import CheckResult

def check(ctx):
    return CheckResult(name='my-check', status='ok', summary='all good')
```

## Severity guide

| Status | When to use |
|--------|------------|
| `ok` | No issue, or an improvement detected. |
| `warn` | Change increases risk or cost — human review recommended. CI continues. |
| `error` | Change is likely wrong or breaks a contract. CI fails. |
