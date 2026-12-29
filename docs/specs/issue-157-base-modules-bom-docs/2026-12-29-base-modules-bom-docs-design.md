# Design: base-modules BOM documentation and tooling

**Issue:** mdproctor/overunity#157
**Branch:** issue-157-base-modules-bom-docs
**Date:** 2026-12-29

## Problem

Maven parallel builds (`-T 1C`) have a BOM initialization race: when a module's POM imports another BOM via `<dependencyManagement><scope>import</scope>`, Maven reads all reactor POMs concurrently at startup. If BOM A is imported by BOM B, and both are in the reactor, they may initialize concurrently — B fails to read A's POM because A isn't installed to `~/.m2` yet.

This causes silent module failures, self-heal retries, and downstream levels missing artifacts. Diagnosing it took 24+ hours on the KIE pipeline.

The fix already exists: `base-modules` builds BOM/parent POMs sequentially in the warm-cache job before any parallel level starts. But this mechanism is underdocumented and the setup wizard doesn't detect BOM candidates.

## Scope

Three changes:
1. **Documentation** — explain the BOM race and the `base-modules` solution in the right places
2. **Wizard BOM detection** — auto-detect BOM/parent module candidates from Maven repos and pre-fill `base-modules`
3. **provider_check_base_cached** — tighten the cache verification to look for pom-only artifacts (BOM POMs) rather than any POM

Item 4 from the issue (KIE fix) is a cross-repo change and requires separate permission.

---

## Item 1: Documentation

### `docs/reference/configuration.md`

Replace the existing 2-line `base-modules` comment with a fuller explanation:

```yaml
  # Base modules — built sequentially in the warm-cache job BEFORE any parallel level
  # builds start. All base module artifacts land in ~/.m2 before the first -T 1C run.
  #
  # Maven BOM rule: Any module with <packaging>pom</packaging> that other modules import
  # via <dependencyManagement><scope>import</scope> or reference as <parent> MUST be
  # listed here.
  #
  # Why: Maven reads all reactor POMs concurrently during parallel init. If BOM A is
  # imported by BOM B, B can fail to resolve A's POM because A isn't in ~/.m2 yet.
  # base-modules eliminates this race entirely — no -fae, no self-heal retries needed.
  #
  # Symptom when missing: "Could not find artifact", "Could not resolve" on startup,
  # or downstream levels missing artifacts from modules that should have been built.
  base-modules:
    - bom/core-bom      # pom-packaging BOMs with <dependencyManagement>
    - platform-parent   # <parent> POMs used across modules
```

Add a prose section `## Maven BOM and the initialization race` before the Complete Example section, covering:
- What the race is (concurrent POM init, BOM import order dependency)
- Why `base-modules` solves it (sequential warm-cache install before any parallel job)
- How to identify BOM/parent modules: (a) `<packaging>pom</packaging>` with `<dependencyManagement>` = BOM; (b) `<packaging>pom</packaging>` referenced as `<parent>` by other modules = parent POM
- Example: minimal `base-modules` config for a BOM-heavy project

### `docs/getting-started.md`

Add a callout in the "Common starting configs" subsection, directly after the Maven with pipeline example (the one with `base-modules: [parent]`):

```markdown
> **Maven BOM note:** If your project uses BOM POMs (`<dependencyManagement><scope>import</scope>`)
> or shared parent POMs, add them to `base-modules`. Without this, parallel builds can hit a
> POM initialization race causing mysterious "Could not resolve" failures at startup.
> See the [configuration reference](reference/configuration.md#maven-bom-and-the-initialization-race).
```

### `docs/reference/pipeline-format.md`

At line 183 (SNAPSHOT BOM imports paragraph), add:

> If your BOM POMs are listed in `base-modules`, this race doesn't occur — no workarounds (`-fae`, aggregator XML) are needed.

---

## Item 2: Wizard BOM detection

### Detection approach — structural XML parsing

Maven POMs declare a default namespace: `xmlns="http://maven.apache.org/POM/4.0.0"`. CSS selectors (`querySelectorAll`, `querySelector`) do not match namespaced elements in `DOMParser` output — they silently return empty NodeLists. All POM traversal must use `getElementsByTagName` (namespace-agnostic) instead.

