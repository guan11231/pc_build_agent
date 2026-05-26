# GX10 Deployment Plan

> ⚠️ This document describes the **planned** deployment shape for the
> local LLM that `pc-agent` can optionally call. **Nothing in this
> document is deployed today.** The plan exists so the LLM hook in the
> codebase has a clear target if/when an operator decides to stand it
> up.
>
> Scope guard: this milestone does **not** deploy GX10, does **not**
> start a real vLLM server, and does **not** require a GPU for any
> tests or demos. Everything below is intentionally a paper plan.

## 1. GX10's role

GX10 is the project's intended host for a **local LLM inference
server**. Its only job in this architecture is to paraphrase a
finished `RecommendationReport` into more readable text. It does **not**:

* pick components,
* override compatibility decisions,
* trigger background jobs,
* read or write the project's SQLite database.

The rule-based core remains authoritative. The LLM is a presentation
layer with a deterministic fallback (see
[`evaluation.md`](evaluation.md)).

## 2. Endpoint shape

The plan is to serve a [vLLM](https://github.com/vllm-project/vllm)
process on GX10, exposing an **OpenAI-compatible HTTP API**
(`/v1/chat/completions`). Any model with chat-style instruction tuning
works; the suggested defaults below are placeholders:

* model: `openai/gpt-oss-120b` (or a smaller distilled variant if
  GX10's RAM is constrained),
* serving port: `8000` (vLLM default),
* tensor parallelism / quantisation: chosen by the operator at deploy
  time.

The `pc_agent.llm` module already targets this interface — it speaks
to anything that implements `/v1/chat/completions`. Concretely:

* `llm/client.py` → `OpenAICompatibleLLMClient` (uses `openai>=1.0`
  SDK, OpenAI-compatible base URL).
* `llm/fake.py` → `FakeLLMClient` (used in tests, never network).

No code change is needed to switch hosts — only env vars.

## 3. Required environment variables

```bash
export LOCAL_LLM_BASE_URL="http://gx10.local:8000/v1"
export LOCAL_LLM_MODEL="openai/gpt-oss-120b"
export LOCAL_LLM_API_KEY="placeholder"   # vLLM accepts any non-empty key
```

Notes:

* `LOCAL_LLM_API_KEY` is required because the OpenAI SDK refuses to
  build a client without one. vLLM accepts any non-empty string.
* The key never leaves the host — `llm/sanitize.py` strips it from
  any log line or error message.
* Production-grade auth would be a reverse-proxy in front of vLLM
  enforcing token-based authentication. Out of scope for this plan.

## 4. CLI usage with the LLM explainer

The LLM is **opt-in** via `--llm-explainer`. Default invocations never
touch the network:

```bash
# Default: rule-based explainer, no LLM env needed.
uv run pc-agent recommend --db data/pc_agent.db \
    --requirement-text "預算 50000 gaming"

# With LLM (assuming GX10 is up and env vars are exported):
LOCAL_LLM_BASE_URL=http://gx10.local:8000/v1 \
LOCAL_LLM_MODEL=openai/gpt-oss-120b \
LOCAL_LLM_API_KEY=placeholder \
uv run pc-agent recommend --db data/pc_agent.db \
    --requirement-text "預算 50000 gaming" \
    --llm-explainer
```

Behaviour if the LLM is unreachable / mis-configured:

* The CLI prints a warning: `[warning] LLM unavailable; using
  rule-based explainer`.
* The recommendation still renders via `render_text`.
* Exit code is **0** — LLM failure never blocks a recommendation.

The corresponding tests are
`test_cli_recommend_llm_explainer_falls_back_when_client_construction_fails`
and `..._when_call_fails`.

## 5. SSH tunnel option (developer access)

If GX10 lives on a private network, a developer laptop can reach the
endpoint over an SSH tunnel:

```bash
# Local 8000 → gx10:8000 via the bastion.
ssh -L 8000:gx10.local:8000 user@bastion

# In another shell:
export LOCAL_LLM_BASE_URL=http://localhost:8000/v1
uv run pc-agent recommend ... --llm-explainer
```

The plan does not prescribe a specific bastion / VPN topology; that's
the operator's call. The agent only cares that
`$LOCAL_LLM_BASE_URL/chat/completions` is reachable.

## 6. Safety + scope notes

The most important property to preserve: **the recommendation logic
remains rule-based; the LLM only explains.** Concrete guarantees that
must continue to hold after a real deployment:

* `Build` / `CompatibilityReport` / `RecommendationReport.evidences`
  are never mutated by the LLM path. Tests in
  `tests/unit/test_llm_explainer.py` enforce this; they must remain
  green on the deployed configuration too.
* LLM responses are **paraphrase only**. Prompts are constructed from
  the already-built report; the LLM does not see the raw component
  catalog and cannot suggest parts the builder didn't pick.
* Default CLI invocation does not call the LLM. The CI test
  `test_cli_recommend_default_does_not_use_llm` enforces this.
* `LOCAL_LLM_*` env not set ⇒ `--llm-explainer` warns + falls back.
* Real-time recommendation never blocks on the LLM beyond a short
  timeout (configured in `OpenAICompatibleLLMClient`).
* No API key ever appears in logs, error messages, or `TaskReport`s
  (sanitised by `llm/sanitize.py`).

## 7. Roll-out checklist (when an operator does deploy)

When somebody actually stands up GX10, work this list top-down. Do not
skip steps:

1. Stand up vLLM on GX10, confirm `/v1/models` returns the expected
   model name.
2. From a project shell with `LOCAL_LLM_*` exported, run
   `uv run python -c "from pc_agent.llm import OpenAICompatibleLLMClient; c = OpenAICompatibleLLMClient(); print(c.generate_text('say hi'))"` —
   confirm a response in under ~5 s.
3. Run `uv run pc-agent recommend --requirement-text "..." --llm-explainer`
   and confirm the rendered output includes paraphrased text in
   addition to the per-item list.
4. Stop vLLM. Re-run the same command. Confirm the warning fires and
   the recommendation still renders rule-based.
5. Re-run `uv run pytest`. With the env set, the test suite must still
   pass — the LLM tests inject fakes; live env should not change
   behaviour.
6. Document `LOCAL_LLM_BASE_URL` / model in the deployment runbook.
   `pc-agent` is intentionally unaware of bastion / firewall topology.

Only after step 5 is green should `--llm-explainer` be enabled in any
shared demo or UI.
