# Self-healing builds

Overunity distinguishes code failures from infrastructure failures and
handles each differently.

**Code failure** (compilation error, test failure) → build fails
immediately. A human must fix the code.

**Infrastructure failure** (corrupt artifact, CDN timeout, network
blip, OOM) → overunity classifies the failure, applies a targeted
repair, and retries once. If the retry also fails, the build fails
and reports both attempts.

## What gets repaired automatically

| Failure class | What overunity does |
|---------------|---------------------|
| Corrupt JAR / ZIP | Deletes the corrupt artifact, re-downloads |
| CDN resolution failure | Waits, retries with backoff |
| Corrupt Jandex index | Deletes index, lets it regenerate |
| Network timeout | Retries the build step |
| Out of memory | Adjusts heap flags, retries |
| Disk full | Cleans workspace, retries |
| Lock contention | Waits for lock release, retries |

## What you see

When healing fires, the build log includes a repair notice:

```
[HEAL] classified: corrupt_jar — deleting and retrying
[HEAL] repair succeeded — continuing build
```

If healing fails, the log shows both the original and retry errors.

## Resume after failure

If a build fails (even after healing), the next push resumes from the
failed level — skipping levels that already passed. Up to 2 automatic
retries are dispatched before requiring a manual push.

## Full reference

See [../reference/self-healing.md](../reference/self-healing.md) for
detection patterns, repair class definitions, and healing telemetry.
