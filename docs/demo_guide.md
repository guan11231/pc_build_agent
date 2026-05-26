# Demo Guide

Reproducible end-to-end walkthrough. Every command in this guide runs
**offline** — no PTT, no CoolPC, no LLM. If you see network traffic
during this guide, something is wrong.

## 1. Environment setup

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
# Install dependencies (incl. dev tools for pytest).
uv sync --extra dev

# Sanity check: CLI loads.
uv run pc-agent --version
# → pc-agent version 0.1.0
```

No external services are required at this point.

## 2. Seed the database

```bash
uv run python scripts/seed_db.py --db data/pc_agent.db
```

This creates `data/pc_agent.db` and populates 42 components from
`data/seed_components.yaml`. Re-running is idempotent.

```bash
# Confirm seed worked.
uv run python -c "
from pc_agent.db import Repository
r = Repository('data/pc_agent.db')
print(f'components: {len(r.list_components())}')
r.close()
"
# → components: 42
```

## 3. Run the MVP offline demo

The canonical one-shot demo. Runs all six stages against bundled fixtures.

```bash
uv run python scripts/run_mvp_demo.py
```

The script:

1. seeds `data/demo_pc_agent.db` (separate from `data/pc_agent.db`),
2. applies the CoolPC fixture
   (`examples/fixtures/coolpc_listing_sample.txt`),
3. ingests the PTT article fixture
   (`examples/fixtures/ptt_article_sample.html`),
4. parses the post into an `ExtractedBuild`,
5. recomputes `forum_scores`,
6. produces a gaming 50k and an office iGPU 30k recommendation; writes
   JSON to `outputs/demo_report.json`.

For a clean ephemeral run:

```bash
uv run python scripts/run_mvp_demo.py \
    --db /tmp/demo.db --output /tmp/demo.json --reset
```

### Expected stdout (excerpt)

```
[1/6 seed] seeding components → /tmp/demo.db
[2/6 price-update] applying CoolPC fixture (offline)
   provider=coolpc matched=12 upserted=12 skipped=0 warnings=0
[3/6 forum ingest] parsing PTT article fixture (offline)
   stored 1 post, 4 comments
[4/6 parser] extracting build from forum post
   parsed 8 menu items
[5/6 reviewer] recomputing forum_scores
   updated 4 forum_scores row(s)
[6/6 recommend] running gaming + office recommendations

================================================================
MVP Demo — Gaming 50k
================================================================
PC Builder Recommendation
Total: 44,300 TWD / budget 50,000 TWD (89% utilisation)
usage: gaming
gpu_mode: discrete
cooler_status: aftermarket
  - CPU  : AMD Ryzen 5 7500F — 5,490 TWD (source: coolpc, fresh)
  - GPU  : NVIDIA GeForce RTX 4070 Super — 21,990 TWD (source: coolpc, fresh)
  - MB   : MSI MAG B650 Tomahawk WiFi — 4,490 TWD (source: coolpc, fresh)
  ...
Upgrade pass:
  • upgraded gpu from AMD Radeon RX 7700 XT to NVIDIA GeForce RTX 4070 Super

================================================================
MVP Demo — Office iGPU 30k
================================================================
PC Builder Recommendation
Total: ~29,000 TWD / budget 30,000 TWD (~96% utilisation)
gpu_mode: integrated
  - CPU  : Intel Core i5-13400 — ...
  - GPU  : Integrated graphics on Intel Core i5-13400; no discrete GPU needed
  ...

JSON report → /tmp/demo.json
```

### Inspecting the JSON report

```bash
uv run python -c "
import json
d = json.load(open('/tmp/demo.json'))
print('forum_scores_updated:', d['forum_scores_updated'])
print('price warnings:', d['price_update']['warning_count'])
print('gaming total:', d['gaming_recommendation']['build']['total_price_twd'])
print('office gpu_mode:', d['office_recommendation']['build']['gpu_mode'])
print('external_io:', d['external_io'])
"
```

Expect `external_io: false`.

## 4. Run a CLI recommendation directly

Same data, different surface — invoke the CLI against the demo DB:

```bash
uv run pc-agent recommend \
    --db data/demo_pc_agent.db \
    --requirement-text "預算 50000，主要玩 2K 遊戲，希望安靜一點，不要 RGB"