The existing Python scripts (`detect-cross-level-deps.py`, `check-cycles.py`) use `POM_NS = {'m': 'http://maven.apache.org/POM/4.0.0'}` for the same reason. The TypeScript equivalent is `getElementsByTagName`.

A module must be in `base-modules` if it matches either criterion:
1. **BOM:** `<packaging>pom</packaging>` AND has `<dependencyManagement>` section
2. **Parent POM:** `<packaging>pom</packaging>` AND has no `<modules>` section (leaf pom, not aggregator)

The second criterion catches parent POMs that only provide plugin management and properties — they never have `<dependencyManagement>` but must still be installed before parallel builds start.

Additional note on `DOMParser` error handling: `parseFromString('text/xml')` does NOT throw on malformed XML. It returns a document containing a `<parsererror>` element. The safe check is `doc.getElementsByTagName('parsererror').length > 0`.

### Detection flow

1. During `scanRepos()`, after org scanning and dependency detection, call `scanner.detectBomModules(this.scannedRepos)` using the already-created `OrgScanner` instance
2. Store detected candidates in `@state() private bomCandidates: string[] = []`
3. In `applyScannedRepos()` (synchronous), merge detected candidates with existing `base-modules` entries
4. For each selected Maven repo: fetch root `pom.xml`, parse `<modules>` with `getElementsByTagName`, fetch each module's `pom.xml` (capped at 50 per repo), check structural criteria
5. Prefix each path with the repo name for multi-repo context: `${repo.name}/${modPath}`

Only direct children of the root POM are scanned. Nested BOMs must appear as explicit root-level `<module>` entries.

### Code changes

**New file `wizard/src/wizard/pom-utils.ts`** — POM parsing utilities (not in `auto-suggest.ts`, which is for topology analysis):

```typescript
function parsePom(content: string): Document | null {
  const doc = new DOMParser().parseFromString(content, 'text/xml');
  if (doc.getElementsByTagName('parsererror').length > 0) return null;
  return doc;
}

export function getRootModulePaths(pomContent: string): string[] {
  const doc = parsePom(pomContent);
  if (!doc) return [];
  return Array.from(doc.getElementsByTagName('module'))
    .map(m => m.textContent?.trim() ?? '').filter(Boolean);
}

export function isBomOrParentModule(pomContent: string): boolean {
  const doc = parsePom(pomContent);
  if (!doc) return false;
  const packaging = doc.getElementsByTagName('packaging')[0]?.textContent?.trim();
  if (packaging !== 'pom') return false;
  const hasDependencyManagement = doc.getElementsByTagName('dependencyManagement').length > 0;
  const hasModules = doc.getElementsByTagName('modules').length > 0;
  // BOM (has dependencyManagement) OR parent POM (no child modules — not an aggregator)
  return hasDependencyManagement || !hasModules;
}
```

**`wizard/src/github/org-scanner.ts`** — add new method (no changes to existing interface). Imports `getRootModulePaths` and `isBomOrParentModule` from `pom-utils.ts`:

```typescript
async detectBomModules(repos: ScannedRepo[]): Promise<string[]> {
  const BOM_MODULE_CAP = 50;
  const allCandidates: string[] = [];
  for (const repo of repos.filter(r => r.selected && r.provider === 'maven')) {
    try {
      const [owner] = repo.fullName.split('/');
      const rootPom = await this.client.getFileContent(owner, repo.name, 'pom.xml');
      if (!rootPom) continue;
      const modulePaths = getRootModulePaths(rootPom).slice(0, BOM_MODULE_CAP);
      for (const modPath of modulePaths) {
        try {
          const modPom = await this.client.getFileContent(owner, repo.name, `${modPath}/pom.xml`);
          if (modPom && isBomOrParentModule(modPom)) {
            allCandidates.push(`${repo.name}/${modPath}`);
          }
        } catch {
          // skip individual module fetch failures (rate limit, 404)
        }
      }
    } catch {
      // skip entire repo on error — do not abort detection for other repos
    }
  }
  return allCandidates;
}
```

