---
layout: post
title: "Federated Dashboard — One View Across Every Org"
date: 2026-12-06
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [dashboard, federation, cloudflare, multi-org]
series: issue-101-federated-dashboard-views
---

# Federated Dashboard — One View Across Every Org

No existing CI dashboard does this. Jenkins shows one org's builds. GitHub Actions shows one repo's runs. CircleCI, the same. A developer working across multiple orgs opens multiple dashboards. I wanted to fix that — one static HTML page that aggregates builds from any number of Cloudflare Workers, across any number of orgs, with zero additional infrastructure.

## What was already there

Issue #95 (multi-topology dashboard) had already landed the within-Worker pieces: URL path routing (`/t/{id}/`, `/org/{org}/summary`), KV scoping, self-registration, and a pages-based dashboard with an org landing page. Each Worker could already serve multiple topologies within a single org. The question was how to get the dashboard to read from *multiple Workers*.

## The aggregator that wasn't

The initial design proposed a server-side aggregator Worker — a caching proxy that sits between the dashboard and the leaf Workers, presents a unified API, and handles CORS. We spent time on this before I realised it wasn't needed. Every Worker already returns `Access-Control-Allow-Origin: *`. The browser can fetch directly. N fetches every 30 seconds is trivial load. The aggregator was solving a problem that didn't exist.

Dropping it simplified the design from three phases to two and eliminated an entire deployment artifact. Sometimes the right architecture is the one you don't build.

## Self-describing Workers

The dashboard needs pipeline topology to render the pipeline visualization during drill-down. For a local dashboard, it loads `pipeline.yaml` from its own origin. For a remote Worker, that file doesn't exist at the dashboard's URL.

The fix: each Worker stores its `pipeline.yaml` content on init and serves it via `GET /topology`. Two additions — `init-dashboard.py` reads the raw YAML file and includes it in the init payload; the Worker stores it in KV and serves it on request. Five-minute cache, one extra KV key per topology, 404 for pre-existing Workers. The dashboard parses it with js-yaml, which it already has loaded.

![Federated dashboard architecture](images/federated-dashboard-architecture.svg)

## The sources landing page

When `dashboard-sources.json` lists multiple Worker URLs, the dashboard shows a sources landing page instead of the single-topology view. A flat grid of all topologies from all configured sources, each card labeled with its source org. Toggleable filter pills at the top — same visual pattern as the event log chips — with state persisted to localStorage.

The card grid reuses the existing topology card rendering from #95's org landing page. The source label is the only new visual element per card. Click a card and the dashboard fetches topology and progress from that card's Worker URL, then renders the full pipeline view with history, charts, and event log — identical to the existing topology focus view.

```json
{
  "sources": [
    {"id": "casehubio", "url": "https://casehubio-ci.workers.dev", "org": "casehubio", "label": "casehub"},
    {"id": "oss", "url": "https://oss-builds.workers.dev", "org": "default", "label": "OSS"}
  ]
}
```

## Comparative analytics

The interesting part. With data from multiple sources, the dashboard can compare build health across projects — something no CI tool does natively.

A rankings table sorted by pass rate shows every topology with its source, average build duration, flaky test rate, and trend (computed from the last 10 builds: recent 5 vs previous 5). Overlay charts plot build duration, test count, and flaky tests with one line per topology, colour-coded by source. All data comes from the history arrays in each source's `/progress` response — no additional Worker endpoints needed.

This turns the federated dashboard from "see all your builds" into "understand your build portfolio." Which project is degrading? Which one has the worst flaky rate? Where should you invest CI time? The data was always there in each Worker; federation surfaces it in one view.

## The deployment story

A federated dashboard is four static files on GitHub Pages: the HTML, two JS bundles, and the JSON config. No server, no Worker, no cost. Add a source by editing one JSON file and pushing. The existing Workers don't need to know about the dashboard — they just serve their data to any browser that asks.

This is the same zero-infrastructure pattern that runs through the whole project. Free-tier Cloudflare Workers for storage, GitHub Pages for hosting, GitHub Actions for compute. The federated dashboard adds a cross-org layer without adding a bill.
