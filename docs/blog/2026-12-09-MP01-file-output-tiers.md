---
layout: post
title: "Getting Config Files Onto Disk"
date: 2026-12-09
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [wizard, file-system-access, dx]
series: issue-048-setup-wizard-fs-access
---

# Getting Config Files Onto Disk

The setup wizard generates three YAML files — `pipeline.yaml`, `overunity.yaml`, and `.github/workflows/ci.yml`. Until now the Apply step was a stub with a runtime badge and "coming soon." The question was always: how does a browser-based tool write files to a user's project?

The answer is three tiers, detected at runtime. Chrome and Edge expose the File System Access API — `showDirectoryPicker()` lets the user select their project root and the wizard writes directly. Other browsers get a zip download with the directory structure intact and a README explaining where to extract it. And every browser, regardless of capability, gets an expandable copy-paste section with per-file code blocks and copy buttons.

![File output tiers](images/file-output-tiers.svg)

The interesting tier is the first one. After the user picks a directory, the wizard scans for existing files at each path. New files get a "new" badge; existing files get "exists" and an opt-in "Compare" button. Click Compare and you see an inline diff of what will change — useful when editing a topology you've already deployed. The diff is line-by-line positional, not Myers, which is adequate for config files this small.

The `writeFileToDirectory` helper creates subdirectories as needed (`.github/workflows/` doesn't exist in a fresh repo) and uses `FileSystemWritableFileStream` for atomic writes. Claude caught that the original implementation didn't close the writable on error — a `try/finally` around `write()` and `close()` prevents leaked file handles if the write throws.

For the zip tier, JSZip generates the bundle client-side — no server round-trip needed. The zip preserves the directory structure so extracting it at the project root puts everything where it belongs.

The copy-paste tier is deliberately always visible, collapsed behind "Or copy files manually." It's the universal escape hatch — works in sandboxed browsers, works when nothing else does, and costs nothing to show.

What this opens up: #49 (Electron wrapper) will add a fourth tier that writes via Node's `fs` module, but the component is already structured for it — the `renderApply` method switches on `runtimeMode`, and `electron` currently falls through to download as a safe interim. The Electron path just needs its own branch in `render()`.
