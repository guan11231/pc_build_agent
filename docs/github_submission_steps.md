# GitHub Submission Steps

Step-by-step guide for turning the current working directory into a
clean GitHub submission. Every command is safe to copy-paste; the
list assumes a fresh laptop with `git` and `gh` available.

## 1. Pre-flight: verify the repo is clean

Before any git work, confirm the project is in a deliverable state:

```bash
cd /home/guan1/projects/pc_agent

# Tests green.
uv run pytest -q
# → 492 passed

# Demo green.
uv run python scripts/run_mvp_demo.py --db /tmp/_pre.db --output /tmp/_pre.json --reset
# → exit 0, JSON written

# Version sanity.
uv run pc-agent --version
# → 0.1.0.dev0
```

If anything fails, stop here and fix it before going further.

## 2. Initialize the git repository

The project lives in a plain directory; no `.git/` yet.

```bash
cd /home/guan1/projects/pc_agent
git init
git status
```

Expect `git status` to list everything as untracked. If you see your
own personal `.env` or anything sensitive, **stop** and check
`.gitignore` first (next step).

## 3. Verify `.gitignore` will not commit secrets or junk

`git status` should not show any of these files as untracked:

* `.env` (real env file)
* `.venv/`
* `__pycache__/`
* `.pytest_cache/`
* `data/*.db`, `data/*.db-journal`
* `outputs/`, `*.tmp`

Quick check:

```bash
# Forbidden paths that should NOT appear in `git status`.
for p in .env .venv __pycache__ .pytest_cache outputs *.tmp data/pc_agent.db; do
    git status --porcelain | grep -E "(^| )$p" \
        && echo "[WARN] $p staged or untracked but shown" \
        || echo "[ok]   $p ignored"
done
```

If any line shows `[WARN]`, fix `.gitignore` before committing. The
current `.gitignore` already covers all of the above; this check
guards against future drift.

`uv.lock` **should** appear as untracked (we want to commit it for
reproducibility):

```bash
git status --porcelain | grep '^?? uv.lock$' \
    && echo "[ok]   uv.lock will be committed" \
    || echo "[WARN] uv.lock not visible to git"
```

## 4. Stage and commit

Stage everything tracked-but-not-ignored, then commit:

```bash
git add .
git status   # one more visual check
```

Look at the staged file list — confirm no `.env`, no `*.db`, no
`outputs/`. Then:

```bash
git commit -m "Initial MVP submission

PC Builder AI Agent — rule-based recommendation core, optional LLM
explainer, PTT + CoolPC background pipelines, offline demo, 492 tests."
```

> **Note:** create a NEW commit, do not amend later commits unless you
> know what you're doing.

## 5. Create the GitHub repo and push

Two equivalent options. Pick one.

### Option A — via `gh` CLI (recommended if you have it)

```bash
# Create a new private repo and push the current branch.
gh repo create pc-builder-agent --private --source=. --remote=origin --push
```

`--private` keeps the repo invisible to the public until you flip it
to public yourself. Visit the printed URL to confirm.

### Option B — manual through the web UI

1. Open <https://github.com/new> and create a new empty repo named
   `pc-builder-agent`. Do **not** add a README, `.gitignore`, or
   licence (the local repo already has them).
2. Copy the repo URL.
3. From the project root:

```bash
git branch -M main
git remote add origin git@github.com:<your-username>/pc-builder-agent.git
git push -u origin main
```

After pushing, refresh the GitHub page — README.md should render with
all the links to `docs/*.md` resolved correctly (GitHub markdown
follows relative paths).

## 6. Submission message (for the instructor / TA)

Paste this into the assignment submission form, an email, or the PR
description. Adjust the URL.

> # PC Builder AI Agent — MVP submission
>
> **Repository:** <https://github.com/<your-username>/pc-builder-agent>
>
> A natural-language agent that recommends a complete PC build (CPU,
> GPU, motherboard, RAM, SSD, PSU, case, cooler) from a budget and an
> intended use. Recommendations come from a **rule-based core** —
> compatibility filtering + 5-factor scoring + greedy budget builder.
> An optional LLM hook can paraphrase the report but never picks parts.
>
> **One-shot offline demo (no PTT, no CoolPC, no LLM):**
>
> ```bash
> uv sync --extra dev
> uv run python scripts/run_mvp_demo.py
> ```
>
> **Full test suite (offline):**
>
> ```bash
> uv run pytest
> # → 492 passed
> ```
>
> **What's in scope** is documented in `docs/project_scope.md`; what's
> intentionally **deferred** (real GX10 deployment, real Hermes
> binding, Bahamut crawler, Web UI, multi-turn) is in
> `docs/future_work.md`. A short submission-friendly walkthrough lives
> in `docs/submission_summary.md`.
>
> **Reviewer checklist:** `docs/final_checklist.md`.

## 7. GitHub README highlights (what graders see first)

The repo's `README.md` is the landing page on GitHub. The most
demo-relevant lines (you may quote any of these directly in a slide
deck):

```bash
# Install
uv sync --extra dev

# Full reproducible offline demo
uv run python scripts/run_mvp_demo.py

# Natural-language recommendation
uv run pc-agent recommend --db data/pc_agent.db \
    --requirement-text "預算 50000，主要玩 2K 遊戲，希望安靜一點，不要 RGB"

# 492 tests, all offline
uv run pytest
```

The README also includes:

* a one-paragraph project overview at the top,
* the architecture diagram in section "System architecture (summary)",
* links to every document under `docs/` (architecture, demo_guide,
  evaluation, project_scope, future_work, gx10_deployment_plan,
  hermes_integration, final_checklist, submission_summary),
* an explicit "Important limitations" section (offline demo is the
  only guaranteed-offline runner; dry-run still hits network;
  recommend path never crawls; LLM optional with fallback).

## 8. Things to double-check before sharing the URL

* [ ] Repo visibility is what you intend (private vs. public).
* [ ] No secrets in commit history (`git log -p | grep -i 'api[_ ]\?key'`).
* [ ] README renders with all `docs/*.md` links clickable.
* [ ] `uv.lock` is committed (run `git ls-files uv.lock` — should
      print `uv.lock`).
* [ ] `.env` is NOT in the repo (`git ls-files .env` — should print
      nothing).
* [ ] CI/Actions, if you set any up, point at the right branch.

If everything ticks green, the submission is ready.
