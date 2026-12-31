# Conductor Software Factory — operator shortcuts.
# Run `make` (or `make help`) to list targets.

SHELL  := /bin/bash
ROOT   := $(shell pwd)

# uv manages the Python toolchain: it provisions PY_VERSION (per .python-version /
# pyproject requires-python), downloading it if the host lacks it, so venvs never
# fall back to the system python3 (which has no claude-agent-sdk wheels).
UV         := uv
PY_VERSION := 3.13

# run.sh owns the worker virtualenv (workers/.venv), .env
# loading, and server autostart; delegate to it so this Makefile never drifts.
RUN    := $(ROOT)/run.sh
WORKER_PY := $(ROOT)/workers/.venv/bin/python

# CI virtualenv: console + worker deps + pytest, kept separate from the operator
# venvs so `make ci` is reproducible and never touches a running worker env.
VENV := $(ROOT)/.venv-ci
PY   := $(VENV)/bin/python
DEPS := $(VENV)/.deps-installed

qa pr-review watch: export CONDUCTOR_SERVER_URL ?= http://localhost:8080/api

.DEFAULT_GOAL := help

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

# ── Conductor server ────────────────────────────────────────────────────────

server: ## Start the local Conductor server (OSS; Java 25+)
	@conductor server start

server-stop: ## Stop the local Conductor server
	@conductor server stop

server-logs: ## Tail the Conductor server log
	@conductor server logs

# ── Setup ───────────────────────────────────────────────────────────────────

venv: ## Create the worker virtualenv and install deps (workers/.venv)
	@$(RUN) setup

console-venv: ## Create the console virtualenv and install deps (console/.venv)
	@test -x console/.venv/bin/python || $(UV) venv --python $(PY_VERSION) console/.venv
	@$(UV) pip install -q --prerelease=explicit --python console/.venv/bin/python -r console/requirements.txt
	@echo "console venv ready: $(ROOT)/console/.venv"

# ── Definitions & workers ─────────────────────────────────────────────────────

register: ## Register/update task defs + workflows (starts a local server if needed)
	@$(RUN) register

workers: venv ## Run workers (supervised, foreground; WORKER_MODULES=coding_agent,... to split across hosts)
	@$(ROOT)/workers/run_workers.sh

run: ## Start the console and workers (one-command laptop bootstrap)
	@$(RUN)


# The console reads .env as the workers do (scripts/conductor_env.sh), so a store both use is one setting.
console: console-venv ## Launch the web console: launch and steer runs, watch the board. PORT=8750
	@source $(ROOT)/scripts/conductor_env.sh && load_harness_environment $(ROOT)/.env && \
	  exec $(ROOT)/console/.venv/bin/python -m console.app $(if $(PORT),--port $(PORT),)

learnings-postgres: venv ## Copy the learnings into a Postgres database and create its `learnings` view. DSN=postgresql://localhost/software_factory
	@test -n "$(DSN)" || (echo "usage: make learnings-postgres DSN=postgresql://localhost/software_factory" && exit 2)
	@cd $(ROOT)/workers && $(WORKER_PY) -m common.retrospective to-postgres "$(DSN)"

board-postgres: venv ## Copy the whole run board (facts, artifacts, budget, learnings) into a Postgres database. DSN=postgresql://localhost/software_factory
	@test -n "$(DSN)" || (echo "usage: make board-postgres DSN=postgresql://localhost/software_factory" && exit 2)
	@cd $(ROOT)/workers && $(WORKER_PY) -m common.blackboard to-postgres "$(DSN)"

auth: ## Show which credential each agent backend runs with (claude.ai / ChatGPT / Google login, or an API key)
	@source scripts/conductor_env.sh && load_harness_environment "$$PWD/.env" && \
	  uv run --no-project --python $(PY_VERSION) python scripts/backend_auth.py

.PHONY: smoke
smoke: ## Verify Conductor and the local worker without a model call
	@test -x "$(WORKER_PY)" || { echo "Start ./run.sh first in another terminal."; exit 1; }
	@source scripts/conductor_env.sh && load_harness_environment "$$PWD/.env" && \
	  PYTHONPATH=workers "$(WORKER_PY)" scripts/smoke.py

.PHONY: prove-app-auth
prove-app-auth: ## Generate and exercise all four native SSO and API-key libraries over local TLS
	@uv run --isolated --no-project --with 'pyjwt[crypto]>=2.15,<3' --with requests python scripts/prove_app_auth.py