Return type is `string[]` (flat list with repo-prefixed paths) rather than `Map<string, string[]>` — simpler to merge at the call site and matches the flat `base-modules` list format in `overunity.yaml`.

**`wizard/src/wizard/setup-wizard.ts`** — changes:

Add state field:
```typescript
@state() private bomCandidates: string[] = [];
```

Inside `scanRepos()`, after `scanDependencies` completes, run BOM detection using the same `scanner` instance:
```typescript
private async scanRepos() {
  if (!this.client) return;
  this.scanning = true;
  try {
    const scanner = new OrgScanner(this.client);
    this.scannedRepos = await scanner.scanOrg(this.orgName);
    this.depEdges = await scanner.scanDependencies(this.scannedRepos.filter(r => r.selected));
    this.bomCandidates = await scanner.detectBomModules(this.scannedRepos);
  } catch (err) {
    this.scannedRepos = [];
  }
  this.scanning = false;
}
```

`applyScannedRepos()` stays synchronous — uses pre-computed `this.bomCandidates`:
```typescript
private applyScannedRepos() {
  const selected = this.scannedRepos.filter(r => r.selected);
  this.repos = selected.map(r => createRepoEntry({ name: r.name, provider: r.provider }));
  this.topology = { ...this.topology, repos: this.repos, org: this.orgName, name: this.orgName };
  const levels = autoSuggest(this.repos, this.depEdges);
  this.topology = { ...this.topology, levels };
  if (this.bomCandidates.length > 0) {
    const existing = this.topology.buildConfig['base-modules'] ?? [];
    const merged = [...new Set([...existing, ...this.bomCandidates])];
    this.topology = {
      ...this.topology,
      buildConfig: { ...this.topology.buildConfig, 'base-modules': merged },
    };
  }
}
```

In `renderConfigSubStep('build')`, show hint when BOM candidates were detected:
```typescript
${this.bomCandidates.length > 0 ? html`
  <div class="hint" style="color: var(--yellow);">
    ${this.bomCandidates.length} BOM/parent module(s) detected and added to base-modules.
    Review the list below before continuing.
  </div>
` : nothing}
```

### Tests

Add unit tests in `wizard/src/topology/auto-suggest.test.ts` (new describe block for `pom-utils`) covering:
- `getRootModulePaths`: namespaced Maven POM with `<modules>` → returns paths
- `getRootModulePaths`: POM with no `<modules>` → `[]`
- `getRootModulePaths`: malformed XML → `[]` (parsererror check)
- `isBomOrParentModule`: `<packaging>pom</packaging>` + `<dependencyManagement>` → true (BOM)
- `isBomOrParentModule`: `<packaging>pom</packaging>` + no `<modules>` + no `<dependencyManagement>` → true (parent POM)
- `isBomOrParentModule`: `<packaging>pom</packaging>` + `<modules>` + no `<dependencyManagement>` → false (aggregator)
- `isBomOrParentModule`: absent `<packaging>` (defaults to jar) + `<dependencyManagement>` → false
- `isBomOrParentModule`: `<packaging>jar</packaging>` + `<dependencyManagement>` → false (import-scope trick, rare)

Add `org-scanner.test.ts` for `detectBomModules` covering:
- Multiple Maven repos → paths prefixed with repo name
- 51 modules in root POM → exactly 50 API calls made (cap enforcement via call count assertion on mock client)
- Non-maven and non-selected repos → zero API calls
- GitHub error on one repo → detection continues for remaining repos (per-repo error boundary)
- GitHub rate limit on one module → that module skipped, others detected

---

## Item 3: provider_check_base_cached

### Current behaviour

Checks that any `.pom` file exists under `$CACHE_PATH/$ARTIFACT_GROUP/`. Can return true even if BOM module POMs are absent, as long as any other POM (from `dependency:go-offline`) exists.

### New behaviour

Guard against empty `artifact_group` first (would otherwise walk the entire `~/.m2` repo). Then check that at least one **pom-only** artifact directory exists. A directory with `.pom` files and no `.jar` files indicates a BOM/parent module (which never produces JARs).

