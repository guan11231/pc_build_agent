# Submission Summary

## Project title

**PC Builder AI Agent** — a natural-language agent that recommends a
complete PC component build from a budget and intended use.

## Overview

`pc-agent` takes a free-text Chinese request such as
`"預算 50000，主要玩 2K 遊戲，希望安靜一點，不要 RGB"` and returns a
fully-specified 8-part build (CPU, GPU, motherboard, RAM, SSD, PSU,
case, cooler) along with per-component evidence and a compatibility
report. Recommendations are produced by **rule-based compatibility
filtering, multi-factor scoring, and a greedy budget optimizer** — not
by free-form LLM choice. Forum signals (PTT PC_Shopping) are factored
in at capped weight (0.20). An optional LLM hook can paraphrase the
final report but never modifies the build.

## Problem solved

Buying a PC in Taiwan today involves cross-referencing spec sheets,
compatibility quirks (socket / RAM gen / wattage / form factor / GPU
length / cooler clearance / M.2 slots), and forum reputation. Users
without time or expertise either over-pay or pick parts that don't fit
together. `pc-agent` automates that comparison while keeping the
decisions **explainable** — every chosen component comes with an
`Evidence` trail (price source + forum score, when relevant) and a
compatibility report that lists every rule that fired.

## MVP features completed

| Layer | Delivered |
|---|---|
| Input | Natural-language UserProxy (Traditional Chinese, rule-based, LLM fallback only for missing fields) |
| Catalog | SQLite repository, 42 seed components (`data/seed_components.yaml`), idempotent seeding |
| Compatibility | Hard-rule engine (socket / RAM gen / RAM slots / PSU watts / GPU length / cooler / case form factor / M.2) |
| Scoring | 5-factor weighted (value 0.35, usage_match 0.25, forum 0.20, budget_fit 0.15, preference 0.05) |
| Builder | Greedy budget fill + gaming-only upgrade pass (GPU → CPU → RAM → SSD; PSU only as supporting swap; non-regression guards; ≤5 iterations) |
| Forum signal | PTT crawler + parser + 6-factor `ForumScore` reviewer (positive / negative / controversy / evidence_count / recency / final), negation-aware |
| Pricing | `PriceProvider` interface, `CoolPCPriceProvider` (rate-limited, polite, no login bypass), `EffectivePrice` (fresh / stale / seed_fallback), defensive `pricing/anomaly.py` checks |
| Background tasks | `BackgroundTask` template-method + `ForumUpdateTask` / `PriceUpdateTask`, JSON `TaskReport`; no scheduler shipped (Hermes-friendly) |
| LLM (optional) | OpenAI-compatible client (vLLM-friendly), `FakeLLMClient` for tests, rule-based fallback on any failure |
| Output | Rule-based explainer renders text + JSON; `RecommendationReport` carries `Evidence` per component |
| Demo | One-shot offline demo (`scripts/run_mvp_demo.py`) covering all six pipeline stages against bundled fixtures |
| Tests | **492 tests pass**, all offline, ~37 seconds |

## System architecture (summary)

```
User input
  → UserProxy           parses free-text → UserRequirement
  → Researcher          loads components + effective prices from SQLite
  → Scoring             5-factor score per candidate
  → Builder             greedy fill + gaming upgrade pass
  → Compatibility       hard-rule check on the assembled build
  → Explainer           rule-based renderer (LLM optional)
  → RecommendationReport

Background (never on recommend path):
  PTT / fixture → forum pipeline → parser → reviewer → forum_scores
  CoolPC / fixture → price update → component_prices
```

Full module-by-module description: [`docs/architecture.md`](architecture.md).

## How to run the offline demo

```bash
# 1. Install deps (Python 3.11+ and uv required).
uv sync --extra dev

# 2. Run the end-to-end offline demo.
uv run python scripts/run_mvp_demo.py
```

The demo:

* uses bundled fixtures
  ([`examples/fixtures/coolpc_listing_sample.txt`](../examples/fixtures/coolpc_listing_sample.txt),
  [`examples/fixtures/ptt_article_sample.html`](../examples/fixtures/ptt_article_sample.html)),
