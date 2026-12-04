# Provider Healing Hooks — Declarative Rule Engine

**Issue:** #17 — Provider-specific healing hooks — provider_healing_rules()
**Date:** 2026-12-04
**Status:** Design

## Problem

The 12 infrastructure healing rules in `run-with-progress.sh` are hardcoded
if/grep blocks (~200 lines). Provider-specific healing (`provider_heal()`) is
a monolithic callback that mixes detection and repair. Adding a new healing
rule requires editing orchestration code. Provider authors can't declare rules
without understanding `run_with_healing()` internals.

## Goals

1. All healing rules (universal + provider) become declarative
2. One evaluation loop replaces 12 if/grep blocks and `provider_heal()`
3. Provider authors add rules by implementing `provider_healing_rules()`
4. Telemetry case-statement lookups are replaced by direct field access
5. `heal_resume.py` stays separate (resume-level selection, not detect/repair)

## Rule Format

Tab-delimited, four fields per line to stdout:

```
class<TAB>pattern<TAB>remedy<TAB>description
```

- **class** — heal class name for telemetry (e.g. `corrupt_jar`)
- **pattern** — extended grep pattern. Empty = class-reactive rule
- **remedy** — shell function name. Empty = detect-only (no repair, just retry)
- **description** — human-readable, for logging

Tab delimiter chosen over pipe because grep alternation patterns contain
literal pipes (e.g. `Connection reset|Connection refused`). Tab is unambiguous
and matches the existing `provider_module_graph()` convention.

## Architecture

### Pre-classification (stays procedural)

Five checks determine WHETHER healing happens. They remain as imperative
control flow because they have ordering dependencies:

1. **ZipException masquerade** — corrupt JAR causes "cannot access" compilation
   errors. Must suppress code_failure classification before it triggers.
2. **Code failure** — real compilation errors → fail immediately
3. **Test failure** — real test failures → fail immediately
4. **Stale cache** (test-only mode) — cache miss → fail immediately
5. **Timeout** — exceeded time limit → fail immediately

### Declarative healing (new)

After pre-classification passes, the two-phase evaluation loop runs:

**Phase 1 — Pattern matching:**
For each rule in `universal_healing_rules()` + `provider_healing_rules()`:
if `pattern` is non-empty and `grep -qE "$pattern" "$LOGFILE"` matches,
add `class` to matched_classes (deduplicated).

**Phase 2 — Class-reactive remedy collection:**
For each class in matched_classes, scan ALL rules (universal + provider)
where `rule.class == class`. Collect all non-empty remedies (deduplicated
by function name).

**Execute remedies:**
Each remedy function runs once, in accumulation order (universal before
provider), with signature: `remedy_fn "$LOGFILE" "$CACHE_PATH" "$ARTIFACT_GROUP"`.

**Telemetry:**
`emit_heal_events()` reads from matched rules' fields directly. The three
case-statement helpers (`heal_remedy()`, `heal_pattern()`, `heal_has_repair()`)
are removed.

### Why two phases

The current architecture has a deliberate cross-layer pattern: universal rules
detect infrastructure classes, then provider code contributes remedies for
those classes. Example: universal rules detect `cdn_resolution`, Maven
contributes `.lastUpdated` cleanup. The two-phase approach preserves this
without pattern duplication or new syntax.

## Universal Rules

`universal_healing_rules()` in `run-with-progress.sh`:

```
corrupt_jar	Unexpected end of ZLIB|error reading.*\.jar|invalid LOC header|zip END header not found	delete_corrupt_jars	Purge damaged JAR artifacts
cdn_resolution	Could not find artifact|could not be resolved|Plugin not found|Non-resolvable	clear_resolution_cache	Clear cached resolution failures
network	Connection reset|Connection refused|UnknownHostException|SocketTimeoutException|NoRouteToHostException|EOFException.*HTTP	clear_resolution_cache	Clear cached resolution failures
oom	OutOfMemoryError|GC overhead limit|Java heap space|Cannot allocate memory	purge_target_dirs	Clear target dirs to free memory
disk_full	No space left on device|Disk quota exceeded	purge_target_and_temp	Purge target dirs and temp files
lock_contention	OverlappingFileLockException|Could not acquire lock|locked by another process	delete_lock_files	Delete stale lock files
tls_certificate	PKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification	clear_ssl_sessions	Clear cached SSL sessions
rate_limited	status code: 429|Too Many Requests|rate limit exceeded		Detect rate limiting (no universal repair)
github_api_throttle	API rate limit exceeded|GraphQL rate limit		Detect GitHub API throttle (no universal repair)
docker_failure	docker: Error|OCI runtime|Cannot connect to the Docker daemon|error pulling image	prune_docker	Prune containers and images
runner_preemption	The runner has received a shutdown signal|Runner is shutting down		Detect runner preemption (no repair)
git_corruption	fatal: bad object|index file corrupt|broken link from|unable to read tree	reset_git_index	Reset git index and checkout
```

Each universal remedy function extracts its current inline repair logic into
a named function with `(logfile cache_path artifact_group)` signature.

