# Project Scope

The MVP is intentionally a vertically-thin slice: enough end-to-end
behaviour to demonstrate the agent design, but not a finished consumer
product. This document records what is in scope (and shipped) vs. what
is explicitly deferred.

## In scope — implemented in this MVP

| Area | What's delivered |
|---|---|
| Natural-language requirement parsing | `agents/userproxy.py` — Traditional Chinese; budget / usage / peripherals / preferences; rule-based first, LLM fallback only for fields the rule misses. |
| Seed database | `data/seed_components.yaml` (42 components) + `scripts/seed_db.py` (idempotent). |
| SQLite repository | `db/repository.py` — typed CRUD for components, prices, forum posts/comments, forum_scores, extracted_builds, builds. `EffectivePrice` (fresh / stale / seed_fallback). |
| Compatibility engine | `compatibility/` — socket, RAM gen + slots, PSU wattage, GPU length, cooler height & socket, case form factor, M.2 slots. |
| Scoring engine | `scoring/` — 5-factor weighted (value 0.35, usage_match 0.25, forum 0.20, budget_fit 0.15, preference 0.05). |
| Greedy builder | `builder/` — one component per type, score-greedy under budget + compatibility. |
| Gaming upgrade pass | `builder/upgrade.py` — re-invests headroom in GPU → CPU → RAM → SSD; PSU bump only as a supporting swap; non-regression guards; bounded to 5 iterations. |
| PTT crawler | `crawler/ptt.py` — stdlib `urllib`, rate-limited, polite, custom UA; HTML parsing is pure-function and fixture-testable. |
| Parser / alias dict | `parser/` + `data/alias_dict.yaml` — menu extraction, alias normalisation. |
| Reviewer / ForumScore | `reviewer/` — 6-factor score (positive / negative / controversy / evidence / recency / final), negation-aware sentiment. |
| Forum update pipeline | `forum_pipeline/` — crawl → parse → review; `PipelineReport`; network failures accumulate as errors, never crash. |
| CoolPC price provider | `pricing/coolpc.py` — injectable fetcher, in-memory listing cache, rate-limited, no login / no CAPTCHA bypass; regex price parser. |
| Price update pipeline | `pricing/update.py` — match → anomaly verdict → upsert | skip | warn. `PriceUpdateReport` with `matched / upserted / unmatched / skipped / warning_count`. |
| Price anomaly checks | `pricing/anomaly.py` — implausible-price skip, weak-name skip, >40% seed-divergence warn. |
| Background task interface | `background/` — `BackgroundTask` template-method base; `ForumUpdateTask`, `PriceUpdateTask`; `TaskReport`; `CronRunner` dispatch. No scheduler shipped. |
| Hermes contract | `docs/hermes_integration.md` — JSON-over-stdout, exit code semantics, hard "Hermes does not make recommendations" boundary. |
| Optional LLM explainer | `llm/`, `agents/llm_explainer.py` — OpenAI-compatible client (vLLM-friendly), `FakeLLMClient` test double, rule-based fallback on any failure. |
| CLI | `cli/` — `pc-agent --version`, `pc-agent recommend` with `--requirement-json`, `--requirement-file`, `--requirement-text`, `--llm-explainer`. |
| Offline MVP demo | `scripts/run_mvp_demo.py` — seed → fixture price → fixture forum → 2 recommendations → JSON report. |

## Out of scope — explicitly deferred

These were considered and deferred. They are not "missing"; they are
explicit decisions for a future milestone. See
[`future_work.md`](future_work.md) for the queue.

| Area | Why deferred |
|---|---|
| Real CoolPC bulk crawl validation | The provider is implemented and unit-tested against a fixture. A staged real-site validation (small N, manual review of matches, then larger N) requires careful rate-limiting and is the operator's call, not CI's. |
| Bahamut (巴哈姆特) crawler | Different forum format; needs its own parser + alias mapping; PTT alone is enough to demonstrate the forum-signal pattern. |
| Web UI | The CLI + JSON report cover the demo surface. A UI is a separate engineering track. |
| Real GX10 deployment | The LLM adapter is wired and tested with a fake client. A real vLLM cluster setup is documented in `gx10_deployment_plan.md` but not stood up. |
| Real Hermes API binding | The background-task contract is documented; the scheduler integration is the operator's. |
| Multi-turn refinement | Single-shot recommendation only. No conversation loop to refine the build with follow-up questions. |
| Full e-commerce price comparison | One provider (CoolPC) is enough to prove the effective-price layer. Extending to PChome, momo, Shopee, etc. is mechanical but out of scope. |
| Knowledge graph for components | The current model is a flat catalog with discriminated specs; a richer relational model is unnecessary for the MVP scoring. |
| Vector / embedding database | All matching is regex + token overlap. Embeddings would help fuzzy product matching but the MVP doesn't need them. |
| Real-time inventory / stock | Out of scope. `PriceRecord.available_status` field is reserved but always `"unknown"`. |
| Image / spec extraction from product photos | Out of scope. |
| Human-study evaluation | Test suite + reproducible demo are the evaluation surface for this milestone. |

## Hard boundaries kept across the MVP

These are not features — they are constraints we promised to honour and
that the test suite enforces:

* No real PTT, CoolPC, Bahamut, OpenAI, or Anthropic traffic in tests.
* No real GX10 deployment touched by CI.
* No real Hermes API call from `pc-agent`.
* Recommendation path never imports crawler / parser / forum /
  background / LLM SDKs (`test_agents_and_orchestrator_have_no_forbidden_imports`).
* LLM never modifies a `Build` or `CompatibilityReport`
  (`test_llm_explainer.py`).
* LLM failure falls back to rule-based render with a warning.
* `LOCAL_LLM_*` env never required for the default CLI or the MVP
  demo.
* `pricing/anomaly.py` stays pure (no DB / network / LLM imports;
  enforced by `test_pricing_anomaly_has_no_forbidden_imports`).
* API keys are never written to logs or error messages (sanitised by
  `llm/sanitize.py`).
* SQLite schema is frozen at the end of Round 11; later rounds only
  add tables or columns through additive migrations.
