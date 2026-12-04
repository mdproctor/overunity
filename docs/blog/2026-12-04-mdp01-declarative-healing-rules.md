---
layout: post
title: "From if/grep to Declarative Healing Rules"
date: 2026-12-04
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [self-healing, architecture, refactoring, providers]
---

# From if/grep to Declarative Healing Rules

Overunity's self-healing system detects infrastructure failures during CI builds — corrupt JARs, CDN flakiness, OOM, stale locks — diagnoses the class, repairs surgically, and retries once. It's the reason a 30-repo pipeline can run on free GitHub Actions runners without constant babysitting.

Until today, all 12 healing rules were hardcoded if/grep blocks inside `run-with-progress.sh`. Each one: grep the logfile for a pattern, accumulate a class name, run inline repair logic. About 200 lines of repetitive shell. Provider-specific healing was a monolithic `provider_heal()` callback where Maven stuffed its `.lastUpdated` cleanup, Jandex purging, and lock file deletion into one function. Adding a new rule meant editing orchestration code. Provider authors had to understand `run_with_healing()` internals.

I wanted to fix this for a while. The issue sat behind #12 (failure taxonomy), which landed last month. With the taxonomy in place, the healing rules could finally be separated from the orchestration.

## The design: rules as data, not code

The core idea is simple: each healing rule is a tab-delimited line with four fields.

```
class    pattern    remedy    description
```

`universal_healing_rules()` outputs the 12 universal rules. Providers optionally implement `provider_healing_rules()` in the same format. A new `evaluate_healing_rules()` function replaces the if/grep blocks with a two-phase loop.

![Healing rule engine — two-phase evaluation and before/after comparison](images/healing-rule-engine.svg)

## Class-reactive rules

The interesting design problem was cross-layer healing. When Maven Central returns a 429, the universal rules detect `cdn_resolution`. But the actual repair — deleting `.lastUpdated` markers — is Maven-specific. Other providers clear different caches.

The solution: class-reactive rules. A provider rule with an empty pattern field activates when its class is matched by any other rule's pattern. Maven declares `lock_contention` with an empty pattern and a `delete_maven_lock_files` remedy. When the universal rule detects lock contention, Maven's remedy function runs alongside the universal one.

This preserves the cross-layer cooperation the old `provider_heal()` callback provided, but declaratively. No more "detect here, repair there" with the coupling hidden inside a function call.

## Tabs, not pipes

The original issue proposed pipe-delimited fields: `pattern|remedy|description`. During decision review, Claude caught the conflict — grep alternation patterns contain literal pipes. `Connection reset|Connection refused|UnknownHostException` as a field value would break any pipe-based parser on first contact.

Tabs. Grep patterns never contain literal tabs. The convention already existed in `provider_module_graph()`. The fix was obvious once someone pointed it out.

A subtler problem surfaced during implementation. Bash's `read` with `IFS=$'\t'` collapses consecutive tabs — `class\t\tremedy` reads the empty field as missing, treating `remedy` as the pattern. Class-reactive rules, which depend on empty pattern fields, silently failed. The fix: `cut -f2` instead of `IFS` splitting. `cut` preserves empty fields between delimiters.

## The telemetry trap

The code review caught something I'd missed. `evaluate_healing_rules()` wrote `[HEAL_EVENT]` markers to the logfile during evaluation. Then `run_with_healing()` retried the build with `tee "$LOGFILE"` — which truncates and rewrites the file. Every HEAL_EVENT marker, gone. The downstream pipeline — dashboard, storage, PR annotations, health scoring — would have gone dark.

The old code wrote telemetry after the retry, so it survived the truncation. We'd moved the emission earlier without noticing the ordering dependency. The fix: write events to a temp file during evaluation, append after retry. The data pipeline never sees the difference.

## What landed

The refactor replaced ~200 lines of if/grep blocks with a 100-line evaluation loop and 12 one-liner printf rules. Maven's `provider_heal()` became a 6-line `provider_healing_rules()` with two named remedy functions. The old telemetry case-statement helpers — `heal_remedy()`, `heal_pattern()`, `heal_has_repair()` — were removed entirely; the evaluation loop reads fields directly from matched rules.

Adding a new healing rule for any provider is now one printf line and one shell function. No orchestration code changes. No understanding of `run_with_healing()` required.

The existing 65+ tests all pass unchanged. Ten new tests cover format validation, evaluation loop correctness, class-reactive behaviour, and telemetry backward compatibility.
