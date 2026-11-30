---
layout: post
title: "Four scripts, one SPI — finishing the provider extraction"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [provider-abstraction, spi, generate-slices, verify-artifacts, generics-audit]
series: issue-002-generics-audit
---

# Four scripts, one SPI — finishing the provider extraction

Continued from [the earlier generics audit entry](2026-11-30-mdp01-generics-audit-and-kv-split.md), which handled the simpler leakage — reactor.yml fallbacks, `provider_heal()` extraction, package names. This session tackled the harder part: three orchestration scripts that were structurally coupled to Maven.

## The problem in concrete terms

`generate-slices.py` parsed `pom.xml` files directly — importing `xml.etree.ElementTree`, hardcoding the Maven XML namespace, calling `findall('.//m:modules/m:module')`. An npm project trying to use test slicing would get an empty module list and no explanation. `compute-matrices.py` had its own copy of the same `parse_modules()` function. `verify-artifacts.sh` embedded 25 lines of inline Python that parsed `pom.xml` for cross-repo dependencies and checked JAR magic numbers.

These weren't cosmetic issues. Each script contained format-specific logic that belonged in the provider — the same provider SPI that already handled building, testing, healing, and publishing.

## What landed

Four new optional functions in the provider interface:

- **`provider_discover_modules(repo_dir)`** — returns module directories, one per line. Maven parses `<module>` entries from the root pom.xml.
- **`provider_module_graph(repo_dir, group_id)`** — returns the intra-project dependency graph as `module_dir\tdep1,dep2` lines. The key design choice: dependencies use directory names, not artifact names. The provider handles the artifactId-to-directory mapping internally, which keeps the orchestration layer completely unaware of Maven naming conventions.
- **`provider_generate_slice_file(artifact_id, name, modules_file, repo_dir, group_id)`** — writes an aggregator build file to stdout. Maven generates an aggregator POM. An npm provider would generate a workspace-filter package.json. The orchestration redirects stdout to the output path.
- **`provider_verify_artifacts(repo, cache_path, artifact_group)`** — checks that prior-level artifacts are present and valid. Outputs `VERIFIED`, `MISSING`, or `CORRUPT` per artifact with structured exit codes.

![Before/after: Maven logic moves from orchestration to provider](images/spi-extraction-before-after.svg)

The Maven provider got full implementations. All five other providers got stubs — the functions exist but return empty/success, which is correct for providers that don't support slicing or have their own verification.

## The `provider_module_graph` decision

The original spec had `provider_module_deps(module_dir, group_id)` — one call per module, returning artifact names. During planning I realised this would need N+1 subprocess calls for a repo with N modules, plus an artifact-to-directory mapping in the orchestration layer. Instead, `provider_module_graph` returns the entire dependency graph in one call, using directory names throughout. The provider builds the mapping once internally.

This matters because the orchestration layer's bin-packing algorithm works on directory names. With the per-module approach, it would have needed to translate between Maven's `example-myrepo-core` artifact name and the `core` directory. With the graph approach, it never sees artifact names at all.

## The generator-pinning question

`generate-slices.py` had a Maven/Quarkus-specific heuristic: modules using code generators (Jandex-based annotation processors) must be in the same build invocation as their dependencies, because the generators read Jandex indexes from sibling `target/` directories via filesystem path. The script forced these modules into the "base" slice.

This logic parses `pom.xml` looking for plugin artifactIds containing "generator" — clearly provider-specific. I kept it in the orchestration layer with a lazy `import xml.etree.ElementTree` inside the loop, guarded by `pom.xml` existence. For non-Maven repos, there are no pom.xml files, so it's a no-op.

The clean solution would be a `provider_base_pinned_modules()` function. I didn't add it because the heuristic is niche (only Quarkus projects with specific generator patterns need it) and adding an SPI function for one consumer's edge case goes against YAGNI. If another provider needs similar pinning, the function can be added then.

## Net result

The provider interface went from 19 required + 2 optional to 19 required + 6 optional functions. `generate-slices.py` dropped from 533 lines to 388 — the bin-packing algorithm survived intact while all pom.xml parsing moved out. `verify-artifacts.sh` went from 135 lines of mixed shell-and-Python to 72 lines of pure orchestration. `compute-matrices.py` lost its `parse_modules()` duplicate.

The `~/.m2/repository` fallbacks in three scripts now error if `OVERUNITY_CACHE_PATH` isn't set. It's always set by `read-config.py` in the workflow — if it's missing, something is misconfigured, and "default to Maven" is the wrong response.

Overunity's orchestration layer is now provider-agnostic for every phase of the build lifecycle: compilation, testing, caching, healing, publishing, slicing, and verification. The only Maven knowledge left in the orchestration layer is the generator-pinning heuristic, which is dormant for non-Maven repos.
