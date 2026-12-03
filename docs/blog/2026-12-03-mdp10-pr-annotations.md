---
layout: post
title: "Build Feedback Where You Already Are"
date: 2026-12-03
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [dx, github-actions, pr-annotations, check-runs]
---

# Build Feedback Where You Already Are

Overunity's dashboard shows everything — test failures, flaky flags, self-healing events, health scores. But developers reviewing a PR don't have the dashboard open. They're on GitHub, looking at the diff, wondering if CI passed or failed and why.

The build data was already there. `assemble-storage-payload.py` aggregates it at finalize time — test counts, failure classes, heal events, health score, timing breakdown. It just wasn't going anywhere visible on the PR itself.

## What We Built

A single script, `annotate-pr.sh`, that reads the storage payload JSON and produces two outputs:

1. **A PR comment** with a header showing pass/fail, test counts, health score, and duration. Failed tests, flaky flags, and self-healing events appear in collapsible `<details>` sections — visible when you need them, out of the way when you don't.

2. **A GitHub Check Run** with the same summary plus per-test-failure annotations. These appear inline on the PR diff — click the check and you see which tests failed at which level.

![PR annotations data flow](images/pr-annotations-flow.svg)

The comment is idempotent: each workflow run gets a hidden HTML marker (`<!-- overunity-build:$RUN_ID -->`), and re-runs update the existing comment rather than adding a new one. Prior runs keep their comments, so the PR thread shows the build history across pushes.

## The PR Context Problem

Reactor is a reusable workflow. It runs via `workflow_call`, which means it doesn't control its own trigger — the caller does. If the caller triggers on `pull_request`, `github.event.pull_request.number` is available. If the caller triggers on `push`, it isn't.

We went with a hybrid: auto-detect from the event context, with an optional `pr_number` input for consumers whose triggers don't carry PR context natively. When neither is available, the script is a no-op — build data still goes to the step summary and storage as before. Zero config for the common case, one input for the edge case.

## Check Run Annotations

The Checks API is richer than I expected. Each Check Run supports a markdown summary (up to 65k chars) and per-file annotations at specific severity levels. We're using the phase name as the file path for now — actual file-to-test mapping isn't in the payload yet — but the structure is there for inline diff annotations when that data becomes available.

Claude's code review caught that the initial implementation was sending an empty summary in the Check Run payload. The design spec explicitly called for the PR comment markdown (minus the marker) as the summary, and the implementation had just left it as `''`. Small thing, but clicking "Overunity Build" in the GitHub UI without a summary would have been a noticeably hollow experience.

## What's Next

Historical comparison sections — health score delta vs main, timing comparison vs last green build, flaky test history with 30-day flake rates. These all depend on storage backend queries and are deferred to #82. The extension point is clean: the script already receives the storage env vars, it just needs to source the backend and call `storage_query_builds` and `storage_query_flaky_tests`. That's when the annotations go from "what happened this build" to "how does this build compare."
