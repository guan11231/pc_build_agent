# Architecture

This document describes the modules that make up `pc-agent`, how data
flows between them, and where the safety boundaries are drawn.

## Top-level diagram

```
                ┌─────────────────────────────────────────────┐
                │              RECOMMEND PATH                 │
                │     (synchronous, offline-after-seed)       │
                │                                             │
   user text →  │  UserProxy → Researcher → Scoring →         │
                │  Builder → Compatibility → Explainer →      │
                │  RecommendationReport                       │
                └─────────────────────────────────────────────┘
                              ▲              │
                              │ reads        │ (optional)
                              │              ▼
              ┌──────────────────┐        ┌────────────────┐
              │   SQLite (Repo)  │        │  LLM adapter   │
              │  - components    │        │ (OpenAI-compat │
              │  - prices        │        │  client, e.g.  │
              │  - forum_posts   │        │  vLLM @ GX10)  │
              │  - forum_scores  │        └────────────────┘
              │  - builds        │           paraphrase only
              └──────────────────┘
                       ▲
                       │ writes  (never during recommend)
                       │
   ┌───────────────────┴────────────────────────┐
   │              BACKGROUND TASKS              │
   │                                            │
   │  PTT / fixture  →  ForumPipeline →         │
   │                    parser  →  Reviewer  →  │
   │                    forum_scores            │
   │                                            │
   │  CoolPC / fixture → PriceUpdate →          │
   │                     anomaly check →        │
   │                     component_prices       │
   └────────────────────────────────────────────┘
```

Two distinct paths share **only** the SQLite database:

* **Recommend path** — runs in the user's CLI process. It reads from
  SQLite, never writes to forum or price tables, never opens a socket.
* **Background tasks** — separate processes (Hermes-friendly). They
  populate SQLite. They are explicitly **not** part of the recommend
  path; an import-hygiene test (`tests/integration/test_orchestrator_cli.py`)
  forbids `pc_agent.crawler`, `pc_agent.parser`, `pc_agent.background`,
  `pc_agent.forum_pipeline`, and HTTP libs in orchestrator modules.

## Module reference

### `cli/` — Typer entry point
* `cli/main.py` exposes `pc-agent --version` and `pc-agent recommend`.
* The `recommend` subcommand accepts JSON, a JSON file, or natural-language
  text (delegated to `UserProxy`). `--llm-explainer` opt-in switches to
  the LLM adapter, with rule-based fallback on failure.

### `models/` — Pydantic v2 schemas
* Discriminated `ComponentSpec` union (CPU / GPU / MB / RAM / SSD / PSU
  / case / cooler) with per-kind fields.
* `UserRequirement`, `Build`, `CompatibilityReport`,
  `RecommendationReport`, `Evidence`, `ForumPost`, `ForumComment`,
  `ForumScore`, `ExtractedBuild`. All `extra="forbid"`.

### `db/` — SQLite Repository
* `seed_db(path)` creates tables and seeds 42 components from
  `data/seed_components.yaml`. Idempotent.
* `Repository` wraps stdlib `sqlite3`, surfaces typed `Component`,
  `PriceRecord`, `ForumPost`, etc.
* `get_effective_price_for_component` returns the best price under a
  fresh/stale rule: fresh CoolPC → fresh other source → `seed_fallback`.
  The recommend path reads only through this method.

### `agents/userproxy.py` — natural-language → `UserRequirement`
* Rule-based parser (regex + keyword matching). Reads
  Traditional Chinese phrases like `預算 50000`, `三萬`, `主要玩遊戲`,
  `辦公`, `不要 RGB`, `含螢幕`, `安靜`. Output is a fully-typed
  `UserRequirement`.
* Errors out cleanly when budget or usage can't be parsed; CLI surfaces
  a non-zero exit and a human-readable message.

### `agents/researcher.py` — DB → candidate pool
* For each `ComponentType`, fetches components from SQLite and attaches
  their `EffectivePrice`. No filtering by compatibility here — that's
  the engine's job.
* **Strictly no network, no LLM imports** (enforced by test).

### `compatibility/` — hard rules
* Socket match (CPU ↔ MB), RAM gen (RAM ↔ MB), RAM slot count,
  PSU wattage headroom, GPU length ↔ case clearance, cooler height ↔
  case, cooler socket support ↔ CPU, M.2 slot count ↔ SSD,
  form-factor compatibility (MB ↔ case).
* Emits a `CompatibilityReport` with rule statuses; a single
  `critical_error=True` row means the build is rejected before scoring.

### `scoring/` — 5-factor weighted score
* `value` (0.35), `usage_match` (0.25), `forum` (0.20, capped),
  `budget_fit` (0.15), `preference` (0.05).
* All factors normalised to [0, 1]. `forum` reads from
  `forum_scores.final_forum_score`; absent rows give 0.

### `builder/` — greedy fill + gaming upgrade
* Greedy budget builder picks one component per type by score, subject
  to compatibility, within the budget cap.
* `usage=gaming` builds finishing below 85% of budget trigger an
  **upgrade pass**: GPU → CPU → RAM → SSD swaps, supported by a PSU
  bump only when needed. Non-regression guards on tier / VRAM /
  cores·threads / capacity / speed. Bounded to 5 iterations.
* Office builds are intentionally not upgraded — extra budget is left
  as headroom with an explanatory note.

### `orchestrator/` — `recommend(req, repo, llm_client=None)`
* The thin top-level flow: UserProxy/JSON → Researcher → Scoring →
  Builder → Compatibility → Explainer.