## Provider Interface Changes

### Removed

`provider_heal(classes logfile cache_path artifact_group)` — replaced entirely.

### Added

```bash
provider_healing_rules() {
    # Returns provider-specific healing rules, one per line
    # Format: class<TAB>pattern<TAB>remedy<TAB>description
    # Empty pattern = class-reactive (contributes remedy when class activated)
    # Empty remedy = detect-only
    printf 'corrupt_jandex\tCorrupt Jandex|IllegalArgumentException.*jandex\tpurge_jandex\tPurge corrupt Jandex indexes\n'
}
```

Optional. If not implemented, the evaluation loop runs universal rules only.

### Maven Provider Migration

Replace `provider_heal()` with `provider_healing_rules()` and named remedy
functions:

```bash
provider_healing_rules() {
    printf 'cdn_resolution\t\tclear_maven_resolution_cache\tClear Maven .lastUpdated markers on CDN failure\n'
    printf 'network\t\tclear_maven_resolution_cache\tClear Maven .lastUpdated markers on network failure\n'
    printf 'rate_limited\t\tclear_maven_resolution_cache\tClear Maven .lastUpdated markers on rate limit\n'
    printf 'tls_certificate\t\tclear_maven_resolution_cache\tClear Maven .lastUpdated markers on TLS failure\n'
    printf 'lock_contention\t\tdelete_maven_lock_files\tClear Maven lock files\n'
    printf 'corrupt_jandex\tCorrupt Jandex|IllegalArgumentException.*jandex\tpurge_jandex\tPurge corrupt Jandex indexes\n'
}

clear_maven_resolution_cache() {
    local logfile="$1" cache_path="$2" artifact_group="$3"
    find "$cache_path" -name "*.lastUpdated" -delete 2>/dev/null || true
}

delete_maven_lock_files() {
    local logfile="$1" cache_path="$2" artifact_group="$3"
    find "$cache_path" -name "*.lock" -delete 2>/dev/null || true
}

purge_jandex() {
    local logfile="$1" cache_path="$2" artifact_group="$3"
    if [ -n "$artifact_group" ]; then
        find "$cache_path/$artifact_group" -name "jandex.idx" -delete 2>/dev/null || true
    else
        find "$cache_path" -name "jandex.idx" -delete 2>/dev/null || true
    fi
}
```

The first four rules are class-reactive — they contribute their remedy when
universal rules detect the respective class.

### Other Providers

npm, gradle, rust, dotnet, custom don't implement `provider_heal()` today.
No migration needed. They can add `provider_healing_rules()` as provider-
specific failure patterns are discovered.

## Telemetry Migration

The three case-statement helpers are replaced by direct field access:

| Old | New |
|-----|-----|
| `heal_remedy(class)` | Remedy field of the matched rule |
| `heal_pattern(class, logfile)` | Pattern field of the activating rule |
| `heal_has_repair(class)` | Whether any rule for the class has non-empty remedy |

Remedy names must remain stable for backward compatibility with stored
telemetry data (issue #13 schema).

`emit_heal_events()` iterates over matched rules and reads fields directly
instead of calling case-statement helpers.

## Testing

### New tests

| Test | Validates |
|------|-----------|
| `test_universal_healing_rules_format` | Each line has exactly 4 tab-separated fields |
| `test_universal_healing_rules_coverage` | All 12 heal classes appear |
| `test_provider_healing_rules_format` | Maven output has valid 4-field format |
| `test_class_reactive_rules_have_empty_pattern` | Class-reactive rules have non-empty remedy |
| `test_detect_only_rules_have_empty_remedy` | runner_preemption, github_api_throttle have empty remedy |
| `test_remedy_function_exists` | Every remedy name resolves to a defined function |
| `test_evaluation_loop_pattern_matching` | Correct classes accumulated from fake logfile |
| `test_evaluation_loop_class_reactive` | Provider reactive rule contributes remedy on universal match |
| `test_telemetry_output_unchanged` | HEAL/HEAL_EVENT/HEAL_ATTEMPT markers match existing format |
| `test_remedy_names_match_telemetry_schema` | Names match existing heal_remedy() values |

### Existing tests

All 65+ tests in `test-ci-scripts.py` must pass unchanged. The refactor
changes internals, not behavior.

### Edge cases

- Provider without `provider_healing_rules()` — only universal rules run
- Multiple rules with same class — remedies deduplicated by function name
- Undefined remedy function — test catches it; runtime logs warning and skips

## Out of Scope

- `heal_resume.py` — stays separate (resume-level selection, not detect/repair)
- Pre-classification checks — stay as procedural control flow
- New healing rules for npm/gradle/rust/dotnet — added as discovered, not in this issue

## References

- scripts/run-with-progress.sh — current healing implementation
- scripts/providers/INTERFACE.md — provider function contracts
- scripts/providers/maven/provider.sh:provider_heal() — existing Maven healing
- scripts/providers/maven/heal_resume.py — resume-level selection (stays separate)
- Issue #12 — Failure taxonomy (closed, was blocker)
- Issue #13 — Healing telemetry (remedy name stability constraint)
