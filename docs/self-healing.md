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

## Artifact Validation

Artifact integrity follows defense-in-depth. On the hot path, only
cheap checks run:

- **verify-artifacts.sh** — per-dependency magic byte check (~1s)
- **validate-cache.sh** — manifest-aware magic byte scan (skips
  already-validated JARs)

Full CRC validation (`provider_validate_artifacts`) is opt-in via
`OVERUNITY_DEEP_VALIDATE=true` for active infrastructure triage. It
reads every byte of every JAR — expensive on large caches.

If a corrupt JAR passes the magic byte checks, Maven hits it at build
time and the self-healing rules below catch and repair it automatically.

## Universal Healing Rules

These rules apply to all build providers. They are defined declaratively
in `universal_healing_rules()` in `scripts/run-with-progress.sh`
(see [Declarative Healing Rules](#declarative-healing-rules) below):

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

### TLS / Certificate

**Cause:** Expired or unreachable certificate authority, stale CA bundle.

**Detect:**
```
PKIX path
SSLHandshakeException
SSLException
certificate verify failed
unable to find valid certification
```

**Repair:** Clear cached SSL sessions (keytool if available).

### Rate Limiting

**Cause:** Maven Central, npm registry, or other dependency source
returns HTTP 429.

**Detect:**
```
status code: 429
Too Many Requests
rate limit exceeded
```

**Repair:** Clear resolution cache so the build tool retries.

### GitHub API Throttling

**Cause:** Too many GitHub API calls from the workflow.

**Detect:**
```
API rate limit exceeded
GraphQL rate limit
```

**Repair:** None -- retry only.

### Docker / Container

**Cause:** Docker daemon issues, stale containers, image pull failures.

**Detect:**
```
docker: Error
OCI runtime
Cannot connect to the Docker daemon
error pulling image
```

**Repair:** Prune stopped containers and dangling images.

### Runner Preemption

**Cause:** GitHub Actions runner receives a shutdown signal mid-build.

**Detect:**
```
The runner has received a shutdown signal
Runner is shutting down
```

**Repair:** None -- detected and logged for telemetry only. GitHub
re-queues automatically.

### Git Corruption

**Cause:** Partial checkout, interrupted clone, or corrupted pack files.

**Detect:**
```
fatal: bad object
index file corrupt
broken link from
unable to read tree
```

**Repair:** Delete `.git/index`, re-run `git checkout`.

## Declarative Healing Rules

Self-healing rules are declarative -- each rule is a line with four
tab-separated fields:

```
class<TAB>pattern<TAB>remedy<TAB>description
```

- **class**: error classification (e.g., `corrupt_jar`, `network`)
- **pattern**: extended grep pattern to match in build output (empty = class-reactive)
- **remedy**: shell function name to call for repair (empty = detect-only)
- **description**: human-readable description

**Universal rules** are defined in `universal_healing_rules()` in
`run-with-progress.sh`. **Provider-specific rules** are defined in
`provider_healing_rules()` in the provider's `provider.sh`.

### Two-Phase Evaluation

The healing engine uses a two-phase evaluation loop:

1. **Pattern matching**: scan all rules, match patterns against the
   build log, accumulate activated classes
2. **Remedy collection**: sweep all rules for class-reactive remedies
   (rules with empty patterns that contribute repair functions when
   their class is activated), execute each unique remedy once

This allows provider-specific rules to contribute additional remedies
when a universal rule activates their class. For example, the Maven
provider adds a class-reactive rule for `cdn_resolution` that clears
`.lastUpdated` marker files -- this fires whenever the universal
`cdn_resolution` pattern matches.

### Provider Healing Rules

Providers contribute rules via the optional `provider_healing_rules()`
function. Each line follows the same tab-separated format.

```bash
# Example: Maven provider adds Jandex corruption detection
provider_healing_rules() {
  printf 'corrupt_jandex\tCorrupt Jandex|IllegalArgumentException.*jandex\tdelete_jandex_indexes\tDelete corrupt Jandex index files\n'
  printf 'cdn_resolution\t\tclear_last_updated\tClear .lastUpdated markers (class-reactive)\n'
}
```

Empty pattern = class-reactive rule. It contributes its remedy whenever
the class is activated by another rule (universal or provider).

## Heal Telemetry

Every healing attempt emits structured log markers for downstream
analytics:

- `[HEAL_EVENT]` -- per-class record with error class, pattern matched,
  remedy function, detection/repair timing
- `[HEAL_ATTEMPT]` -- retry outcome record with classes and result

These markers are parsed by `assemble-storage-payload.py` and stored
via the storage backend. The dashboard's self-healing effectiveness
panel displays success rates per error class.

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

**Universal rules:** Add a new entry to `universal_healing_rules()` in
`scripts/run-with-progress.sh`:

```bash
printf 'my_class\tmy_pattern\tmy_remedy_fn\tDescription of the rule\n'
```

Then define the remedy function in the same file with signature
`my_remedy_fn logfile cache_path artifact_group`.

**Provider-specific rules:** Implement `provider_healing_rules()` in
your provider's `provider.sh`. Return tab-separated rule lines on
stdout. See `scripts/providers/INTERFACE.md` for the contract.

## Stale Exclusion Detection

Module exclusions in `extra-args` (e.g. `-pl !goal-adapter`) can go stale
when modules are removed from a repo. `build-level.sh` automatically
strips exclusions for modules that no longer exist:

```
::notice::Stripped stale exclusion: goal-adapter (module no longer exists)
```

This prevents exclusions from masking real issues — if the module was
removed, the exclusion is silently dropped.

## Complete Healing Rule Reference

### Universal (all providers)

| Class | Detect pattern | Remedy | Description |
|-------|---------------|--------|-------------|
| `corrupt_jar` | `Unexpected end of ZLIB`, `invalid LOC header`, `zip END header not found` | Delete corrupt JAR | Artifact transfer truncation |
| `cdn_resolution` | `Could not find artifact`, `could not be resolved`, `Plugin not found` | Clear `.lastUpdated` markers | CDN 404/503 cached as permanent failure |
| `network` | `Connection reset`, `Connection refused`, `SocketTimeoutException` | Clear resolution cache | Transient network failures |
| `oom` | `OutOfMemoryError`, `Java heap space`, `GC overhead limit` | Purge target dirs | Free memory for retry |
| `disk_full` | `No space left on device`, `Disk quota exceeded` | Purge target + temp | Free disk space |
| `lock_contention` | `OverlappingFileLockException`, `Could not acquire lock` | Delete lock files | Stale locks from prior builds |
| `tls_certificate` | `PKIX path`, `SSLHandshakeException`, `certificate verify failed` | Clear SSL sessions | Stale certificate cache |
| `rate_limited` | `status code: 429`, `Too Many Requests` | Clear resolution cache | CDN rate limiting |
| `docker_failure` | `docker: Error`, `Cannot connect to the Docker daemon` | Prune containers | Stale Docker state |
| `git_corruption` | `fatal: bad object`, `index file corrupt` | Reset git index | Corrupted git state |
| `runner_preemption` | `Runner is shutting down` | (detect only) | GitHub runner preempted |
| `github_api_throttle` | `API rate limit exceeded` | (detect only) | GitHub API rate limit |

### Maven provider

| Class | Detect pattern | Remedy | Description |
|-------|---------------|--------|-------------|
| `lock_contention` | (class-reactive) | Delete Maven lock files | `.lock` files in `.m2` |
| `corrupt_jandex` | `Corrupt Jandex`, `IllegalArgumentException.*jandex` | Purge Jandex indexes | Corrupt build-time indexes |
