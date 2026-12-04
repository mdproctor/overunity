# Fix configure-maven-settings.py XML namespace corruption

**Issue:** #91
**Scale:** XS | **Complexity:** Low

## Summary

Replace `xml.etree.ElementTree` parse-transform-serialize with pure
string insertion. ElementTree's roundtrip corrupts XML namespaces
when `setup-java@v4` creates a namespaced `settings.xml` — elements
get `ns0:` prefixes, new elements lack the namespace, and Maven
can't find server credentials (401 on GitHub Packages).

String insertion avoids the roundtrip entirely: read the file as text,
insert XML fragments at known positions, write back. Existing content
is preserved byte-for-byte.

## Approach

Each operation follows the same pattern:

1. Check if the target section exists (e.g., `</mirrors>` in content)
2. If yes: insert fragment before the closing tag
3. If no: insert the entire section before `</settings>`
4. Handle self-closing tags (e.g., `<mirrors/>`)

**Idempotency:** check for `overunity-mirror` / `overunity-artifact-store`
already present before inserting. Skip silently if found.

## Operations

### Mirror (`--mirror-url`)

Fragment to insert inside `<mirrors>`:
```xml
    <mirror>
      <id>overunity-mirror</id>
      <mirrorOf>central</mirrorOf>
      <url>{mirror_url}</url>
    </mirror>
```

Insertion logic:
- `'overunity-mirror' in content` → skip (idempotent)
- `'</mirrors>' in content` → insert before `</mirrors>`
- `'<mirrors/>' in content` → replace with `<mirrors>{fragment}</mirrors>`
- else → insert `<mirrors>{fragment}</mirrors>` before `</settings>`

### Artifact store (`--proxy-url`)

Fragment to insert inside `<profiles>`:
```xml
    <profile>
      <id>overunity-artifact-store</id>
      <repositories>
        <repository>
          <id>overunity-artifact-store</id>
          <url>{store_url}</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </repository>
      </repositories>
      <pluginRepositories>
        <pluginRepository>
          <id>overunity-artifact-store-plugins</id>
          <url>{store_url}</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </pluginRepository>
      </pluginRepositories>
    </profile>
```

Fragment for `<activeProfiles>`:
```xml
    <activeProfile>overunity-artifact-store</activeProfile>
```

Insertion logic (same pattern as mirror):
- Idempotency check on `overunity-artifact-store`
- Insert profile into `<profiles>` (or create section)
- Insert activeProfile into `<activeProfiles>` (or create section)
- Handle `<profiles/>` and `<activeProfiles/>` self-closing cases

## Tests

Replace existing tests with namespace-aware variants:

1. **Mirror into namespaced settings** — `setup-java@v4` output with
   `xmlns="http://maven.apache.org/SETTINGS/1.0.0"` and existing
   `<mirrors>` section. Verify mirror inserted, existing content preserved,
   no `ns0:` corruption.
2. **Mirror into bare settings** — `<settings></settings>` without namespace.
   Verify mirror section created.
3. **Proxy into namespaced settings** — verify profile, pluginRepositories,
   and activeProfile inserted without namespace corruption.
4. **Both mirror and proxy** — verify both sections present.
5. **No args** — verify file unchanged.
6. **Idempotency** — run twice, verify no duplicate entries.
7. **Self-closing mirrors** — `<mirrors/>` expanded correctly.
8. **Existing server credentials preserved** — setup-java's `<servers>`
   section with GitHub token survives the modification.

## What does NOT change

- Script CLI interface (`settings.xml [--mirror-url URL] [--proxy-url URL]`)
- reactor.yml invocation
- Functional behavior (what gets written) — only how it's written

## References

- `scripts/configure-maven-settings.py` — the script being fixed
- `tests/test-ci-scripts.py:4814-4898` — existing tests to replace
- `reactor.yml:267-283` — where the script is called in warm-cache
- `setup-java@v4` — creates the namespaced settings.xml
