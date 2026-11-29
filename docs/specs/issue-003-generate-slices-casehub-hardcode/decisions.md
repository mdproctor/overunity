# Decisions — generate-slices.py casehub hardcode removal

## D1: Config source for artifact-group and org

**Choice:** Read from `overunity.yaml` via new `--config` flag
**Alternatives:**
- CLI args with env var fallback — unnecessary indirection for static config
- Env vars only — can't run standalone without first sourcing read-config
**Rationale:** artifact-group and org are configuration, not runtime parameters.
The script already imports PyYAML for pipeline.yaml so there's no new dependency.
Matches read-config.py's `--config` flag convention.
**Trade-offs:** Script now depends on overunity.yaml existing (mitigated: optional in dry-run mode)
**Sources:** scripts/read-config.py, docs/configuration.md, issue #3
**Exploration:** quick
**Status:** captured