* Budget-range gate enforces `[20_000, 150_000)` TWD; rejects under
  floor / over ceiling with an `OrchestratorError`.

### `agents/explainer.py` — rule-based renderer
* Builds `RecommendationReport.per_item_explanation`, attaches
  `Evidence` (price source + forum_comment for high-confidence forum
  rows), and renders text for the CLI.
* Falls through to a per-item "sample seed price" disclaimer when no
  fresh price record is available.

### `llm/` — optional LLM adapter
* `OpenAICompatibleLLMClient` targets any OpenAI-compatible endpoint
  (the GX10 vLLM server is the intended host). Connect timeout, request
  timeout, single retry. **No real API calls in tests.**
* `FakeLLMClient(canned_text=...)` is injected in tests.
* `agents/llm_explainer.py` consumes the rule-based report and asks the
  LLM to paraphrase the summary. Never mutates `Build` or
  `CompatibilityReport`. Failures fall back to rule-based render.

### `crawler/` — PTT crawler (fixture-friendly)
* `PttCrawler.parse_index_html` and `parse_article_html` are pure HTML
  parsers — they never touch the network. The real fetcher is
  `PttCrawler.fetch(url)` (stdlib `urllib`, rate-limited), called only
  by the background pipeline.
* Tests inject HTML strings directly.

### `parser/` — alias dictionary + menu extractor
* `data/alias_dict.yaml` maps brand/model aliases to canonical component
  IDs. `load_alias_dict` reads it; `parse_post` extracts menu lines
  from a `ForumPost` body using regex + alias normalisation.
* Output is an `ExtractedBuild` (component IDs + raw spans), persisted
  by the pipeline.

### `reviewer/` — ForumScore
* 6-factor score per component:
  positive / negative / controversy / evidence_count / recency / final.
* Handles negation stripping (`不推` doesn't dual-count as push + arrow).
* Recomputes `forum_scores` from `forum_comments` + `extracted_builds`.

### `forum_pipeline/` — crawl → parse → review
* `update_forum_data(repo, pages, dry_run)` orchestrates the three
  stages, accumulating per-stage counts + errors into a
  `PipelineReport`. Network failures don't crash the pipeline.

### `pricing/` — providers, effective price, anomaly check
* `PriceProvider` ABC + `DummyPriceProvider` test double.
* `CoolPCPriceProvider` — stdlib `urllib`, custom UA, rate-limited
  (2 s default), in-memory listing cache, regex price parser.
* `pricing/anomaly.py` — defensive checks between matcher and DB:
  implausible price → skip; weak name overlap → skip; >40% seed
  divergence → warn but still upsert. See [`evaluation.md`](evaluation.md)
  for the rule table.
* `update_component_prices` returns `PriceUpdateReport` with
  `matched / upserted / unmatched / skipped / warning_count`.

### `background/` — `BackgroundTask` + jobs
* `BackgroundTask` is a template-method base: `run()` times execution
  and packages errors; `_execute()` is the task body. Subclasses:
  `ForumUpdateTask`, `PriceUpdateTask`. Each returns a `TaskReport`
  (success/error counts + human-readable message).
* `CronRunner` is a thin dispatcher used by
  `scripts/run_background_job.py`. **No scheduling**; that's the
  operator's choice (Hermes / cron / systemd timer).
* Contract for Hermes is [`docs/hermes_integration.md`](hermes_integration.md).

## Data flow examples

### Recommend a gaming build

```
"預算 50000 gaming"
  → UserProxy → UserRequirement(budget_twd=50000, usage=gaming)
  → Researcher → 42 components + their EffectivePrice (coolpc / seed)
  → Scoring → per-component score
  → Builder → greedy fill → upgrade pass on GPU/CPU/RAM/SSD
  → Compatibility → CompatibilityReport (critical=0)
  → Explainer → RecommendationReport + render_text → stdout
```

### Background `price-update`

```
scripts/run_background_job.py price-update --db ...
  → PriceUpdateTask.run()
    → CoolPCPriceProvider.fetch_listing() (real urllib, or fixture)
    → update_component_prices(repo, provider)
      → for each component:
          fetch → match → anomaly verdict → upsert | skip | warn
    → repo.upsert_component_price() x N
  → TaskReport(json) on stdout
```

### Background `forum-update`

```
scripts/update_forum_data.py --pages 2
  → PttCrawler.fetch_index(page) x 2 (rate-limited)
  → PttCrawler.parse_article(html)
  → repo.upsert_forum_post / upsert_forum_comment
  → parse_post → ExtractedBuild → repo.upsert_extracted_build
  → recompute_forum_scores(repo, alias_dict)
  → PipelineReport(json)
```

## Boundaries that must not be crossed

| Boundary | Enforced by |
|---|---|
| Recommend path never imports crawler/parser/forum/background/LLM SDKs | `test_agents_and_orchestrator_have_no_forbidden_imports` |
| `pricing/anomaly.py` stays pure (no DB/network/LLM/crawler) | `test_pricing_anomaly_has_no_forbidden_imports` |
| LLM explainer never mutates `Build` / `CompatibilityReport` | `test_llm_explainer.py` |
| LLM failure falls back to rule-based render | `test_cli_recommend_llm_explainer_falls_back_*` |
| No real PTT / CoolPC in tests | All providers / crawlers take injectable fetchers |
| `LOCAL_LLM_*` env not required for default CLI / demo | `test_cli_recommend_default_does_not_use_llm`, `test_demo_does_not_require_llm_env` |
| Demo doesn't open sockets | `test_demo_does_not_call_real_ptt_or_coolpc` patches `urlopen` + `socket.connect` |
