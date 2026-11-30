# Self-Healing

Overunity automatically diagnoses and repairs infrastructure failures
during builds. Only real code errors (compilation failures, test
failures) stop the build. Everything else is infrastructure — corrupt
artifacts, CDN flakiness, network blips, OOM — and gets fixed
automatically with a retry.

## Philosophy

```
Build fails
    │
    ▼
Is it a code failure? ──yes──→ FAIL immediately (human must fix)
    │
    no
    │
    ▼
Classify the infrastructure failure
    │
    ▼
Apply targeted repair (delete only what's broken)
    │
    ▼
Retry once
    │
    ▼
Still fails? ──→ FAIL (report both attempts)
```

## Two-Layer Detection

### Layer 1: Code Failures (never retry)

Code failures are detected first. If found, the build fails immediately
with no retry — a human needs to fix the code.

The detection patterns come from the build provider:

| Provider | Code failure pattern | Test failure pattern |
|----------|---------------------|---------------------|
| maven | `COMPILATION ERROR` | `Tests run:.*Failures: [1-9]` |
| npm | `error TS\|ERR!\|SyntaxError` | `FAIL\|Tests:.*failed` |
| gradle | `COMPILATION ERROR\|Compilation failed` | `FAILED\|There were failing tests` |
| rust | `error\[E` | `test result: FAILED\|failures:` |
| dotnet | `Build FAILED\|error CS\|error FS` | `Failed!\|Test Run Failed` |

The orchestration layer reads these from `$PROVIDER_CODE_FAILURE_PATTERNS`
and `$PROVIDER_TEST_FAILURE_PATTERNS`, set during the "Resolve provider"
step.

**Special case:** Corrupt dependency artifacts (ZipException) can cause
compilation errors that look like code failures. The self-healing
framework checks for ZIP-related errors *before* the code failure check,
so corrupt JARs are correctly classified as infrastructure.

### Layer 2: Infrastructure Failures (diagnose, repair, retry)

If no code failure is detected, the error is infrastructure. The
framework diagnoses the specific class and applies a targeted repair.

## Universal Healing Rules

These rules apply to all build providers. They're implemented in
`scripts/run-with-progress.sh`:

### Corrupt Archives

**Cause:** Artifact transfer between GitHub Actions jobs truncates
files (upload-artifact/download-artifact race, or network interruption).

**Detect:**
```
Unexpected end of ZLIB input stream
invalid LOC header
zip END header not found
error reading /path/to/file.jar
```

**Repair:** Delete the specific corrupt file from the cache.

**Retry:** Build tool re-downloads the clean copy from the warm cache
or remote repository.

### CDN Resolution Failures

**Cause:** Package registry CDN returns 404/503 for artifacts that
exist. Build tools cache the failure and won't retry.

**Detect:**
```
Could not find artifact
could not be resolved
Plugin not found in any plugin repository
Non-resolvable
```

**Repair:** Delete all `.lastUpdated` marker files from the cache.

**Retry:** Build tool re-checks all repositories.

### Network / Runner Failures

**Cause:** GitHub Actions runner loses network, DNS fails, or runner
is preempted mid-build.

**Detect:**
```
Connection reset / Connection refused
UnknownHostException / SocketTimeoutException
NoRouteToHostException / EOFException
```

**Repair:** Clear cached connection error markers.

**Retry:** Network is usually back within seconds.

### Out of Memory

**Cause:** Large builds exhaust JVM heap or system memory.

**Detect:**
```
OutOfMemoryError / GC overhead limit
Java heap space / Cannot allocate memory
```

**Repair:** Delete build output directories to free disk (which relieves swap).

**Retry:** Second attempt has more free memory.

### Disk Space

**Cause:** Artifact cache + build output fills the runner disk.

**Detect:**
```
No space left on device
Disk quota exceeded
```

**Repair:** Purge build output directories and temp files.

### Lock Contention

**Cause:** Parallel builds or stale processes leave lock files.

**Detect:**
```
OverlappingFileLockException
Could not acquire lock
locked by another process
```

**Repair:** Delete lock files from the cache directory.

## Provider-Specific Healing

Providers contribute healing rules via the optional `provider_heal()`
function. The orchestration layer calls it after universal healing
classification:

```bash
if type -t provider_heal >/dev/null 2>&1; then
    EXTRA=$(provider_heal "$HEAL_CLASSES" "$LOGFILE" "$CACHE_PATH" "$ARTIFACT_GROUP")
fi
```

`provider_heal` receives the universal heal classes and the build log,
and returns extra classes on stdout. Diagnostic messages go to stderr.

### Maven: Corrupt Jandex Indexes

**Cause:** Parallel Maven builds (`-T 1C`) can write partial Jandex
index files. Quarkus reads the truncated index and fails.

**Detect:** `Corrupt Jandex` or `IllegalArgumentException.*jandex`

**Repair:** Delete all `jandex.idx` files from the artifact cache.

Handled by `scripts/providers/maven/provider.sh:provider_heal()`.

## Self-Healing Resume

When a build fails despite self-healing, `auto-retry.sh` dispatches a
resume build. The resume level is determined by error analysis:

### Standard Resume

The build resumes from the level that failed. Earlier levels are skipped
(their artifacts are in the cache).

### Upstream Source Resume (Maven provider)

`heal_resume.py` (in `scripts/providers/maven/`) maps Java class-loading
errors to their source repo:

```
ClassNotFoundException: io.myorg.engine.SomeClass
    → maps to "engine" repo
    → finds engine at L3 in pipeline.yaml
    → resumes from L3 (not L5 where the error appeared)
```

The package-to-repo mapping is derived from the artifact group and
pipeline repos. For `artifact-group: io/myorg` with repos
`[engine, work, platform]`, it generates:

```
io.myorg.engine.  → engine
io.myorg.work.    → work
io.myorg.platform. → platform
```

This catches cascading failures: repo A fails to build, but repo B
(which depends on A) reports the error. Without upstream detection,
the retry rebuilds from B's level — which fails again because A is
still broken.

## Auto-Retry

`auto-retry.sh` runs in the finalize job when `build_ok=false` and
`retry_count < 2`. It:

1. Determines which level failed from job results
2. Optionally runs `heal_resume.py` for upstream detection
3. Dispatches a new workflow run with `resume_from` set

Maximum 2 retries per build. The retry count is passed through to
prevent infinite loops.

## Adding Healing Rules

**Universal rules:** edit `scripts/run-with-progress.sh`:

1. Add a grep pattern to the infrastructure detection section
2. Add the targeted repair (delete only what's broken)
3. Document it in the self-healing registry comment at the top of the file

**Provider-specific rules:** implement `provider_heal()` in your
provider's `provider.sh`. The function receives the universal heal
classes and the build log, and returns extra heal classes on stdout.
See `scripts/providers/INTERFACE.md` for the contract.