console-actor: console-venv ## Register a person who may launch and steer runs in the console; prints their actor token once. EMAIL=you@example.com NAME="Your Name"; PHONE=+14155550100 adds a phone they text from
	@test -n "$(EMAIL)" || (echo "usage: make console-actor EMAIL=you@example.com NAME=\"Your Name\"" && exit 2)
	@source scripts/conductor_env.sh && load_harness_environment .env && \
	  exec console/.venv/bin/python -m console.app --add-actor "$(EMAIL)" --name "$(NAME)" $(if $(PHONE),--phone "$(PHONE)",)

# ── Manual test: start a workflow run ─────────────────────────────────────────
# The target builds its --input JSON with jq (safe quoting) and hands off to
# `conductor workflow start`. Pass extra conductor flags via ARGS='...'.



qa: ## Test existing code and report (docs/QA.md): make qa REPO=/path/to/code, or LINK=owner/name#34; optional SUITES=auto,chaos (chaos runs only when named) ROUNDS=1 TARGET=https://...
	@test -n "$(REPO)$(LINK)" || { \
	  echo "usage: make qa REPO=/path/to/code | LINK=<GitHub repository, branch or pull request> [SUITES=auto] [ROUNDS=3] [TARGET=url]"; exit 1; }
	@input=$$(jq -cn --arg r "$(REPO)" --arg l "$(LINK)" --arg s "$(or $(SUITES),auto)" --arg t "$(TARGET)" \
	    --argjson n $(or $(ROUNDS),3) '{repoPath:$$r, link:$$l, suites:$$s, targetUrl:$$t, maxRounds:$$n}'); \
	  conductor workflow start --workflow qa --input "$$input" $(ARGS)

pr-review: ## Review a PR (posts a formal review): make pr-review REPO=owner/name PR=7
	@test -n "$(REPO)" && test -n "$(PR)" || { \
	  echo "usage: make pr-review REPO=owner/name PR=<n>"; exit 1; }
	@input=$$(jq -cn --arg r "$(REPO)" --argjson n $(PR) '{repo:$$r, prNumber:$$n}'); \
	  conductor workflow start --workflow pr_review --input "$$input" $(ARGS)



watch: ## Follow a running execution: make watch ID=<workflowId>
	@test -n "$(ID)" || { echo "usage: make watch ID=<workflowId>"; exit 1; }
	@conductor workflow get-execution "$(ID)" -c

# ── Quality bar ───────────────────────────────────────────────────────────────

$(DEPS): console/requirements.txt workers/requirements.txt
	@test -x $(PY) || $(UV) venv --python $(PY_VERSION) $(VENV)
	@$(UV) pip install -q --prerelease=explicit --python $(PY) -r console/requirements.txt -r workers/requirements.txt pytest
	@touch $(DEPS)

.PHONY: prove-delivery
prove-delivery: $(DEPS) ## Exhaustively compare the delivery contract with its bounded model
	$(PY) formal/delivery/prove.py

.PHONY: prove-qa
prove-qa: $(DEPS) ## Check the proposed QA execution and evidence rules with TLC and counterexamples
	$(PY) formal/qa/prove.py

.PHONY: prove-recovery
prove-recovery: $(DEPS) ## Check swarm_coder workstream recovery and dependency release with TLC
	$(PY) formal/recovery/prove.py

prove-measurement: $(DEPS) ## Model-check the measurement rules (TLC, mutants) and replay the model against the real planner (docs/MEASUREMENT.md)
	$(PY) scripts/prove_measurement.py
	$(PY) formal/measurement/verification.py

.PHONY: prove-tools
prove-tools: $(DEPS) ## Model-check tool decisions and exercise recovery on an isolated SQLite board
	$(PY) scripts/prove_tools.py
	$(PY) scripts/prove_tool_recovery.py

.PHONY: prove-browser-verification
prove-browser-verification: ## Check startup, failed assertions and port expansion in Chromium and QA
	PLAYWRIGHT_MODULE="$${PLAYWRIGHT_MODULE:-$${CONDUCTOR_PLAYWRIGHT_HOME:-$${CSF_HOME:-$$HOME/.csf}/cache/playwright}/node_modules/playwright}" node scripts/prove_verification.mjs

.PHONY: prove-ports
prove-ports: $(DEPS) ## Check listener startup, conflicting reservations and real HTTP handoff
	$(PY) scripts/audit_ports.py
	$(PY) formal/runtime/prove_ports.py
	$(PY) formal/runtime/live_ports.py

