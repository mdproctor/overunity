# Hero Card Redesign — Fast Reliable Builds on Unreliable Infrastructure

**Issue:** #78
**Branch:** issue-78-website-hero-card
**Date:** 2026-12-01

## Summary

Replace the full-viewport hero splash and redundant Features section with a
compact two-line tagline followed by 9 feature cards in 3 themed rows. Each
card uses a "Benefit : Mechanism" title format. The warm cache / offline
builds story leads.

## Tagline

```
Build multi-repo reliably at scale on unreliable infrastructure.
Free dashboards, build metrics, and self-healing CI. Zero infrastructure cost.
```

Line 1 is the hook (reliability). Line 2 qualifies (free, observable,
self-healing). "reliably" is accent-highlighted as it is today.

## Card Grid

### Row 1 — "Why it's reliable" (accent left-border)

| # | Title | Subtitle | Body |
|---|-------|----------|------|
| 1 | Offline Builds | 3-Level Warm Cache | Per-repo cache restores in seconds. Org-wide Maven proxy eliminates Central entirely. Pipeline cache passes artifacts between levels. After first run: zero network. |
| 2 | Auto-Repair | Self-Healing Builds | Corrupt JARs, CDN 503s, Maven Central 429s — classified, repaired, retried automatically. Only real code errors stop the build. |
| 3 | No Wasted Runs | Fail Fast, Resume Smart | Code errors stop immediately. Infrastructure errors auto-repair and resume from where they failed. No manual re-runs. |

### Row 2 — "What you get"

| # | Title | Subtitle | Body |
|---|-------|----------|------|
| 4 | Full Visibility | Free Live Dashboard | Real-time pipeline viz — per-repo status, test counts, timing, LOC. Cloudflare, Turso, or GitHub Pages, zero cost. |
| 5 | Fast Builds | Parallel Pipelines | Dependency-aware levels. Repos at the same depth build simultaneously. Topological sort into optimal parallel execution. |
| 6 | Your Stack | Plugin Architecture | Drop-in extension system — Maven, npm, Gradle, Rust, .NET, custom. Add your own provider in minutes. |

### Row 3 — "How you use it"

| # | Title | Subtitle | Body |
|---|-------|----------|------|
| 7 | LLM-Ready | Event System | Push-based notifications at any granularity. LLMs monitor builds and act — PR annotations, auto-fix, no polling. Webhook, KV, or GitHub Artifacts. |
| 8 | Free Forever | Zero Infrastructure Cost | GitHub Actions free runners + Cloudflare free tier. No servers, no subscriptions, no per-seat pricing. |
| 9 | Instant Setup | Three Lines to Start | One workflow file, one config file, push. No agents, no plugins to install, no infrastructure to provision. |

## Page Structure After

```
NAV
HERO
  tagline (two lines)
  CTAs (Get Started, View on GitHub)
  9 cards in 3 × 3 grid with row labels
DASHBOARD SCREENSHOT (unchanged)
HOW IT WORKS — 3 steps (unchanged)
PLUGIN ARCHITECTURE — 4 plugin cards + zero-cost callout (unchanged)
FOOTER (unchanged)
```

The existing Features section (`<section id="features">`) is removed — the
hero cards now serve that purpose.

The hero code snippet (3-line workflow YAML) is removed from the hero.
The "Three Lines to Start" card in row 3 already makes the ease-of-adoption
point, and the "How it Works" section below shows the full setup flow.

## HTML Changes

### Hero section (`<section class="hero">`)

- Remove `min-height: 100vh` — no longer a full-viewport splash.
- Remove the `<ul class="hero-points">` bullet list.
- Remove the `<div class="hero-code">` terminal block.
- Keep: logo, tagline h1, subtitle paragraph, CTA buttons.
- Add: `<div class="hero-cards">` containing 3 `<div class="hero-card-row">`
  elements, each with a row label and 3 cards.

### Card markup

```html
<div class="hero-card-row">
  <div class="row-label">Why it's reliable</div>
  <div class="hero-card-grid">
    <div class="hero-card hero-card--lead">
      <div class="hero-card-icon"><!-- icon --></div>
      <h3 class="hero-card-title">
        Offline Builds
        <span class="hero-card-subtitle">3-Level Warm Cache</span>
      </h3>
      <p>Per-repo cache restores in seconds...</p>
    </div>
    <!-- cards 2, 3 -->
  </div>
</div>
```

### CSS additions

- `.hero-card-row` — contains label + grid.
- `.hero-card-grid` — `display: grid; grid-template-columns: repeat(3, 1fr); gap: 1.5rem;`
- `.hero-card` — same styling as existing `.feature` cards (surface bg, border, border-radius: 12px, padding: 1.75rem).
- `.hero-card--lead` — adds `border-left: 2px solid var(--accent)`.
- `.hero-card-title` — primary text in `var(--text)`.
- `.hero-card-subtitle` — `color: var(--text-secondary); font-weight: 400; font-size: 0.85em;` after a ` : ` separator in `var(--accent)`.
- `.row-label` — mono font, small uppercase, accent color, letter-spacing.
- Responsive: at `max-width: 768px`, grid collapses to `1fr`.

### Sections removed

- `<section id="features">` — entire section deleted. The `#features` anchor
  in the nav should be updated to point at the hero cards or removed.

### Nav update

- Change `<a href="#features">Features</a>` to point at the hero card area
  or remove it (the cards are immediately visible below the tagline).

## Content Notes

- No hardcoded repo counts ("30 repos"). The capability is generic.
- Warm cache card references 3 levels as though shipped (#79, #80).
- Event system card emphasises LLM-driven automation (PR annotations,
  auto-fix via push notifications) — not generic webhook subscription.
- Dashboard card lists Turso alongside Cloudflare and GitHub Pages.
- Build tool card leads with "plugin architecture" / "extension system",
  then lists supported tools.

## Testing

- Visual inspection in browser at multiple breakpoints (desktop, tablet, mobile).
- Verify nav anchor still works after Features section removal.
- Verify no broken internal links.
- Check card text doesn't overflow on narrow viewports.

## References

- Issue #78 — hero card content and messaging
- Issue #79 — repo-level warm cache (per-repo `actions/cache`)
- Issue #80 — org-level Maven proxy (Cloudflare Worker + R2)
- `website/index.html` — current hero and features sections
- `website/style.css` — existing design system variables and card styles
- `scripts/providers/INTERFACE.md` — plugin architecture contract
- `scripts/backends/events/INTERFACE.md` — event system contract
- `scripts/backends/storage/turso/` — Turso storage backend
- Browser companion mockups v1–v5 (`.hortora/brainstorm/`)