* **does not** connect to PTT / CoolPC,
* **does not** require any LLM env (`LOCAL_LLM_*`, `OPENAI_*`, etc.),
* produces a gaming 50k + an office iGPU 30k recommendation,
* writes a structured JSON report to `outputs/demo_report.json` (or
  `--output /path/to/file`).

For a clean run with explicit paths:

```bash
uv run python scripts/run_mvp_demo.py \
    --db /tmp/demo.db --output /tmp/demo.json --reset
```

Full walkthrough + expected output:
[`docs/demo_guide.md`](demo_guide.md).

## How to run tests

```bash
uv run pytest
```

Expected: `492 passed in ~37s`. Every test runs offline — no PTT, no
CoolPC, no LLM, no GX10. Test inventory by file:
[`docs/evaluation.md`](evaluation.md).

## What is intentionally not implemented yet

Not bugs — deferred decisions. See
[`docs/project_scope.md`](project_scope.md) for rationale.

* Real CoolPC bulk crawl (provider works against fixture; staged
  real-site validation deferred).
* Bahamut (巴哈姆特) forum crawler.
* Real GX10 vLLM deployment (plan documented in
  [`docs/gx10_deployment_plan.md`](gx10_deployment_plan.md); nothing
  deployed today).
* Real Hermes API binding (background-task contract documented in
  [`docs/hermes_integration.md`](hermes_integration.md); scheduler
  integration is the operator's job).
* Web UI.
* Multi-turn refinement / conversational follow-ups.
* Full e-commerce price comparison (PChome, momo, Shopee, …).
* Knowledge graph or vector database for component normalisation.
* Real-time inventory / stock status.

## Important limitations

* **`scripts/run_mvp_demo.py` is the only command that is guaranteed
  offline.** It is the canonical reproducible run.
* **`forum-update` / `price-update` `--dry-run` still hit the
  network.** `--dry-run` only skips DB writes; PTT and CoolPC are
  still contacted. When they are unreachable the report's `errors`
  field is populated and the script exits with code `1` (not `0`).
* **Real forum-update is a background task**, not part of real-time
  recommendation. The recommend path (`pc-agent recommend`) never
  crawls.
* **Price update is a background cache refresh**, not real-time
  scraping during recommendation. Once `component_prices` is
  populated, the recommend path only reads SQLite.
* **The LLM explainer is optional and has a rule-based fallback.** The
  default CLI invocation never calls the LLM
  (`test_cli_recommend_default_does_not_use_llm` enforces this).
* **No real Hermes API binding, no real GX10 deployment, no Bahamut
  crawler** in this milestone. See
  [`docs/future_work.md`](future_work.md).
* **CoolPC provider not validated against the real site at scale** —
  the parser is regex-based and the fetcher is rate-limited, but only
  the bundled fixture is exercised in CI.
* **Hermes does not make final recommendation decisions** — the
  background-task contract is one-way (Hermes triggers a job;
  `pc-agent` returns a `TaskReport`).

### Exit-code contract (background-job CLIs)

All three background-job scripts (`update_forum_data.py`,
`update_prices.py`, `run_background_job.py`) follow the same rule:

| Exit | Meaning |
|---|---|
| `0` | pipeline / task ran and `errors` is empty (`success=True`) |
| `1` | pipeline / task ran but reported errors (`success=False`) |
| `2` | invalid invocation (bad args, pages out of range) |

Enforced by 16 tests in
[`tests/unit/test_script_exit_codes.py`](../tests/unit/test_script_exit_codes.py).

## Future work

Top priorities (full list in
[`docs/future_work.md`](future_work.md)):

1. Stage real-site CoolPC validation with explicit operator approval.
2. Add a Bahamut crawler (mirroring the PTT pipeline structure).
3. Stand up a GX10 vLLM endpoint and run the
   `--llm-explainer` integration with a real model.
4. Wire `scripts/run_background_job.py` into a real Hermes schedule.
5. Web UI + multi-turn refinement.

## Reproducibility checklist (one-screen view)

```bash
uv sync --extra dev                          # install
uv run pytest                                # 492 passed
uv run python scripts/run_mvp_demo.py        # end-to-end offline
uv run pc-agent --version                    # 0.1.0.dev0
```

If those four commands succeed in your environment, the MVP is in a
deliverable state. The full hand-off checklist is in
[`docs/final_checklist.md`](final_checklist.md).
