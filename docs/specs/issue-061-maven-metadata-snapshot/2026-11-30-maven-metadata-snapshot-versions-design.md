# Maven metadata: snapshotVersions and publish abstraction

**Issue:** #61 — Maven metadata missing snapshotVersions in maven-metadata.xml
**Branch:** issue-061-maven-metadata-snapshot

## Problem

`publish-packages.sh` generates `maven-metadata.xml` for SNAPSHOT versions,
but the `<versioning>` block is missing the `<snapshotVersions>` element.
Some Maven resolvers need this block to map a SNAPSHOT version to actual
timestamped artifact files (with extension and classifier).

The metadata generation and artifact enumeration are also hardcoded as
inline Maven-specific Python in the orchestration layer, violating the
provider abstraction. npm, Gradle, and other providers will need their
own publish logic.

## Design

### New provider interface functions

Add two functions to the provider interface (INTERFACE.md):

```
provider_publish_artifacts  artifact_dir artifact_group  key|path lines  List files to publish with format-prefixed keys
provider_publish_metadata   artifact_dir artifact_group  key|path lines  Generate and list metadata files to publish
```

Both return `key|path` lines on stdout, one per file. The orchestrator
pipes each line to `publish_upload`. Empty output is valid (nothing to
upload for that phase).

**`provider_publish_artifacts(artifact_dir, artifact_group)`**

Walk `artifact_dir`, find files matching the provider's artifact types,
and emit `key|path` pairs where `key` is the publish path (e.g.
`maven/io/casehub/core/1.0-SNAPSHOT/core-1.0-SNAPSHOT.jar`).

**`provider_publish_metadata(artifact_dir, artifact_group)`**

Generate format-specific metadata files, write them into the artifact
tree, and emit `key|path` pairs for the generated files.

### Maven provider implementation

**`provider_publish_artifacts`:** Walk `artifact_dir`, emit files
matching `.jar .pom .xml .module` with `maven/<relative-path>` keys.
Direct port of the current inline Python from `publish-packages.sh`
lines 52-67.

**`provider_publish_metadata`:** Generate `maven-metadata.xml` for each
SNAPSHOT version directory. The metadata includes the full Maven spec:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<metadata modelVersion="1.1.0">
  <groupId>{group_id}</groupId>
  <artifactId>{artifact_name}</artifactId>
  <version>{base_version}</version>
  <versioning>
    <snapshot>
      <timestamp>{ts}</timestamp>
      <buildNumber>{build_num}</buildNumber>
    </snapshot>
    <lastUpdated>{updated}</lastUpdated>
    <snapshotVersions>
      <snapshotVersion>
        <extension>jar</extension>
        <value>{snapshot_version}</value>
        <updated>{updated}</updated>
      </snapshotVersion>
      <snapshotVersion>
        <classifier>sources</classifier>
        <extension>jar</extension>
        <value>{snapshot_version}</value>
        <updated>{updated}</updated>
      </snapshotVersion>
      <!-- one entry per artifact file -->
    </snapshotVersions>
  </versioning>
</metadata>
```

The `<snapshotVersions>` block lists every artifact file in the version
directory that starts with the artifact name. For each file:
- Extract extension (`.jar`, `.pom`, `.module`)
- Extract classifier if present (e.g. `sources`, `tests`, `javadoc`)
- Emit a `<snapshotVersion>` entry

Classifier detection: given artifact name `core` and version base
`1.0-20261130.120000-1`, a file named `core-1.0-20261130.120000-1-sources.jar`
has classifier `sources`. The pattern is:
`{artifact}-{snapshot_version}-{classifier}.{ext}`.

### Other provider stubs

Each provider gets no-op implementations:

```bash
provider_publish_artifacts() { :; }
provider_publish_metadata() { :; }
```

npm, gradle, rust, dotnet, custom — all get empty stubs. When a provider
needs real publish support, they implement the functions. The orchestrator
doesn't need to change.

### Orchestrator simplification

`publish-packages.sh` loses its inline Python blocks. The publish loop
becomes:

```bash
source "$SCRIPTS_DIR/providers/${OVERUNITY_BUILD_PROVIDER}/provider.sh"

while IFS='|' read -r key local_path; do
  if [ -f "$local_path" ]; then
    publish_upload "$key" "$local_path"
    UPLOADED=$((UPLOADED + 1))
  fi
done < <(provider_publish_artifacts "$ARTIFACT_DIR" "$ARTIFACT_GROUP")

while IFS='|' read -r key local_path; do
  publish_upload "$key" "$local_path"
  UPLOADED=$((UPLOADED + 1))
done < <(provider_publish_metadata "$ARTIFACT_DIR" "$ARTIFACT_GROUP")
```

The `PUBLISH_FORMAT` variable and its `maven`/`generic` guard are
removed — the provider already knows its format. The
`OVERUNITY_PUBLISH_FORMAT` config key in `read-config.py` is also
removed, and its entry in `docs/configuration.md` updated.

### Testing

Add tests to `test-ci-scripts.py`:

1. **snapshotVersions present:** Create a mock artifact tree with
   `.jar`, `-sources.jar`, `.pom` files. Call the metadata generation.
   Parse the XML and verify `<snapshotVersions>` contains entries for
   each file with correct extension and classifier.

2. **provider interface compliance:** Verify maven provider exports
   `provider_publish_artifacts` and `provider_publish_metadata`.

3. **no-op stubs:** Verify other providers have the functions defined
   (even if empty).

4. **publish-packages.sh sources provider:** Verify the orchestrator
   sources the provider and no longer contains inline Python artifact/
   metadata logic.

## Files changed

| File | Change |
|------|--------|
| `scripts/providers/INTERFACE.md` | Add two new functions to the interface table |
| `scripts/providers/maven/provider.sh` | Add `provider_publish_artifacts` and `provider_publish_metadata` |
| `scripts/providers/npm/provider.sh` | Add no-op stubs |
| `scripts/providers/gradle/provider.sh` | Add no-op stubs |
| `scripts/providers/rust/provider.sh` | Add no-op stubs |
| `scripts/providers/dotnet/provider.sh` | Add no-op stubs |
| `scripts/providers/custom/provider.sh` | Add no-op stubs |
| `scripts/publish-packages.sh` | Remove inline Python, source provider, call new functions |
| `scripts/read-config.py` | Remove `OVERUNITY_PUBLISH_FORMAT` |
| `docs/configuration.md` | Remove `publish.format` reference |
| `tests/test-ci-scripts.py` | Add snapshotVersions and interface tests |

## References

- casehub-all `docs/publish-packages.sh` lines 100-119 — snapshotVersions reference
- `scripts/providers/INTERFACE.md` — provider contract
- `scripts/publish-packages.sh` lines 69-117 — current metadata generation (no snapshotVersions)
- Issue #61 — Maven metadata snapshotVersions