```bash
provider_check_base_cached() {
  local cache_path="$1"
  local artifact_group="$2"

  if [ -z "$artifact_group" ]; then
    echo "::warning::artifact-group not set — skipping BOM artifact verification"
    return 0
  fi

  local artifact_path="$cache_path/$artifact_group"

  if [ ! -d "$artifact_path" ]; then
    echo "::error::Base module artifacts missing: $artifact_path does not exist — check base-modules config"
    return 1
  fi

  python3 -c "
import os, sys
path = sys.argv[1]
for root, dirs, files in os.walk(path):
    poms = [f for f in files if f.endswith('.pom')]
    jars = [f for f in files if f.endswith('.jar')]
    if poms and not jars:
        rel = os.path.relpath(root, path)
        print('::notice::BOM/parent POM artifacts verified in cache: ' + rel)
        sys.exit(0)
print('::error::No BOM/parent POM artifacts found in ' + path + ' — ensure base-modules includes BOM/parent POMs')
sys.exit(1)
" "$artifact_path"
}
```

Note: Python receives `artifact_path` as a command-line argument (not shell interpolation) to avoid injection. `python3` is already used in existing provider functions (`provider_check_base_installed`, `provider_validate_artifacts`).

### Limitation

Does not validate specific module GAV coordinates — only confirms that a pom-only artifact directory exists. Could produce a false positive if `dependency:go-offline` downloads pom-only transitive dependencies (e.g., Spring Boot parent POMs) whose `groupId` happens to fall under `artifact_group`. This is unlikely when `artifact_group` is narrow (e.g., `org/kie`), but acknowledged. Exact GAV validation would require workflow changes (manifesting base module GAVs during prepare and downloading the manifest in level jobs).

---

## Testing

**`wizard/src/topology/auto-suggest.test.ts`** — new describe block for `pom-utils` functions (see §Item 2 / Tests above)

**`wizard/src/github/org-scanner.test.ts`** — new test file for `detectBomModules` (see §Item 2 / Tests above)

**`tests/test-ci-scripts.py`** — add test block for `provider_check_base_cached` covering:
- Cache path with pom-only artifact directory (`.pom` present, no `.jar`) → exits 0, notice annotation
- Cache path with only JAR+POM artifact directories → exits 1, error annotation
- Cache path missing entirely → exits 1, error annotation
- Empty `artifact_group` → exits 0, warning annotation (guard path)
- Pom-only artifact exists but under wrong group path → exits 1 (narrowness check)

Tests must invoke the actual bash function against real temp directories — mocking the Python subprocess would leave the actual detection logic untested.

---

## Out of scope

- Item 4: Applying the KIE fix (`kie-overunity/kie-all` overunity.yaml) — cross-repo, requires separate permission
- Exact GAV validation in `provider_check_base_cached` — requires workflow changes (base module manifest artifact)
- Detecting BOM modules nested more than one level below the root POM's `<modules>` entries

---

## References

- `docs/reference/configuration.md:103-107` — existing base-modules comment
- `docs/reference/pipeline-format.md:183` — SNAPSHOT BOM imports note
- `docs/getting-started.md` — Maven quick-start section
- `scripts/providers/maven/provider.sh:166-185` — `provider_check_base_cached` implementation
- `wizard/src/topology/auto-suggest.ts:81-105` — `parseMavenDeps` (sibling function, regex-based dep scan)
- `wizard/src/wizard/setup-wizard.ts:118-141` — `scanRepos` and `applyScannedRepos` (integration points)
- `wizard/src/github/org-scanner.ts:52-82` — `scanDependencies` (sibling method)
- `wizard/src/shared/types.ts:128` — `base-modules: []` default
- `scripts/detect-cross-level-deps.py:30-60` — structural POM parser using `xml.etree.ElementTree` + namespace handling (pattern followed)
- `scripts/check-cycles.py:66-115` — structural `<modules>` and dependency parsing (pattern followed)
- `docs/specs/issue-105-perf-parity-audit/2026-12-06-perf-parity-audit-design.md:36-62` — prior base-modules performance work
