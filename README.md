# PC Builder AI Agent

A natural-language agent that recommends a complete PC component build
(CPU, GPU, motherboard, RAM, SSD, PSU, case, cooler) from a budget and an
intended use. Recommendations are produced by **rule-based compatibility
filtering, multi-factor scoring, and a greedy budget optimizer** — not by
free-form LLM choice. Forum signals from PTT PC_Shopping serve as evidence
with capped weight (0.20). An optional LLM hook can paraphrase the final
report but never modifies the build.

## Status

MVP — complete and reproducible end-to-end offline.

* All 492 tests pass (`uv run pytest`).
* A single command (`uv run python scripts/run_mvp_demo.py`) produces two
  full recommendations against bundled fixtures, with no external IO.
* See [`docs/final_checklist.md`](docs/final_checklist.md) for the
  go / no-go list and [`docs/project_scope.md`](docs/project_scope.md) for
  what's in vs. out of scope for this milestone.

## Key features

* **Rule-based core**: compatibility engine (sockets, RAM gen, PSU, GPU
  length, cooler clearance, M.2 slots, …) and 5-factor scoring (value +
  usage match + forum + budget fit + preference). LLM never picks parts.
* **Greedy budget builder** with a gaming-only upgrade pass that
  reinvests headroom into GPU → CPU → RAM → SSD without violating any
  compatibility rule or the budget cap.
* **PTT PC_Shopping pipeline** — crawler → parser (menu detection +
  alias normalisation) → reviewer (6-factor ForumScore). Crawler is
  never on the recommendation path; it's a background batch job.
* **CoolPC price provider** — injectable fetcher, rate-limited, listing
  cached in-memory. Effective price layer prefers fresh CoolPC over
  seed-fallback. Defensive **price anomaly checks** (`pricing/anomaly.py`)
  skip implausible prices and flag >40% seed divergences.
* **Natural-language UserProxy** parser — extracts budget, usage,
  preferences from Traditional Chinese free-text without an LLM.
* **Optional LLM explainer** — OpenAI-compatible client (works against
  a local vLLM endpoint), used only for paraphrasing. Falls back to
  rule-based rendering on any failure. Tests inject a `FakeLLMClient`.
* **Hermes-friendly background tasks** — `forum-update`, `price-update`
  expose a `TaskReport`. `pc-agent` ships **no scheduler** by design.
* **Offline MVP demo** — fixtures-only, end-to-end, no env required.

## System architecture (summary)

```
User input
  → UserProxy           parses free-text → UserRequirement
  → Researcher          loads components + effective prices from SQLite
  → Scoring             5-factor score per candidate
  → Builder             greedy fill + gaming upgrade pass
  → Compatibility       hard rule check on the assembled build
  → Explainer           rule-based renderer (LLM optional)
  → RecommendationReport

Background (never on recommend path):
  PTT / fixture → forum pipeline → parser → reviewer → forum_scores
  CoolPC / fixture → price update → component_prices
```

Full diagram + module boundaries: [`docs/architecture.md`](docs/architecture.md).

## Install

```bash
uv sync --extra dev
```

Requires Python 3.11+. No service dependencies — SQLite is stdlib.

## Seed the database

```bash
uv run python scripts/seed_db.py --db data/pc_agent.db
```

This populates the `components` table from `data/seed_components.yaml`
(42 components covering gaming + office + low-budget tiers) and creates
all other tables. The script is idempotent.

## MVP offline demo

Reproducible end-to-end run with **fixtures only**:

```bash
uv run python scripts/run_mvp_demo.py
# or, against a temporary DB / explicit output:
uv run python scripts/run_mvp_demo.py \
    --db /tmp/demo.db --output /tmp/demo.json --reset
```

The demo:

* uses bundled fixtures
  ([`examples/fixtures/coolpc_listing_sample.txt`](examples/fixtures/coolpc_listing_sample.txt),
  [`examples/fixtures/ptt_article_sample.html`](examples/fixtures/ptt_article_sample.html)),
* **does not connect to any external website** — no `coolpc.com.tw`,
  no `ptt.cc`,
* does not require any LLM env (`LOCAL_LLM_*`, `OPENAI_*`, `ANTHROPIC_*`),
* produces two recommendations (gaming 50k + office iGPU 30k) plus a
  structured JSON report.

Full walkthrough + expected output: [`docs/demo_guide.md`](docs/demo_guide.md).

## CLI usage

### Version

```bash
uv run pc-agent --version
```

### Recommend (JSON-driven)

```bash
uv run pc-agent recommend --db data/pc_agent.db \
  --requirement-json '{"budget_twd":50000,"usage":"gaming","raw_input":"..."}'
```

### Recommend (natural language)

```bash
uv run pc-agent recommend --db data/pc_agent.db \
  --requirement-text "預算 50000，主要玩 2K 遊戲，希望安靜一點，不要 RGB"

uv run pc-agent recommend --db data/pc_agent.db \
  --requirement-text "三萬 辦公 文書機"
```

### Recommend with LLM explainer (optional)

```bash
# Falls back to rule-based render on failure.
LOCAL_LLM_BASE_URL=http://localhost:8000/v1 \
LOCAL_LLM_MODEL=gpt-oss-120b \
uv run pc-agent recommend --db data/pc_agent.db \
    --requirement-text "預算 50000 gaming" \
    --llm-explainer
```