.PHONY: prove-runtime
prove-runtime: $(DEPS) ## Check startup, permission, supervisor and search policies against the runtime
	$(PY) formal/runtime/prove.py

prove-budget: $(DEPS) ## Check shared spending decisions, concurrent reporting and approval
	$(PY) formal/budget/prove.py
	$(PY) scripts/prove_run_budget.py

prove-replay: $(DEPS) ## Exercise parallel conformance, divergence and restart
	$(PY) scripts/prove_parallel_replay.py
	$(PY) scripts/prove_replay_recovery.py
	$(PY) scripts/prove_measure_graph.py
	$(PY) scripts/prove_bulk_round_review.py
	$(PY) scripts/prove_replay_inputs.py
	$(PY) scripts/prove_launch_guard.py

prove-rounds: $(DEPS) ## Model-check the round rules (TLC, mutants) and replay the model against workers/common/round_rules.py
	$(PY) scripts/prove_rounds.py

.PHONY: prove-learnings prove-learnings-pg release-check verify-learning-wiring
prove-learnings: $(DEPS) ## Run learning selection regressions and fresh paired agent evals (Claude CLI and Chrome)
	@$(PY) -m pytest -q workers/tests/test_learning_release.py
	@mkdir -p reports
	@out=$$(mktemp -d "$(ROOT)/reports/learnings-XXXXXXXX"); echo "Learning evidence: $$out"; \
	  $(UV) run --isolated --no-project --python $(PY_VERSION) --with 'pytest>=8,<10' --with 'playwright==1.61.0' \
	    python -m pytest -q -s benchmarks/learnings/test_release.py --learning-evidence="$$out" --junitxml="$$out/results.xml"

prove-learnings-pg: $(DEPS) ## Exercise the hosted embedding path on a scratch local Postgres with pgvector
	@source scripts/conductor_env.sh && load_harness_environment .env && \
	  PYTHONPATH=workers $(PY) scripts/test_with_postgres.py benchmarks/learnings/test_postgres.py -q

verify-learning-wiring: $(DEPS) ## Check learning receipt inputs on the configured Conductor after registration
	@source scripts/conductor_env.sh && load_harness_environment .env && \
	  PYTHONPATH=workers $(PY) scripts/verify_learning_wiring.py

.PHONY: prove-session-network
prove-session-network: $(DEPS) ## Exercise network, protected writes, tool recovery and Docker denial (paid)
	@PYTHONPATH=workers $(PY) scripts/prove_session_network.py

.PHONY: prove-session-roles
prove-session-roles: $(DEPS) ## Exercise six roles on a running local WORKER_DOMAIN with Docker (paid)
	@PYTHONPATH=workers $(PY) scripts/prove_session_roles.py

release-check: ci prove-learnings prove-session-network ## Run CI and the paid behavioral evals before a production release

validate: ## Validate workflow and task-definition JSON
	@jq empty workers/workflows/*.json workers/workflows/taskdefs/*.json
	@python3 scripts/audit_build_graph.py

lint: $(DEPS) ## Compile Python and check shell syntax
	@$(PY) -m compileall -q console workers
	@for script in run.sh doctor.sh start_*sh workers/register.sh workers/run_workers.sh; do bash -n "$$script" || exit 1; done

test: $(DEPS) ## Run unit tests (console + workers)
	@$(PY) -m pytest console/tests workers/tests -q

# The Postgres paths (AGENTS.md, Postgres Policy): the same suite with SWARM_TEST_PG_DSN pointing at a
# scratch database on the local Postgres, which the target creates and drops whatever the result.
test-pg: $(DEPS) ## Run the unit tests with the Postgres tests on, against a scratch database. PGHOST=127.0.0.1
	@$(PY) scripts/test_with_postgres.py console/tests workers/tests -q -rs

test-ci: test ## Alias for `test` (CI unit tests)

ci: validate lint test prove-runtime prove-ports ## Run the CI quality bar

# ── Cleanup ────────────────────────────────────────────────────────────────────

clean: ## Remove virtualenvs and harness runtime state (worktrees, sessions)
	@rm -rf $(VENV) workers/.venv console/.venv \
	  $(ROOT)/.cc-worktrees $(ROOT)/.conductor-code && echo "cleaned"

.PHONY: prove-budget prove-replay prove-measurement prove-rounds help server server-stop server-logs venv console-venv register workers run console \
        auth console-actor learnings-postgres board-postgres qa pr-review watch \
        validate lint test test-pg test-ci ci clean
