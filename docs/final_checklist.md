# Final Checklist

Run this list end-to-end before any demo, hand-off, or release. Every
item is reproducible from a clean checkout with `uv` installed.

## Pre-flight

* [ ] `uv` is installed and on `$PATH`.
* [ ] Python 3.11+ available to `uv`.
* [ ] Checkout is on the expected branch / commit.
* [ ] `data/seed_components.yaml` and `data/alias_dict.yaml` are present.
* [ ] `examples/fixtures/coolpc_listing_sample.txt` and
      `examples/fixtures/ptt_article_sample.html` are present.

## 1. Tests pass

```bash
uv run pytest
```

Expected: `492 passed`. No skips, no xfails, no warnings about missing
LLM env, no network errors. If anything fails, **stop** — do not run
the demo, fix the failure first.

## 2. Demo script runs

```bash
uv run python scripts/run_mvp_demo.py
```

Expected: exit code 0, six `[N/6 ...]` banners, two rendered builds,
a `JSON report → ...` line.

Verify no network was used:

```bash
# Re-run with sockets blocked — should still succeed.
uv run pytest tests/integration/test_mvp_demo.py::test_demo_does_not_call_real_ptt_or_coolpc -q
```

## 3. Seed DB works

```bash
rm -f /tmp/check.db
uv run python scripts/seed_db.py --db /tmp/check.db
uv run python -c "
from pc_agent.db import Repository
r = Repository('/tmp/check.db')
print('components:', len(r.list_components()))
assert len(r.list_components()) == 42
r.close()
"
```

Expected: `components: 42`.

## 4. CLI recommend works

```bash
uv run pc-agent --version
# → pc-agent version 0.1.0

uv run pc-agent recommend \
    --db /tmp/check.db \
    --requirement-text "預算 50000，主要玩 2K 遊戲，希望安靜一點"
```

Expected: exit code 0, rendered `PC Builder Recommendation` with
`gpu_mode: discrete` and a `Total:` line.

```bash
uv run pc-agent recommend \
    --db /tmp/check.db \
    --requirement-text "三萬 辦公 文書機"
```

Expected: exit code 0, `gpu_mode: integrated`.

## 5. Forum-update dry-run works

```bash
uv run python scripts/update_forum_data.py \
    --db /tmp/check.db --pages 1 --dry-run
```

> ⚠️ `--dry-run` still contacts `ptt.cc`; it only skips DB writes.

Expected, when PTT is reachable: a JSON `PipelineReport` with
`dry_run: true`, `errors: []`, **exit code 0**. When PTT is
unreachable (firewall, offline review machine), errors accumulate in
the report and the script exits with **code 1** — never a traceback.
The exit-code contract is enforced by
[`tests/unit/test_script_exit_codes.py`](../tests/unit/test_script_exit_codes.py).

## 6. Price-update dry-run works

```bash
uv run python scripts/update_prices.py --db /tmp/check.db --dry-run
```

> ⚠️ `--dry-run` still contacts `coolpc.com.tw`; it only skips
> `component_prices` upserts.

Expected: a JSON `PriceUpdateReport` with `dry_run: true` and
`upserted_count: 0`. Same network-failure semantics as item 5: errors
accumulate and trigger exit 1, otherwise exit 0.

## 7. No external dependency required for offline demo

Verified by item 2 above. Additionally:

```bash
env -i HOME=$HOME PATH=$PATH \
    uv run python scripts/run_mvp_demo.py --reset \
        --db /tmp/clean.db --output /tmp/clean.json
```

Expected: exit code 0 even with a stripped environment (no `LOCAL_LLM_*`,
no `OPENAI_*`, no `ANTHROPIC_*`).

## 8. README is up-to-date

* [ ] `README.md` mentions all top-level features.
* [ ] Install / seed / demo / CLI / test sections are present.
* [ ] "Important limitations" lists the four offline / fallback
      properties.
* [ ] Links to all docs under `docs/` resolve.

## 9. Scope + limitations are clearly documented

* [ ] `docs/project_scope.md` distinguishes implemented vs. deferred.
* [ ] `docs/future_work.md` lists the deferred items with rationale.
* [ ] `docs/architecture.md` includes the diagram + boundary table.
* [ ] `docs/evaluation.md` includes the test inventory.
* [ ] `docs/gx10_deployment_plan.md` clearly states "not deployed
      today".
* [ ] `docs/hermes_integration.md` still describes the JSON-over-stdout
      contract.

## 10. Future work documented

Covered by `docs/future_work.md`. Confirm it lists at minimum:

* [ ] Real CoolPC validation
* [ ] Bahamut crawler
* [ ] GX10 vLLM deployment
* [ ] Hermes scheduling integration
* [ ] Web UI
* [ ] Multi-turn refinement
* [ ] Component normalisation
* [ ] Market summary reports
* [ ] Inventory / stock signals
* [ ] Human-study evaluation

## Sign-off

When every checkbox is ticked, this MVP is in a deliverable state:

* deterministic, reproducible offline demo,
* full test suite green,
* scope + limitations + future work spelled out,
* LLM / Hermes / GX10 hooks ready but explicitly **not** depended on.

Any "yes, but" should land in `docs/future_work.md` — never as an
undocumented assumption in code.
