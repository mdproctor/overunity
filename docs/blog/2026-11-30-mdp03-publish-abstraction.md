---
layout: post
title: "Publish Leaves the Orchestrator"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [providers, publish, maven, architecture]
---

# Publish Leaves the Orchestrator

The publish path had a problem hiding in plain sight. `publish-packages.sh` — the orchestration layer — contained two inline Python blocks that were entirely Maven-specific: one walking the `.m2` tree for JARs and POMs, another generating `maven-metadata.xml`. The provider interface already existed to keep build-tool-specific logic out of the orchestrator. Publishing had just never been moved there.

The trigger was issue #61: Maven resolvers need a `<snapshotVersions>` block inside `maven-metadata.xml` to map a SNAPSHOT version to the actual timestamped artifact files. The overunity metadata generator didn't have one. casehub-all's did. The obvious fix was to port the missing XML block, but doing that inside the orchestrator would have made the architectural violation worse, not better.

## Two new provider functions

The fix was to move publishing behind the same interface as everything else. Two new functions join the provider contract:

- **`provider_publish_artifacts(artifact_dir, artifact_group)`** — enumerate files to upload as `key|path` pairs. The Maven provider walks the cache for `.jar`, `.pom`, `.module` files and prefixes keys with `maven/`. An npm provider would emit tarballs with `npm/@scope/` prefixes. A provider with nothing to publish returns empty output.

- **`provider_publish_metadata(artifact_dir, artifact_group)`** — generate format-specific metadata files and return `key|path` pairs for each. The Maven implementation generates `maven-metadata.xml` with the full spec including `<snapshotVersions>`, listing every artifact file with its extension, classifier, and resolved snapshot version.

The orchestrator shrinks from ~125 lines to ~76. It sources the provider, calls both functions, pipes each line to `publish_upload`. No `PUBLISH_FORMAT` config key needed — the provider already knows its format.

![Before and after: publish-packages.sh restructured from monolithic inline Python to provider-delegated architecture](images/publish-before-after.svg)

## Classifier detection

The interesting bit in the metadata generation is classifier extraction. Maven artifacts follow the pattern `{artifact}-{version}-{classifier}.{ext}`. A file like `core-1.0-SNAPSHOT-sources.jar` has classifier `sources`; `core-1.0-SNAPSHOT.jar` has none. The first implementation used a regex that matched anything after a dash ending in an alphabetic character — which matched `SNAPSHOT` itself as a classifier. The fix strips the known version prefix first, then checks if anything remains between the version and the extension.

```bash
# Pattern: {artifact}-{version}-{classifier}.{ext}
# Strip artifact name + version prefix, then check remainder
prefix = artifact_name + '-' + base_version
if f_name.startswith(prefix):
    after = f_name[len(prefix):]
    # after is '.jar' (no classifier) or '-sources.jar' (classifier=sources)
```

## A subtlety from review

Claude's code review caught something I'd missed: `provider_publish_artifacts` was listing `.xml` files alongside JARs and POMs. That includes any pre-existing `maven-metadata.xml` from a prior run. The artifact upload loop runs before metadata generation, so a stale metadata file gets uploaded first, then overwritten by the freshly generated one. Not a correctness bug — the final state is correct — but if metadata generation ever failed silently, the stale metadata would be the published version. The fix was to exclude `.xml` from artifact listing entirely and let metadata generation handle all XML output.

## What this opens up

npm, Gradle, Rust, and .NET providers all have no-op stubs for the publish functions now. When someone needs to publish npm tarballs or NuGet packages through overunity, the wiring is there — implement two functions in the provider, and the orchestrator handles the rest without modification. The pattern is the same as every other provider function: shell functions sourced by the orchestration layer, no classes, no frameworks.
