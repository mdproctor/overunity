---
layout: post
title: "Six Facts, Three Surfaces, Zero Agreement"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [documentation, single-source, website, build-script]
---

# Six Facts, Three Surfaces, Zero Agreement

Overunity's documentation had drifted into a state where the README, the docs/ folder, and the website each told a different story about the same system. Not subtly different — factually contradictory.

The provider interface has 18 required functions and 2 optional. The website said 12. The docs said 13. Events are embedded in `current.events[]` inside the progress KV object. The docs described a fictional separate `event-log` KV key with a standalone `emitEvent()` function that never existed. `publish.format: maven` appeared in config examples across four files — that key was removed weeks ago when publishing was delegated to providers. The daily KV write budget was documented as ~1000 (at the free-tier limit) when the write-time merge redesign had brought it down to ~76. `provider_heal()` shipped and was in production, but the self-healing docs still called it "planned for a future release."

Six factual errors, all traceable to the same root cause: the same content maintained independently in three places.

![Before/after: three-surface drift to single-source docs](images/docs-single-source.svg)

The fix has two parts. First, make docs/ the single source of truth and correct every factual error. Second, eliminate the duplication that caused the drift.

The README went from 167 lines to 73. Everything that was duplicated reference content — the architecture diagram, the backend strategies table, the full configuration example — got replaced with links to the authoritative doc. What remains is a tagline, a quickstart with two code blocks, feature bullets, and a link to each doc page. If a fact lives in docs/, it doesn't also live in the README.

The website docs page was the worst offender. It was a hand-written HTML file — 580 lines of markup — that duplicated every doc's content in a different format. Any change to docs/ required a parallel edit to website/docs/index.html, and that parallel edit almost never happened. The fix is `build-docs.py`: a Python script (stdlib only) that reads all eight markdown files, converts them to HTML, wraps them in the existing site layout, and writes the result. The deploy-pages workflow now runs the script before uploading. Change a doc, push, the website updates.

The markdown-to-HTML converter is deliberately simple. It handles headings, code blocks, tables, lists, inline formatting, and cross-doc links — the patterns that actually appear in overunity's docs. It doesn't try to be a general-purpose markdown parser. A sidebar with the eight doc titles, a scroll spy, the existing style.css. The generated page is structurally identical to the hand-written one it replaces, but it can't drift.

The new `events.md` fills a gap that was obscured by the drift. Event documentation was scattered across the backends page — mixed in with dashboard KV techniques and publish backend setup. Pulling it into its own file made room to properly document the embedded storage model, the `/events` endpoint, filter patterns, and the `watch-events.sh` watcher with its subscription granularity guide.

What I find telling is how long these errors survived. `publish.format: maven` persisted in four places for weeks after the key was removed from the codebase. The fictional `event-log` KV key was documented in detail — with a code example showing an `emitEvent()` function — that never existed in the actual Worker. The docs were internally consistent in their wrongness: they agreed with each other about things that weren't true. The only way to catch it was to read the code, and the docs were detailed enough that there was no obvious reason to.

Single-source doesn't prevent errors, but it limits the blast radius to one file. And a generated website means the fix propagates without a second edit.