```

The natural-language parser extracts `budget_twd=50000`, `usage=gaming`,
and the preferences (`quiet`, `no_rgb`). The output is the same shape
as the demo, but for a single requirement.

Other variants:

```bash
# Office build with iGPU
uv run pc-agent recommend --db data/demo_pc_agent.db \
    --requirement-text "三萬 辦公 文書機"

# JSON-driven (skips UserProxy)
uv run pc-agent recommend --db data/demo_pc_agent.db \
    --requirement-json '{"budget_twd":50000,"usage":"gaming","raw_input":"x"}'
```

## 5. Forum-update dry-run

The background pipeline runs in **dry-run** mode by default in demos —
it fetches PTT pages, parses them, but never writes to the DB.

> ⚠️ `--dry-run` only skips DB writes; it still contacts `ptt.cc`.
> The MVP offline demo (`scripts/run_mvp_demo.py`) is the only
> command in this guide that performs zero network IO. For pure
> offline review, run that instead.

```bash
uv run python scripts/update_forum_data.py \
    --db data/pc_agent.db --pages 1 --dry-run
```

Expected output: a `PipelineReport` JSON with per-stage counts. The DB
is unchanged. Network errors (e.g. PTT unreachable) accumulate in the
report's `errors` field; **exit code is `0` only when `errors` is
empty, `1` otherwise**. CLI misuse (e.g. `--pages 99`) exits `2`.

## 6. Price-update dry-run

```bash
uv run python scripts/update_prices.py --db data/pc_agent.db --dry-run
```

> ⚠️ `--dry-run` still fetches the real CoolPC listing page; it only
> skips the DB upsert. The MVP **offline** demo
> (`scripts/run_mvp_demo.py`) is the only command in this guide that
> performs no network IO. For pure offline review, stick to that.

Expected output: a `PriceUpdateReport` JSON with `dry_run=true`,
`matched_count >= 0`, and zero rows actually written. Network errors
(e.g. CoolPC unreachable) accumulate in the report's `errors` field;
exit code is still `0` for an empty `errors` list, `1` otherwise.

For a fully offline price update with a fixture, the demo script is the
right surface — it constructs the provider with `fetcher=lambda _url:
fixture_text` and skips the rate limit.

## 7. Full test suite

```bash
uv run pytest
```

Expect `492 passed`. No tests touch the network or require LLM env.

## 8. Highlights to point out during a demo

1. **End-to-end in one command** — `scripts/run_mvp_demo.py` shows
   seed → price → forum → recommendation in under 10 seconds.
2. **Rule-based core, LLM optional** — show
   `test_cli_recommend_default_does_not_use_llm` proves the CLI never
   silently calls an LLM; `--llm-explainer` is the only way to enable
   paraphrasing, and even that falls back on failure.
3. **Compatibility is hard rules, not vibes** — point at
   `compatibility/` and the report; show that the gaming build picks an
   AM5 motherboard if and only if the CPU is AM5, the PSU has headroom,
   the case fits the GPU.
4. **Gaming upgrade pass with non-regression** — show the
   `Upgrade pass:` lines in the CLI output. Walk through how it
   re-invests headroom into GPU first.
5. **Price source transparency** — explainer prints
   `source: coolpc, fresh` for prices from the fixture, and the
   `(sample seed price, ...)` disclaimer when a component falls back
   to seed data. Different builds will mix sources.
6. **Defensive price anomaly checks** — show
   `src/pc_agent/pricing/anomaly.py`; describe the three rules
   (implausible / weak-name / >40% divergence) and how they protect
   against bad listings without crashing the pipeline.
7. **Forum signal with capped weight** — scoring puts forum at 0.20.
   Recommendation can't be hijacked by a single popular thread.
8. **Hermes-friendly background tasks** — same code, different shell.
   `BackgroundTask` returns a JSON `TaskReport`; the operator schedules
   it.
9. **Offline reproducibility** — `tests/integration/test_mvp_demo.py`
   patches `urlopen` and `socket.connect` and the demo still passes.
10. **GX10 / vLLM ready, but not required** — show
    `docs/gx10_deployment_plan.md`. The LLM hook is wired but the
    project doesn't depend on it.
