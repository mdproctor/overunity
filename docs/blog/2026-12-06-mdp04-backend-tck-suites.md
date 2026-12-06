---
layout: post
title: "Testing the Contract: TCK Suites for Every Backend"
date: 2026-12-06
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [testing, backends, conformance, interface-contract]
---

# Testing the Contract: TCK Suites for Every Backend

Overunity has six backend types — storage, dashboard, events, publish, cache, counter — each with an INTERFACE.md contract and multiple implementations. The contracts are well-specified: function signatures, argument types, JSON return schemas. But nothing validated that implementations actually conform. A new backend could ship missing a function, or return JSON with the wrong shape, and the first signal would be a runtime failure in someone's CI pipeline.

The gap isn't theoretical. I found it while reviewing the existing test coverage in `test-ci-scripts.py`. There are backend tests — they source `none` and `turso`, call functions, check outputs. But they're per-implementation spot checks, not systematic conformance validation. No test says "every storage backend must export these five functions and return these shapes."

## What a TCK does

A Technology Compatibility Kit validates that an implementation satisfies an interface contract. For overunity's backends, that breaks into three levels:

![TCK conformance levels](images/tck-levels.svg)

**Level 1 — Existence.** The backend sources without error. Every required function is declared. This catches the most basic failure: someone creates `backends/storage/sqlite/backend.sh` and forgets `storage_query_health_score`.

**Level 2 — Shape.** Query functions return valid JSON matching the expected structure. Correct top-level type (array vs object), required keys present, value types correct. This runs against every backend, including those without infrastructure — `turso` with no URL set returns empty arrays, same as `none`, and both must match the schema.

**Level 3 — Semantics.** Write known data, then verify queries return it. This only runs when infrastructure is reachable. For most local runs, it's skipped — but when you happen to have a Turso Worker running, the TCK validates the full round-trip.

## The design question that mattered

The initial design had a bash runner per backend type, piping JSON protocol messages to Python for validation. A decision review caught the problem: `subprocess.run()` already gives you exit code, stdout, and stderr natively. The bash runner was re-inventing what Python's stdlib provides, and introducing a stdout collision between the protocol envelope and the function's own JSON output.

We dropped the runner layer entirely. Each test calls backend functions directly:

```python
result = run_bash(f'source {backend} && storage_query_builds "2026-01-01" 50')
data = assert_json_array(result.stdout)
for item in data:
    assert_keys(item, BUILDS_SCHEMA)
```

Python orchestrates. Bash sources and calls. Each layer does what it's good at.

## What the TCK found

The `none` backends and the gracefully-degrading backends (turso, cloudflare, upstash) all conform cleanly. But the TCK revealed that two cloudflare dashboard functions — `dashboard_write_phase` and `dashboard_write_phases` — don't gracefully degrade when `CI_DASHBOARD_URL` is empty. The curl's non-zero exit code propagates because there's no `|| true` or temp-file cleanup line to mask it. Not a bug in production (you wouldn't run cloudflare without a URL), but a conformance gap: the other cloudflare functions handle missing URL gracefully, these two don't.

Similarly, `github-pages` dashboard can't run any operations without git infrastructure — even reads call `_ensure_workdir`, which tries to `git clone`. The TCK skips level 2 entirely for it, which is the correct behaviour but makes the gap visible.

## Coverage

Six backend types. Sixteen implementations. Around 110 test cases. The TCK runs in CI alongside the existing test suite — level 1 and 2 always, level 3 when secrets are configured. Two backends get level 3 locally without any infrastructure: `github-artifacts` (file-based events, round-trips to `/tmp`) and `r2-mirror` (Google's Maven Central mirror is always reachable).

Adding a new backend now has a conformance gate: source the backend, run its type's TCK, see which functions are missing or returning the wrong shape. The contract in INTERFACE.md is no longer documentation — it's enforced.
