---
layout: post
title: "Hero Cards: Telling the Reliability Story in Nine Tiles"
date: 2026-12-01
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [website, design, landing-page]
---

# Hero Cards: Telling the Reliability Story in Nine Tiles

The overunity landing page had a problem. The hero was a full-viewport splash — tagline, subtitle, four bullet points, a code snippet, two CTAs — all crammed into the first screen. Below that, six feature cards sat in a "Features" section that nobody scrolled to. The cards were good. Their position was not.

I wanted the cards to *be* the hero. Not buried under a wall of text, not hidden behind a scroll — the first thing you see after the tagline.

## The Three-Row Structure

The redesign replaces the splash with a compact two-line tagline and nine feature cards arranged in three rows of three. Each row has a theme label:

- **Why it's reliable** — offline builds, self-healing, fail fast and resume
- **What you get** — free live dashboard, parallel pipelines, plugin architecture
- **How you use it** — LLM-ready events, zero infrastructure cost, instant setup

![Hero card layout](images/hero-card-layout.svg)

The row labels tell a progressive story. Row 1 is the pitch: your builds won't break. Row 2 is the payoff: here's what that gets you. Row 3 is the ask: here's how easy it is to start. A visitor scanning the page gets the narrative arc without reading a single card body.

## Benefit : Mechanism Titles

Each card title has two parts — the benefit first, the mechanism second, separated by a colon in accent orange. "Offline Builds : 3-Level Warm Cache." "Auto-Repair : Self-Healing Builds." "LLM-Ready : Event System."

The benefit scans first. A visitor glancing at the grid reads: Offline Builds, Auto-Repair, No Reruns, Full Visibility, Fast Builds, Your Stack, LLM-Ready, Zero Cost, Instant Setup. Nine words that tell the whole story. The mechanism after the colon is for the reader who pauses on a card and wants to know *how*.

## What Changed in the Copy

The original tagline said "Build 30 repos reliably on unreliable infrastructure." Thirty is casehub-all's specific number — not what overunity does generically. The new tagline: "Build multi-repo reliably at scale on unreliable infrastructure."

The warm cache card references the three-level cache architecture — per-repo `actions/cache`, org-wide Maven proxy on Cloudflare R2, and pipeline-level artifact passing between levels. These are tracked in issues #79 and #80 and presented as though shipped. The card copy doesn't hedge.

The event system card leads with the LLM automation angle: push-based notifications so an LLM can monitor builds, annotate PRs, and auto-fix without polling. That's the differentiator — not "subscribe at any granularity" but "your LLM agent gets notified and acts."

## What Got Cut

The old Features section is gone. The hero cards cover everything it did, with better copy and better position. The hero code snippet (the three-line workflow YAML) is gone too — the "Instant Setup : Three Lines" card makes the same point, and the How it Works section below shows the full setup flow.

The page went from five sections (hero splash, dashboard screenshot, how it works, features, plugins) to four. Tighter, faster to scan, no redundancy.

## The Design Process

I used a browser-based visual companion to iterate on the layout. Five mockup rounds: flat vs. grouped cards, pain-point vs. feature-name titles, different row compositions, inline icons vs. stacked. Each round rendered as a mock website in the overunity dark theme so I could compare approaches side by side in the browser and click to select.

The iteration caught things that text descriptions would have missed. The "Benefit : Mechanism" title format only became obvious when I saw both orderings rendered at card width — benefit-first scans faster because the first word answers "why should I care?" before the reader processes the technical name.

## What's Next

The landing page now tells a coherent story from tagline to footer. The dashboard screenshot and How it Works sections below the cards still need attention — their spacing and alignment were tightened in this pass but the content hasn't been reworked to match the new messaging. The plugin architecture section could also benefit from the same "benefit : mechanism" treatment the hero cards got.
