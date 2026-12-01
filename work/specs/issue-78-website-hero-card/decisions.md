## D1: Hero layout — compact tagline + 9 cards in 3 themed rows

**Choice:** Replace the full-viewport hero splash with a compact two-line tagline + CTAs, followed by 9 feature cards in 3 rows of 3, each row with a theme label. Drop the existing 6-card Features section (redundant). Keep dashboard screenshot, How it Works, Plugin Architecture, and code snippet below.
**Alternatives:**
- Full-viewport splash (current) — too much content crammed into hero, buries the cards
- 6 flat cards — loses the narrative structure; reliability story not differentiated from capabilities
- 4 cards from issue copy — too few, drops eventing and cost/ease angles
**Rationale:** Three themed rows tell a story: why it's reliable → what you get → how you use it. 9 cards cover all value props. The row labels create visual hierarchy.
**Trade-offs:** More vertical space above the fold; the code snippet moves below the cards
**Sources:** Issue #78 hero card content, existing website/index.html feature cards
**Exploration:** deep-analysis (5 visual iterations in browser companion)
**Status:** captured

## D2: Card title format — benefit : mechanism

**Choice:** Each card title has two parts: benefit first (bold, primary text), then mechanism second (lighter subtitle) separated by a colon. Example: "Offline Builds : 3-Level Warm Cache".
**Alternatives:**
- Mechanism : benefit (e.g. "3-Level Warm Cache : Offline Builds") — more familiar dev-tool pattern but reader hits the technical name before understanding the value
- Single title only — loses the dual-read: scanners get the benefit, curious readers get the detail
**Rationale:** Benefit-first scans faster. The first words answer "why should I care?", the subtitle answers "how?"
**Trade-offs:** Slightly longer card headers; some benefit labels are less distinctive than mechanism names
**Sources:** Browser companion mockup comparison (card-subtitles.html)
**Exploration:** quick
**Status:** captured

## D3: Warm cache card — 3-level architecture as lead card

**Choice:** Lead card is "Offline Builds : 3-Level Warm Cache" referencing per-repo cache (#79), org Maven proxy (#80), and pipeline-level artifact passing. Positioned first in row 1.
**Alternatives:**
- Generic "Warm Cache" without levels — undersells the architecture
- Self-healing as lead card — doesn't emphasise offline builds enough
**Rationale:** The 3-level cache is the most distinctive technical differentiator. Making it the lead card immediately signals this isn't a wrapper around `actions/cache`.
**Trade-offs:** References features tracked in issues #79 and #80 as though shipped
**Sources:** Issue #79 (repo-level warm cache), Issue #80 (org Maven proxy), existing reactor.yml artifact passing
**Exploration:** quick
**Depends on:** D1 (layout), D2 (title format)
**Status:** captured

## D4: Tagline — two-line format, no hardcoded repo count

**Choice:** Line 1: "Build multi-repo reliably at scale on unreliable infrastructure." Line 2: "Free dashboards, build metrics, and self-healing CI. Zero infrastructure cost."
**Alternatives:**
- "Build 30 repos reliably..." — 30 is casehub-specific, not what overunity does generically
- Single line cramming both angles — too long, dilutes both messages
- "Build at scale reliably..." — loses the multi-repo specificity
**Rationale:** "multi-repo" describes the capability accurately. Two lines let each idea land independently. Line 1 is the hook (reliability). Line 2 is the qualifier (free, observable, self-healing).
**Trade-offs:** Second line may need wordsmithing during implementation
**Sources:** Issue #78 messaging, user feedback
**Exploration:** quick
**Status:** captured

## D5: Row themes

**Choice:** Row 1 "Why it's reliable" (accent-bordered cards), Row 2 "What you get", Row 3 "How you use it"
**Alternatives:**
- Unlabelled rows — loses the narrative; cards read as a flat list
- Two rows (reliability + everything else) — 6 cards can't fit eventing
**Rationale:** Three rows with labels tell a progressive story. Row 1 is the core pitch (reliability), row 2 is the payoff (dashboards, parallelism, any tool), row 3 is the adoption story (events, free, easy).
**Trade-offs:** 9 cards is more content than most landing page heroes
**Sources:** Visual companion iterations v2-v5
**Exploration:** quick
**Depends on:** D1 (layout)
**Status:** captured

## D6: Event system card — LLM-ready automation angle

**Choice:** Event card emphasises push-based notifications for LLM monitoring: PR annotations, auto-fix, no polling. Not just "subscribe at any granularity."
**Alternatives:**
- Generic eventing description — misses the differentiator
- Webhook-focused — too implementation-detail oriented
**Rationale:** LLM-driven CI monitoring is a novel angle that distinguishes overunity from every other CI tool. Push-based events enable automated PR annotations and fixes without polling the dashboard.
**Trade-offs:** May confuse readers unfamiliar with LLM-driven CI workflows
**Sources:** User feedback, existing watch-events.sh LLM-ready design
**Exploration:** quick
**Status:** captured

## D7: Dashboard card — list Turso in infrastructure

**Choice:** Dashboard card lists "Cloudflare, Turso, or GitHub Pages" as backend options.
**Alternatives:**
- Cloudflare + GitHub Pages only — omits Turso storage backend
**Rationale:** Turso is an active backend for build history and metrics storage. Including it shows the breadth of the zero-cost infrastructure story.
**Sources:** scripts/backends/storage/turso/backend.sh
**Exploration:** quick
**Status:** captured

## D8: Build tool card — emphasise plugin/extension architecture

**Choice:** "Any Build Tool" card leads with the drop-in plugin architecture, then lists supported tools. Not just a list of tool names.
**Alternatives:**
- List tools only — misses the extensibility story
- "6 Build Providers" (current) — too feature-catalog, doesn't convey that adding a provider is trivial
**Rationale:** The plugin architecture is the selling point — not "we support 6 tools" but "you can add your own in minutes."
**Sources:** scripts/providers/INTERFACE.md, user feedback
**Exploration:** quick
**Status:** captured
