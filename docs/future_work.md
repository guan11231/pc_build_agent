# Future Work

Ordered roughly by "what would unlock the next demo" first. Items here
are explicitly **not** in the MVP; see
[`project_scope.md`](project_scope.md) for the in-scope inventory.

## Near-term — close the loop with real systems

### 1. Validate CoolPC provider against the real listing page

The CoolPC parser is regex-based and tested against a fixture. Before
relying on it in production, do a staged real-site validation:

* manual run with `--component-id` restricted to 5–10 known products,
* eyeball the matches in the resulting `component_prices` rows,
* widen to all 42 components,
* run for a full week with `--dry-run` first, diff against
  `seed_price_twd`, look for new anomaly warnings.

Don't enable this without explicit operator approval — the CoolPC ToS
forbids bulk scraping and the project must remain polite.

### 2. Add a Bahamut (巴哈姆特) crawler

Same shape as the PTT crawler:

* HTML parser is pure-function and fixture-testable,
* fetcher is stdlib `urllib`, rate-limited,
* comments → reviewer recomputes `forum_scores` (the scoring code is
  source-agnostic).

Effort is mostly in HTML parsing + alias mapping (Bahamut uses
different model nicknames). Should land as `crawler/bahamut.py`,
`forum_pipeline/bahamut.py`, mirroring the PTT split.

### 3. Real GX10 vLLM deployment

The OpenAI-compatible client is ready; the deployment is not. See
[`gx10_deployment_plan.md`](gx10_deployment_plan.md) for the intended
configuration:

* vLLM server on GX10 with a gpt-oss model,
* SSH tunnel option for dev access,
* env vars `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL`, `LOCAL_LLM_API_KEY`,
* health-check probe before enabling `--llm-explainer` by default,
* `--llm-explainer` remains opt-in even after deployment.

### 4. Real Hermes scheduling integration

The background-task interface is documented (`hermes_integration.md`).
What's still needed:

* a small Hermes-side adapter that calls
  `scripts/run_background_job.py` and ingests the printed `TaskReport`,
* exit-code → Hermes status mapping,
* alerting when `TaskReport.errors` is non-empty for N runs in a row.

`pc-agent` itself does not need to change.

## Medium-term — product surface

### 5. Web UI

A thin Flask/FastAPI front-end on top of the existing `recommend(req,
repo)` orchestrator. Should not introduce business logic; the UI is a
view of the same `RecommendationReport`. Keep the rule-based core
authoritative.

### 6. Multi-turn refinement

Today's flow is single-shot: a `UserRequirement` → a recommendation.
Multi-turn would let the user adjust ("可以再安靜一點嗎?", "預算改五萬五"),
the system re-runs the pipeline with mutated requirements, and the
explainer diffs the new build against the previous one. Needs:

* a `Session` model (or just chained `UserRequirement`s),
* diff-aware rendering in the explainer,
* optional LLM-driven refinement of free-text follow-ups (with the same
  no-build-mutation guard as today).

### 7. More robust component normalisation

Current matching is regex + token overlap. Cases that defeat it:

* manufacturer variants ("ZOTAC RTX 4070 Twin Edge" vs.
  "MSI RTX 4070 Ventus 2X" — currently both map to the same generic
  RTX 4070 row),
* aggressive marketing names hiding the chipset,
* mixed-language listings (English brand + Chinese suffix + Japanese
  model designator).

A small embedding model (or an LLM-assisted normaliser that runs
**offline** during ingest, never on the recommend path) would help.

### 8. Market summary reports

Background batch job that, given the past N price observations,
produces a JSON summary: median / 5th / 95th percentile per
`ComponentType`, trend direction, top movers. Useful both for the UI
and as input to the anomaly threshold (e.g. tighten the >40%
divergence rule once historical variance is known).

## Long-term — opening new product directions

### 9. Real-time inventory / stock status

`PriceRecord.available_status` is reserved but always `"unknown"`.
Filling it in would let the recommendation prefer in-stock components.
Each provider would need a small in-stock signal in the listing.

### 10. Evaluation with real users

The current evaluation is automated (test suite + reproducible demo).
A human evaluation would compare the agent's recommendation against a
hand-picked baseline from forum experts on the same budget + usage,
scored by independent reviewers. Out of scope for the MVP but the
right way to validate scoring weights in the long run.

## Things explicitly NOT planned

* No autonomous "agent buys parts" loop — this is a recommender, not
  a checkout assistant.
* No advice on overclocking, modding, or anything safety-relevant.
* No personalised storage of users / sessions / preferences across
  runs. Each `recommend` call is stateless from the agent's view.
* No support for crypto-mining configurations (out of scope on
  purpose).
