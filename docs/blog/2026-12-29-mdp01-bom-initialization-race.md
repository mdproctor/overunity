---
layout: post
title: "The BOM Race That Cost 24 Hours — and How base-modules Fixes It"
date: 2026-12-29
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [maven, bom, base-modules, wizard, provider]
---

There's a class of Maven failure that is genuinely difficult to diagnose. The build
starts, Maven reads all POM files concurrently, and somewhere in that concurrent
initialization, one module tries to import a BOM that another module in the same
reactor is responsible for installing — but hasn't installed yet. The result is a
"Could not find artifact" error that appears before any code compiles, that
disappears if you add `-fae` and retry, and that sent us down a 24-hour debugging
path before we understood what was happening.

This entry documents what the race is, why the existing `base-modules` mechanism
already fixes it, and what we shipped today to make sure users don't repeat that
debugging experience.

---

## The race, explained

Maven's parallel build flag (`-T 1C`) creates a thread pool that processes reactor
modules concurrently. The reactor *initialization* phase — reading all POMs,
resolving parent and import-scoped dependencies — also runs concurrently. If your
reactor includes both a BOM module (say, `kie-core-bom`) and modules that *import*
that BOM via `<dependencyManagement><scope>import</scope>`, Maven may try to resolve
`kie-core-bom` from the local repository before the build has had a chance to install
it there.

The result is a race between two threads: one installing the BOM POM, one reading it.
When the reader wins, it fails. When the installer wins, everything works. This is
why the failure is intermittent, and why `-fae` (fail at end) makes it look better —
it retries the failed module after others complete.

![BOM race: before and after base-modules](images/bom-race-and-fix.svg)

The fix has always existed in overunity: `base-modules`. Modules listed there are
built sequentially in the warm-cache job, before any parallel level starts. By the
time `-T 1C` runs, all BOM and parent POM artifacts are already in `~/.m2`. The race
cannot happen.

The gap was documentation and tooling. The `base-modules` field was described as
"installed before any level builds — shared parent POMs, platform libraries, or root
packages." True, but it doesn't explain the race, doesn't name the symptoms, and
doesn't tell you which of your Maven modules need to be there.

---

## What we shipped

**Documentation.** The `base-modules` comment in `configuration.md` now explains the
race explicitly: what causes it, what symptoms to look for ("Could not find artifact"
at startup), and the structural criteria for which modules belong there — `<packaging>pom</packaging>`
with `<dependencyManagement>` (a BOM) or `<packaging>pom</packaging>` referenced as
`<parent>` by other modules (a parent POM leaf). A new prose section in the
configuration reference walks through both cases with examples.

**Wizard BOM detection.** The setup wizard now auto-detects BOM and parent module
candidates from each selected Maven repo. It fetches the root `pom.xml`, parses
`<modules>` entries using `getElementsByTagName` (not CSS selectors — Maven POMs use
a default namespace that breaks them), then fetches each module's `pom.xml` and
applies the structural check: `<packaging>pom</packaging>` AND (`<dependencyManagement>`
present OR no `<modules>` section). Matching paths are pre-filled into `base-modules`
and surfaced in the Build Config step for the user to review.

The DOMParser `parseerror` check was subtle: `parseFromString('text/xml')` does not
throw on malformed XML — it returns a document with a `<parsererror>` element. The
`try/catch` pattern everyone reaches for doesn't work here. The correct check is
`doc.getElementsByTagName('parsererror').length > 0`.

**Provider tightening.** `provider_check_base_cached` previously accepted any `.pom`
file under the artifact group path. BOM module artifacts are pom-only: no `.jar`
sibling. The function now walks the artifact path and looks for a directory that has
`.pom` files but no `.jar` files. If none is found, it fails with a clear error
pointing to the `base-modules` config. An empty `artifact_group` guard was also added
— without it, an unset group would cause the check to scan all of `~/.m2`.

---

## For KIE

The concrete fix for `kie-overunity/kie-all` is to add all the KIE BOM and parent
modules to `base-modules`:

```yaml
base-modules:
  - bom/kie-core-bom
  - bom/drools-bom
  - kie-parent-drools
  - kogito-runtimes-parent
  - kogito-build/kogito-build-parent
  # ... (see issue #157 for the full list)
```

That's a cross-repo change requiring separate permission, so it's filed separately.
But the infrastructure to detect, document, and validate this is now in place.