See [`docs/gx10_deployment_plan.md`](docs/gx10_deployment_plan.md) for
how the LLM endpoint is meant to be served.

### MVP demo

```bash
uv run python scripts/run_mvp_demo.py
```

### Forum update (background batch job)

```bash
# Dry-run: fetch + parse PTT, but do not write to DB.
uv run python scripts/update_forum_data.py --db data/pc_agent.db --pages 1 --dry-run

# Real run (rate-limited, public pages only).
uv run python scripts/update_forum_data.py --db data/pc_agent.db --pages 2
```

`pages` is clamped to `[1, 5]` to keep the crawler polite.

### Price update (CoolPC adapter)

```bash
# Direct CLI (prints PriceUpdateReport).
uv run python scripts/update_prices.py --db data/pc_agent.db --dry-run

# Through the background-task runner (prints a TaskReport).
uv run python scripts/run_background_job.py price-update \
    --db data/pc_agent.db --dry-run
```

### Background tasks

`pc-agent` ships **no scheduler**. The runner dispatches one job at a
time and prints a `TaskReport`:

```bash
uv run python scripts/run_background_job.py forum-update \
    --db data/pc_agent.db --pages 1 --alias-dict data/alias_dict.yaml

uv run python scripts/run_background_job.py price-update \
    --db data/pc_agent.db --dry-run
```

### Script exit-code contract

All three background-job CLIs (`update_forum_data.py`,
`update_prices.py`, `run_background_job.py`) follow the same rule:

* `0` — pipeline / task ran and `errors` is empty.
* `1` — pipeline / task ran but `errors` is non-empty (e.g. PTT or
  CoolPC unreachable).
* `2` — invalid invocation (bad argparse args, pages out of range).

`--dry-run` only skips DB writes; it does **not** disable network IO.
The only fully-offline runner is `scripts/run_mvp_demo.py`. Tests for
this contract live in [`tests/unit/test_script_exit_codes.py`](tests/unit/test_script_exit_codes.py).
Hermes contract: [`docs/hermes_integration.md`](docs/hermes_integration.md).

## Testing

```bash
uv run pytest
```

All tests run offline — no PTT, no CoolPC, no LLM, no GX10. See
[`docs/evaluation.md`](docs/evaluation.md) for the testing matrix.

## Important limitations

* **`scripts/run_mvp_demo.py` is the only command in this project that
  is guaranteed offline.** It is the canonical reproducible demo.
* **`forum-update` / `price-update` dry-runs still hit the network.**
  `--dry-run` only skips DB writes; PTT and CoolPC are still
  contacted. When PTT or CoolPC are unreachable, errors accumulate in
  the report and the script exits with code `1` (not `0`).
* **Real forum-update is a background task**, not part of real-time
  recommendation. The recommend path (`pc-agent recommend`) never
  crawls.
* **Price update is a background cache refresh**, not real-time
  scraping during recommendation. Once `component_prices` is populated,
  the recommend path only reads SQLite.
* **The LLM explainer is optional and has a rule-based fallback.** No
  default CLI invocation calls the LLM (`test_cli_recommend_default_does_not_use_llm`
  enforces this).
* **No real Hermes API binding**, no real GX10 deployment, no Bahamut
  crawler in this milestone. See [`docs/future_work.md`](docs/future_work.md).
* **CoolPC provider not validated against the real site at scale** — the
  parser is regex-based and the fetcher is rate-limited, but only the
  bundled fixture is exercised in CI.

## Future work

See [`docs/future_work.md`](docs/future_work.md). Highlights:

* Validate CoolPC provider against the real listing page at scale.
* Add a Bahamut crawler (forum signals beyond PTT).
* Add a real GX10 vLLM deployment for the local LLM explainer.
* Wire the background-task interface to a real Hermes scheduler.
* Web UI + multi-turn refinement.

## Layout

```
src/pc_agent/
  cli/            — Typer CLI entry point
  models/         — Pydantic v2 schemas
  db/             — SQLite Repository + seed
  compatibility/  — rule engine
  scoring/        — 5-factor scoring
  builder/        — greedy fill + gaming upgrade pass
  orchestrator/   — recommend(req, repo) flow
  agents/         — Researcher, Reviewer, Explainer, UserProxy
  crawler/        — PTT crawler (fixture-friendly)
  parser/         — alias dict + menu parser
  forum_pipeline/ — crawl → parse → review
  pricing/        — provider interface, CoolPC adapter, anomaly checks
  background/     — BackgroundTask + ForumUpdateTask / PriceUpdateTask
  llm/            — OpenAI-compatible client + FakeLLMClient

scripts/
  seed_db.py
  run_mvp_demo.py
  run_background_job.py
  update_forum_data.py
  update_prices.py
  recompute_forum_scores.py

docs/
  architecture.md           — full architecture
  demo_guide.md             — end-to-end walkthrough
  evaluation.md             — testing matrix
  project_scope.md          — in scope vs. out of scope
  future_work.md            — planned next steps
  gx10_deployment_plan.md   — local LLM hosting plan (not deployed)
  hermes_integration.md     — background-task contract
  final_checklist.md        — go / no-go list
  submission_summary.md     — one-pager for graders
  github_submission_steps.md — git init → push walkthrough

tests/
  unit/         — module-level tests
  integration/  — end-to-end (orchestrator CLI, MVP demo)

examples/
  fixtures/     — offline test data (CoolPC listing, PTT article)
  requirements/ — sample UserRequirement JSON
```
