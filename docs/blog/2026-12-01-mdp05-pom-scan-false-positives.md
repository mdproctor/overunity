---
layout: post
title: "333 False Positives and a Missing GroupId"
date: 2026-12-01
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [check-cycles, maven, pom-scan, false-positives]
---

# 333 False Positives and a Missing GroupId

Overunity's `check-cycles.py --scan-poms` was reporting 333 undeclared
cross-repo dependencies when pointed at the full casehub checkout. That
number felt wrong. I dug into the output and found two distinct problems
hiding behind a single symptom.

## The first problem: tool directories leaking through

The scanner uses `rglob('pom.xml')` to find every POM in a repo, then
filters out directories like `target/`, `.git/`, and `node_modules/`
via a `SKIP_PARTS` set. But `.idea/`, `.vscode/`, and `.gradle/` weren't
in the set. IDE caches and Gradle wrapper directories can contain POM
fragments — not real Maven modules, but enough XML for the parser to
extract an artifactId and pollute the dependency graph.

The fix is straightforward: six more entries in `SKIP_PARTS`. Defence in
depth — these directories should never contain scannable Maven modules
regardless of what else the scanner checks.

## The real bug: identity semantics were wrong

The more interesting problem was in `scan_artifacts`. It collected every
`artifactId` from every POM it found, without checking `groupId`. Then
`scan_deps` — the function that finds dependencies — correctly filtered
by `groupId`. So the two sides of the dependency analysis were using
different identity semantics: artifacts were keyed on `artifactId` alone,
but dependencies were scoped to a specific `groupId`.

This meant a module with `groupId=com.other` and
`artifactId=casehub-platform-api` would collide with the real
`io.casehub:casehub-platform-api`. The scanner stored whichever it found
last in a flat `art_to_repo` dict, then attributed all dependencies
through that artifactId to the wrong repo.

Maven artifact identity is `groupId:artifactId`. The fix resolves the
effective groupId for each POM — checking the module's own `<groupId>`
element first, falling back to `<parent><groupId>` — and only collects
artifacts that match the target group. A POM with no resolvable groupId
at all gets a stderr warning and is skipped.

![POM scanner filter pipeline](images/pom-scan-false-positives.svg)

## Collision detection as a safety net

Even with groupId filtering, two repos could legitimately declare the
same `groupId:artifactId` — a genuine conflict. Rather than silently
attributing the artifact to whichever repo gets scanned first (the old
behaviour), the scanner now detects the collision, warns on stderr, and
excludes the ambiguous artifact from dependency analysis entirely.

Claude flagged during code review that the collision detection tests were
duplicating the algorithm inline rather than exercising the production
code path. Fair point — we extracted `build_artifact_map()` as a
standalone function so both `main()` and the tests call the same code.

## What this opens up

The POM scanner is the foundation for overunity's dependency validation.
With 333 false positives gone, it becomes a useful CI check rather than
a noisy one. The next consumer is casehub-all's migration — when it
switches to overunity's reactor workflow, `check-cycles.py` runs as part
of the pipeline validation step. That check is only credible if the
scanner isn't crying wolf.
