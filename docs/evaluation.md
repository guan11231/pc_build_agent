# Evaluation Plan

This document records what the project guarantees today and how each
guarantee is enforced. It exists so a reviewer can answer the question
"is this correct?" without re-reading the entire codebase.

## Quality dimensions

| Dimension | Question | Covered? |
|---|---|---|
| 1. Compatibility correctness | Are the parts physically + electrically compatible? | Yes — `compatibility/` engine + `test_compatibility.py` |
| 2. Budget fit | Does the build stay under the budget cap and use it sensibly? | Yes — `builder/` + `test_builder.py`, `test_builder_upgrade.py`, orchestrator tests |
| 3. Price source handling | Does the system surface where each price comes from? | Yes — `EffectivePrice` + explainer disclaimers; tested in `test_repository.py`, `test_orchestrator_cli.py`, `test_mvp_demo.py` |
| 4. ForumScore influence | Does forum signal change outcomes without dominating them? | Yes — weighted at 0.20; tested in `test_scoring.py`, `test_reviewer.py` |
| 5. Natural-language parsing | Can the system extract budget/usage/preferences from free text? | Yes — `agents/userproxy.py` + 52 tests in `test_user_proxy.py` |
| 6. Recommendation explanation quality | Is the output understandable to a human? | Partially — rule-based `render_text` is unit-tested; LLM paraphrase is optional with fallback |
| 7. Offline demo reproducibility | Does the demo run without external services? | Yes — `test_mvp_demo.py` (12 tests, patches urllib + socket) |
| 8. No accidental network in recommend path | Is the recommend pipeline truly offline-after-seed? | Yes — `test_agents_and_orchestrator_have_no_forbidden_imports` |
| 9. Defensive price handling | Do bad listings get rejected before they break recommendations? | Yes — `pricing/anomaly.py` + `test_price_anomaly.py` (29 tests) |
| 10. LLM safety | Does LLM never modify the build? Does it fall back on failure? | Yes — `agents/llm_explainer.py` + `test_llm_explainer.py`, `test_cli_recommend_llm_explainer_falls_back_*` |

## Test inventory (492 tests)

| File | Tests | What it covers |
|---|---|---|
| `tests/unit/test_compatibility.py` | 19 | Hard rules (socket, RAM gen, PSU, GPU length, cooler, M.2, form factor) |
| `tests/unit/test_scoring.py` | 20 | 5-factor weighted scoring + forum weight cap |
| `tests/unit/test_builder.py` | 21 | Greedy fill, budget cap, type coverage |
| `tests/unit/test_builder_upgrade.py` | 24 | Gaming upgrade pass: GPU → CPU → RAM → SSD; non-regression on tier / VRAM / cores / capacity |
| `tests/unit/test_repository.py` | 35 | SQLite CRUD, `EffectivePrice` (fresh/stale/seed_fallback), idempotent upserts |
| `tests/unit/test_ptt_crawler.py` | 16 | PTT HTML parsing (index + article + comments), negation handling |
| `tests/unit/test_parser_regex.py` | 11 | Menu line extraction |
| `tests/unit/test_alias_normalizer.py` | 12 | Alias → component-id mapping |
| `tests/unit/test_reviewer.py` | 54 | 6-factor ForumScore: positive/negative/controversy/evidence/recency/final |
| `tests/unit/test_forum_pipeline.py` | 18 | crawl → parse → review orchestration, error accumulation |
| `tests/unit/test_pricing_provider.py` | 13 | `PriceProvider` ABC + `DummyPriceProvider` contract |
| `tests/unit/test_coolpc_provider.py` | 22 | CoolPC listing parser, rate-limiting, matching, fixture-driven |
| `tests/unit/test_price_update_pipeline.py` | 16 | End-to-end pipeline (fixture provider), error accumulation, dry-run, CLI |
| `tests/unit/test_price_anomaly.py` | 29 | Anomaly rules: implausible, weak name, >40% divergence; integration with update pipeline |
| `tests/unit/test_user_proxy.py` | 52 | NL → UserRequirement; budget, usage, peripherals, preferences; LLM fallback |
| `tests/unit/test_background_tasks.py` | 21 | `BackgroundTask` lifecycle, `TaskReport`, `CronRunner` |
| `tests/unit/test_llm_adapter.py` | 18 | `OpenAICompatibleLLMClient` shape, FakeLLMClient, no real network |
| `tests/unit/test_llm_explainer.py` | 7 | LLM paraphrase doesn't mutate build; falls back on failure |
| `tests/unit/test_researcher.py` | 7 | Candidate pool building, effective price attachment |
| `tests/unit/test_models.py` | 20 | Pydantic schemas round-trip, discriminated union, validators |
| `tests/unit/test_cli.py` | 1 | `pc-agent --version` |
| `tests/unit/test_script_exit_codes.py` | 16 | Exit-code contract for `update_forum_data.py` / `update_prices.py` / `run_background_job.py`: `0`/`1`/`2` on success/errors/bad-CLI |
| `tests/integration/test_orchestrator_cli.py` | 28 | Full pipeline + Typer CLI; budget gates; NL → recommend; LLM fallback paths |
| `tests/integration/test_mvp_demo.py` | 12 | `scripts/run_mvp_demo.py` end-to-end, no socket, no LLM env, JSON shape |

## Things explicitly NOT tested

* Real PTT HTTP (only injected HTML).
* Real CoolPC HTTP (only injected fixture text).
* Real LLM endpoints (only `FakeLLMClient` + monkeypatched factories).
* Real Hermes scheduling (the contract document exists; integration is
  the operator's job).
* Real GX10 deployment.
* Bahamut crawler (not implemented).
* Browser / UI rendering (no Web UI).

These are intentional gaps; see [`project_scope.md`](project_scope.md)
and [`future_work.md`](future_work.md).

## Running the evaluation

```bash
# Full suite. ~30 s on a modern laptop. Should print "492 passed".
uv run pytest

# Sanity: the end-to-end demo against fixtures.
uv run python scripts/run_mvp_demo.py

# Optional: just the anomaly + demo tests.
uv run pytest tests/unit/test_price_anomaly.py tests/integration/test_mvp_demo.py
```

A passing `pytest` run together with a successful `run_mvp_demo.py`
invocation is the definition of "the system is in a deliverable state"
for this milestone. See [`final_checklist.md`](final_checklist.md).

## Quality signals from the current build

These numbers come from a clean `uv run python scripts/run_mvp_demo.py`
against the bundled fixtures (May 2026):

* **Gaming 50k**: total ~44k TWD, ~89% budget utilisation, upgrade pass
  swaps in an RTX 4070 Super on top of the initial greedy fill.
* **Office 30k**: total ~29k TWD, ~96% utilisation, integrated graphics
  (Intel iGPU on Core i5-13400), no discrete GPU, headroom note printed.
* **Price coverage**: 12/12 fixture listings matched to seed components;
  0 anomaly warnings; 0 skipped.
* **Forum signal**: 4 `forum_scores` rows recomputed from the bundled
  PTT article.
* **All compatibility checks green** for both builds.

## What the LLM hook adds

A `--llm-explainer` run produces a paraphrased, more human-friendly
summary in front of the same per-item list. The LLM is **never** asked
to choose parts or override a compatibility decision. If the LLM
request fails (timeout, malformed response, env not configured), the
CLI prints a `[warning] LLM unavailable; using rule-based explainer`
and continues with the deterministic output.
