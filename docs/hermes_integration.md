# NousResearch Hermes Integration

This document defines what NousResearch Hermes is allowed to do inside
the **pc-agent** project, and — equally important — what it must not do.

The constraints below are part of the project's architectural contract.
Hermes operates *off* the recommendation hot path, exclusively as a
maintenance / observability agent. Tests in `test_background_tasks.py`
and `test_orchestrator_cli.py` lock these invariants in.

---

## 1. Role: what Hermes IS for

Hermes is a background operator. Its job is to keep the data layer
fresh so that the live recommendation path (Researcher → Builder →
Explainer) has good signal to work with.

Concrete responsibilities:

1. **Daily forum data update** — invoke the `forum-update` background
   task to crawl recent PTT articles, parse menu posts, and recompute
   `forum_scores`.
2. **Task reporting** — read the resulting `TaskReport` (always JSON-
   serialisable) and surface a human-readable summary.
3. **Error triage** — when `TaskReport.success == False`, group the
   `errors[]` array, identify recurring patterns (e.g. transient PTT
   outages vs. a broken alias), and either retry or escalate.
4. *(future)* **Weekly market summary** — TODO; not implemented yet.
   When implemented, it will be another `BackgroundTask` subclass
   following the same `task_name` / `_execute` contract.

---

## 2. Non-responsibilities: what Hermes MUST NOT do

Hermes **does not make final recommendation decisions**. The following
domains belong exclusively to the in-process code that runs when a user
invokes `pc-agent recommend`, and Hermes must never touch them.

* CPU ↔ motherboard socket compatibility — handled by
  `pc_agent.compatibility` (rule-based, deterministic).
* PSU wattage requirement — handled by `pc_agent.builder.psu_calc` and
  rule **R4**.
* RAM generation / slot count / case form-factor matching — rules
  **R2**, **R3**, **R5**.
* Budget optimisation, downgrade / upgrade pass selection — handled by
  `pc_agent.builder.greedy` and `pc_agent.builder.upgrade`.
* Component selection (which CPU, which GPU, which PSU goes into the
  final build) — exclusively the Builder's responsibility.
* Live recommendation request handling — Orchestrator + CLI; Hermes
  must never sit on the critical path of a `pc-agent recommend` call.
* Modifying source code under `pc_agent/builder/`, `pc_agent/scoring/`,
  or `pc_agent/compatibility/`. These embody the project's correctness
  rules.

The architectural test `test_orchestrator_does_not_import_background`
already asserts the orchestrator never imports `pc_agent.background`.
The test `test_background_module_has_no_forbidden_imports` asserts
background code never reaches into Builder / Scoring / Compatibility /
LLM. Hermes must respect both.

---

## 3. Command surface

Hermes invokes background tasks exclusively through the script:

```bash
uv run python scripts/run_background_job.py <task-name> [task-options]
```

Currently registered tasks:

### `forum-update`

Crawl, parse, recompute ForumScore.

```bash
# Normal run.
uv run python scripts/run_background_job.py forum-update \
    --db data/pc_agent.db --pages 1 --alias-dict data/alias_dict.yaml

# Dry-run: fetches and parses but does NOT touch the DB or recompute scores.
uv run python scripts/run_background_job.py forum-update \
    --db data/pc_agent.db --pages 1 --dry-run
```

Output is a JSON `TaskReport`. Exit code is `0` on success, `1` if
`TaskReport.errors` is non-empty, `2` on bad CLI invocation.

`--pages` is clamped to the range `[1, 5]`. PttCrawler's per-request
rate limit (default 1.0 s) is unchanged. Hermes must not bypass either.

---

## 4. Suggested schedule

| Job | Cadence | Status |
|---|---|---|
| `forum-update --pages 1` | daily, off-peak (e.g. 03:00 Asia/Taipei) | implemented |
| weekly market summary    | weekly, e.g. Sunday 04:00            | **TODO** — not implemented yet, see future `BackgroundTask` subclass |

Scheduling is the operator's choice (cron, systemd timers, GitHub
Actions, Hermes's own cron). pc-agent deliberately does not ship a
scheduler.

---

## 5. Hermes natural-language prompt examples

The following NL prompts are the kinds of instructions Hermes should
accept. They map directly to the commands above.

* "每天凌晨 03:00 (Asia/Taipei) 跑一次 forum-update，--db 用
  `data/pc_agent.db`、--pages 1。"
* "週日凌晨 04:00 跑 weekly market summary。"
  (TODO — log a warning that this task is not yet registered, and skip.)
* "如果 TaskReport.success == false，從 errors[] 中分組出
  `list_recent_articles failed`、`fetch_article ... failed`、
  `parse_post failed`、`recompute_forum_scores failed`，並用一段話總結
  問題類別與發生次數。"
* "如果同一個錯誤類別連續 3 天出現，發 alert 給維運者。"
* "**不要**自行修改 Builder / Scoring / Compatibility 程式碼，也**不要**
  進入 `pc-agent recommend` 即時推薦流程。任何超出 background task
  範圍的請求都應該拒絕。"

These prompts intentionally constrain Hermes's autonomy. The goal is to
let Hermes operate the data pipeline reliably, not to let it explore the
codebase.

---

## 6. Future work

* Real Hermes API binding: once we choose a transport (HTTP / SDK), the
  thin glue lives in a new module, not in `pc_agent.background`.
* Weekly market summary task — needs a stable storage shape for
  aggregated trends before implementation.
* Failure-notification adapter (Slack / Discord) — driven by Hermes,
  consuming `TaskReport.errors`.
