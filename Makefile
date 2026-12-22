# Habitat's developer commands. Run `make help` (or just `make`) to list them.
#
# Every target wraps a `habitat` subcommand, a script or a frontend tool, so the long forms
# stay documented in one place. Override the variables on the command line, for example
#   make episode DEPARTMENT=airline TASK=3
#   make town REGIME=self_organised EXECUTOR=live
#
# The compose stack is the local runtime (design note 038): `make up` starts it, and the Run
# targets execute `habitat` inside its control container, governed by agentgateway. NATIVE=1
# runs them on the host instead, against `make dev-up`, with models called directly. Learning
# rounds run only inside experiments (note 121): `make lab` runs them, in the stack or natively.

.DEFAULT_GOAL := help
SHELL := /bin/bash

# This machine's settings, never committed (`*.env.local` is ignored), as NAME=value lines: for
# example the ssh host of the workstation (WORKSTATION=...), or a second stack that runs beside
# the first under its own name and subnet (COMPOSE_PROJECT_NAME=..., HABITAT_SUBNET_PREFIX=...).
-include make.env.local
ifdef COMPOSE_PROJECT_NAME
  export COMPOSE_PROJECT_NAME
endif
ifdef HABITAT_SUBNET_PREFIX
  export HABITAT_SUBNET_PREFIX
endif

WORKSPACE ?= examples/commerce-demo
PROFILE ?= local_fast
NATIVE ?=
# The targets that still run only on the host call models directly unless DEV_MODELS=.
DEV_MODELS ?= --direct
# runc runs the stack's gVisor services under runc, for an engine without gVisor (note 074).
SANDBOX_RUNTIME ?=
ROUND ?=
ROUND_FLAG = $(if $(ROUND),--round $(ROUND),)
DEPARTMENT ?= retail
TASK ?= 1
AGENT ?= ava
SEAT ?= customer
REGIME ?= dispatcher
EXECUTOR ?= synthetic
PLANNER ?= rule
RUN ?=
LOG ?= fixtures/sample-run/events.jsonl
# The experiment a target acts on, by name (constitution/experiments/); no default, so nothing
# spends by accident.
EXPERIMENT ?=
SPEED ?= 8
# The layer a gate, rollback or registry command acts on (design note 040).
LAYER ?= context
DECISION ?=
REASON ?=
ONCE ?=
SIGNALS ?=
DECISION_FLAG = $(if $(DECISION),--decision $(DECISION),)
BUDGET ?= 24
# People in the loop (design note 061): an episode or case to review, the verdict, why; the
# scripted person's fixture.
EPISODE ?=
VERDICT ?= ok
NOTE ?=
SCRIPT ?= examples/commerce-demo/scripted/person.yaml
ALL ?=
# The simulated person in the stack (design notes 083 and 084): `make person-serve` starts it.
# scripted (the workspace's scripted/person.yaml, until M2b), model (the workspace's personas
# through agentgateway) or off.
PERSON ?= scripted
PERSON_SCRIPT ?= $(WS)/scripted/person.yaml

JOB ?=
SERVICE ?=
PORT ?= 8090

# On the host there is no database: native commands play on the file store (the stack's
# default is Postgres, design note 150 §8, amendment of 20 Nov 2026).
HABITAT := HABITAT_STORE=files uv run --frozen --project apps/control habitat
COMPOSE := docker compose
# `make up PROFILE=test` adds the scripted model behind the gateway (note 075).
# `make up PROFILE=fast` adds the gateway's Google credentials, for agentgateway alone (note 089).
STACK_FILES := -f compose.yaml $(if $(filter runc,$(SANDBOX_RUNTIME)),-f compose.runc.yaml,) \
  $(if $(filter fast,$(PROFILE)),-f compose.fast.yaml,)
STACK_PROFILES := $(if $(filter test,$(PROFILE)),--profile test,)
# Design note 159 §2a: the workspace's name and environments, for db-init and control.
STACK_ENV = HABITAT_WORKSPACE=$(abspath $(WORKSPACE)) HABITAT_PROFILE=$(PROFILE) \
  $(shell uv run --script scripts/stack_scope.py $(WORKSPACE)) \
  $(if $(filter test,$(PROFILE)),FAKE_LLM_BASE_URL=http://scripted-model:8000/v1,)
# A terminal gets a TTY in the container (`make play`); scripts and CI do not.
TTY_FLAG := $(shell [ -t 0 ] || echo -T)
ifeq ($(NATIVE),1)
  # On the host: models without the gateway (development only: recorded as ungoverned).
  RUN_AT := $(HABITAT)
  WS := $(WORKSPACE)
  MODELS ?= --direct
else
  # In the stack: the workspace is mounted at /workspace; models go through agentgateway.
  RUN_AT := $(COMPOSE) exec $(TTY_FLAG) control habitat
  WS := /workspace
  MODELS ?=
endif
PNPM ?= $(shell command -v pnpm >/dev/null 2>&1 && echo pnpm || echo "npx --yes pnpm@12.8.1")
TAU_TAG := v2.0.0
RUN_FLAG := $(if $(RUN),--run $(RUN),)
# Design note 124: `make dev` arms and the bake-off's grid per profile.
OPTIONS ?=
BAKEOFF_OPTIONS ?= $(if $(filter workstation,$(PROFILE)),qwen2b-none qwen4b-none qwen9b-none qwen35b-none,qwen2b-none qwen4b-none e2b-none e4b-none)

.PHONY: help
help: ## List the commands
	@awk 'BEGIN {FS = ":.*## "; section = ""} \
	  /^## / {printf "\n\033[1m%s\033[0m\n", substr($$0, 4)} \
	  /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@printf "\nVariables: WORKSPACE=%s PROFILE=%s NATIVE=%s MODELS=%s (override on the command line)\n" \
	  "$(WORKSPACE)" "$(PROFILE)" "$(NATIVE)" "$(MODELS)"

## Set up

.PHONY: setup demo demo-live tau web-install hooks doctor ollama-models ollama-env serve-plan workstation-servers workstation-up workstation-tunnel lab-runner-bridge index
setup: tau web-install hooks ## Fetch τ-bench, install the frontend, install the commit hooks
	@echo "Python dependencies install on first use: every target runs through uv."

# The four local models (note 122) and the Modelfiles that give each a 16k context window.
OLLAMA_BASES := gemma4:e2b gemma4:e4b qwen3.5:2b-q4_K_M qwen3.5:4b-q4_K_M
OLLAMA_MODELS := gemma4-e2b-16k gemma4-e4b-16k qwen3.5-2b-16k qwen3.5-4b-16k

ollama-models: ## Pull the four local models and create their 16k variants on the host's Ollama
	@for base in $(OLLAMA_BASES); do ollama pull $$base; done
	@for file in $(OLLAMA_MODELS); do \
	  name=$$(sed -n 's/^#   ollama create \([^ ]*\) .*/\1/p' gateway/ollama/$$file.Modelfile); \
	  ollama create $$name -f gateway/ollama/$$file.Modelfile; done

ollama-env: ## Set the host's Ollama slots from the profile's serving plan (macOS, Homebrew service; until the next login)
	@$(HABITAT) serve-plan --workspace $(WORKSPACE) --profile $(PROFILE) --env | \
	  while IFS== read -r name value; do echo "launchctl setenv $$name $$value"; \
	  launchctl setenv "$$name" "$$value"; done
	brew services restart ollama

serve-plan: ## The sequences each model needs and the server settings, for a profile (OPTION=...)
	$(HABITAT) serve-plan --workspace $(WORKSPACE) --profile $(PROFILE) $(if $(OPTION),--option $(OPTION),)

# Design note 124, amendment §3: the workstation's servers. WORKSTATION is the ssh host (from
# the command line or make.env.local, never the repository); EXPERIMENT plans only its servers.
WS_PROFILE ?= workstation_fast
# The directory on the workstation that holds every file the servers write (B124.26), expanded
# there: ~ is the workstation user's home.
WORKSTATION_DIR ?= ~/habitat
WS_EXPERIMENT = $(if $(filter command line environment,$(origin EXPERIMENT)),$(EXPERIMENT),)
WS_PLAN = --workspace $(WORKSPACE) $(if $(WS_EXPERIMENT),--experiment $(WS_EXPERIMENT),--profile $(WS_PROFILE))
# The local port for the DGX Dashboard (GPU load and unified memory), which the workstation
# serves on its own loopback at 11000; the tunnel forwards it beside the servers' ports.
WS_DASHBOARD_PORT ?= 11000
workstation-servers: ## Each server's command for the workstation (WS_PROFILE=workstation_fast, or EXPERIMENT=...; llama-server listens on LLAMA_HOST, default 127.0.0.1)
	@$(HABITAT) serve-plan $(WS_PLAN) --commands

workstation-up: ## Replace the workstation's servers with the plan's, one at a time (WORKSTATION=<ssh host>, WORKSTATION_DIR=~/habitat, EXPERIMENT=...)
	@test -n "$(WORKSTATION)" || { echo "set WORKSTATION to the workstation's ssh host"; exit 2; }
	$(HABITAT) serve-plan $(WS_PLAN) --script | ssh $(WORKSTATION) 'HABITAT_DIR=$(WORKSTATION_DIR) bash -s'
	@echo "DGX Dashboard: run make workstation-tunnel, then open http://localhost:$(WS_DASHBOARD_PORT)"

workstation-tunnel: ## Forward the servers' ports and the DGX Dashboard from the workstation's loopback to this machine (WORKSTATION=<ssh host>, WS_DASHBOARD_PORT=11000; leave running)
	@test -n "$(WORKSTATION)" || { echo "set WORKSTATION to the workstation's ssh host"; exit 2; }
	@echo "DGX Dashboard: http://localhost:$(WS_DASHBOARD_PORT) (ssh -N -L $(WS_DASHBOARD_PORT):localhost:11000 $(WORKSTATION))"
	$$($(HABITAT) serve-plan $(WS_PLAN) --tunnel $(WORKSTATION)) -L $(WS_DASHBOARD_PORT):localhost:11000

index: ## Index the interactions of the record's graded episodes not indexed yet (design note 159 §2a)
	$(STACK_ENV) $(COMPOSE) $(STACK_FILES) --profile tools run --rm dataset-index

lab-runner-bridge: ## Serve a local agent harness as the lab runner model (HARNESS=claude_code|codex|cursor, LAB_RUNNER_PORT=8290, EFFORT=high; leave running; design note 142)
	$(HABITAT) lab-runner-bridge --harness $(or $(HARNESS),claude_code) --port $(or $(LAB_RUNNER_PORT),8290) \
	  $(if $(EFFORT),--effort $(EFFORT))

tau: ## Clone τ-bench at the pinned tag into .vendor/ (gitignored)
	@test -d .vendor/tau2-bench || git clone --depth 1 --branch $(TAU_TAG) \
	  https://github.com/sierra-research/tau2-bench.git .vendor/tau2-bench

web-install: ## Install the frontend's dependencies
	$(PNPM) -C web install --frozen-lockfile

hooks: ## Install the pre-commit hooks (secret scan, formatting, the offline suite)
	uvx pre-commit install

demo: ## A recorded experiment on the page, on :8095: no model, no keys, no Docker
	HABITAT_STORE=files uv run --script scripts/demo.py recorded

demo-live: ## The simulated organisation played on the stub model: no model, no spend; same page (removes runs/demo first)
	HABITAT_STORE=files uv run --script scripts/demo.py live

doctor: ## Show what this machine can run
	$(HABITAT) doctor --workspace $(WORKSPACE)

## Check

.PHONY: check web-check e2e e2e-live api-types container-test db-test
# The apps whose Dockerfile has a `test` stage (APPS=a,b chooses some).
APPS ?=
COMMA := ,
TEST_STAGES = $(if $(APPS),$(subst $(COMMA), ,$(APPS)),$(patsubst apps/%/Dockerfile,%,$(shell grep -l '^FROM .* AS test$$' apps/*/Dockerfile)))
check: ## Format, lint, types, import contracts and offline tests of every Python project
	uv run --script scripts/check.py

web-check: ## Biome, TypeScript, Vitest and the export scan of the frontend
	cd web && node_modules/.bin/biome check . && node_modules/.bin/tsc --noEmit \
	  && node_modules/.bin/vitest run && $(MAKE) -C .. web-build

e2e: web-build ## Playwright scenarios of the map against recorded replays (note 146)
	cd web && node_modules/.bin/playwright test --pass-with-no-tests

e2e-live: ## Live browser scenarios against a running floor (`make serve` first; LIVE_URL=...)
	cd web && HABITAT_LIVE_URL=$${LIVE_URL:-http://127.0.0.1:$(PORT)} \
	  node_modules/.bin/playwright test -c playwright.live.config.ts

api-types: ## Regenerate the frontend's types from the control API's OpenAPI document
	cd web && node scripts/gen-api.ts

container-test: ## Build each app image's `test` stage, which runs its offline suite (APPS=env,grader)
	@for app in $(TEST_STAGES); do echo "== $$app"; \
	  docker build --target test --output type=cacheonly -f apps/$$app/Dockerfile . || exit 1; \
	done

# Design note 150: everything that needs Postgres, the collector or the gateway is marked
# `docker` and runs here, never in `make check`. The containers are throwaway ones named
# habitat-night-*, on ports of their own (Postgres on 55432), removed when the tests end.
db-test: ## The record's ports and the Postgres adapters' features against a throwaway Postgres 17, the pinned collector and gateway (Docker)
	cd apps/control && uv run --frozen pytest -q -p no:cacheprovider -m docker tests
	cd apps/env && uv run --frozen pytest -q -p no:cacheprovider -m docker tests/test_trace_context_live_feature.py
	cd apps/dataset && uv run --frozen pytest -q -p no:cacheprovider -m docker tests
	cd apps/learn && uv run --frozen pytest -q -p no:cacheprovider -m docker tests
	cd checks && uv run --frozen pytest -q -p no:cacheprovider -m "docker and not live" tests/test_sealed_traces_feature.py

## Stub model (offline, the hosted models' shape; design notes 068 to 071)

STUB_PORT ?= 18690
STUB_LATENCY ?= 1:3
STUB_THROTTLE ?= 0.05
GRADER_WORKERS ?= 3

.PHONY: stub stub-gate prices spend
# Design note 088: a calibration file replays the hosted models' recorded shape (after M2b).
CALIBRATION ?=
CALIBRATION_ENV = $(if $(CALIBRATION),HABITAT_STUB_CALIBRATION=$(abspath $(CALIBRATION)),)

stub: ## The stub model on 127.0.0.1:STUB_PORT (export FAKE_LLM_BASE_URL=http://127.0.0.1:STUB_PORT/v1; CALIBRATION=file)
	$(CALIBRATION_ENV) uv run --frozen --project apps/stub habitat-stub serve --port $(STUB_PORT) \
	  --latency $(STUB_LATENCY) --throttle $(STUB_THROTTLE)

stub-gate: ## A 400-episode gate against the stub at its slots, against the Speed arithmetic (nightly; not in check)
	$(CALIBRATION_ENV) uv run --frozen --project apps/control python scripts/stub_gate.py --stub-port $(STUB_PORT) \
	  --latency $(STUB_LATENCY) --throttle $(STUB_THROTTLE) --grader-workers $(GRADER_WORKERS) \
	  $(if $(RUN),--run $(RUN),)

prices: ## Every role's model and price per million tokens under a profile (PROFILE=fast)
	$(HABITAT) prices --workspace $(WORKSPACE) --profile $(PROFILE)

spend: ## Calls, tokens and dollars per role over a run's episodes (RUN=...)
	$(HABITAT) spend --workspace $(WORKSPACE) $(RUN_FLAG)

## Fast profile (Google Cloud's eu endpoint through agentgateway; design notes 087 to 089)

# The gateway's credentials live in their own gcloud directory, never the repository (note 089).
FAST_GCLOUD ?= $(HOME)/.config/habitat/gcloud
GATEWAY_SA ?= habitat-gateway@$(GOOGLE_CLOUD_PROJECT).iam.gserviceaccount.com
CAP ?= 1.00
CALLS ?=
SPANS ?=
CALIBRATION_OUT ?= apps/stub/calibration/fast.json

.PHONY: fast-credentials contracts stub-calibrate
fast-credentials: ## Write the gateway's impersonated credentials for agentgateway (GOOGLE_CLOUD_PROJECT=...; opens a browser)
	@test -n "$(GOOGLE_CLOUD_PROJECT)" || (echo "set GOOGLE_CLOUD_PROJECT to the project id" >&2; exit 2)
	@mkdir -p $(FAST_GCLOUD) && chmod 700 $(FAST_GCLOUD)
	CLOUDSDK_CONFIG=$(FAST_GCLOUD) gcloud auth application-default login \
	  --impersonate-service-account=$(GATEWAY_SA)

contracts: ## Contract tests per role on the eu endpoint through agentgateway, under a spend cap (CAP=1.00 dollars; live)
	cd apps/control && HABITAT_CONTRACT_CAP_USD=$(CAP) uv run --frozen pytest -m live -q \
	  -p no:cacheprovider tests/test_contracts_feature.py -rs

stub-calibrate: ## A calibration file for the stub from recorded calls (CALLS=calls.jsonl SPANS=traces.jsonl; note 088)
	uv run --frozen --project apps/stub habitat-stub calibrate \
	  $(foreach f,$(CALLS),--calls $(abspath $(f))) $(foreach f,$(SPANS),--spans $(abspath $(f))) \
	  --out $(abspath $(CALIBRATION_OUT))

## Watch

.PHONY: web-art web-build web-dev replay sample capture diagrams
web-art: ## Compile the sprite sources in web/art into the atlas in web/public/art (design note 146)
	cd web && node scripts/art.ts

web-build: web-art ## Build the frontend as a static export into web/out
	cd web && NEXT_TELEMETRY_DISABLED=1 node_modules/.bin/next build && node scripts/scan.ts out

web-dev: ## Frontend dev server, with /api proxied to a control app on port 8080
	cd web && $(PNPM) dev

replay: ## Serve a recorded run read-only on http://127.0.0.1:8080 (LOG=..., SPEED=..., WORKSPACE=... draws its town)
	$(HABITAT) replay $(LOG) --speed $(SPEED)$(if $(WORKSPACE), --workspace $(WORKSPACE))

sample: ## Regenerate the synthetic sample run with the town engine
	uv run --script fixtures/sample-run/generate.py

capture: web-build ## Stills and a short video of a replay's map at 720p and 1080p (LOG=..., WORKSPACE=... draws its organisation)
	$(HABITAT) capture $(LOG)$(if $(STAGE_WORKSPACE), --workspace $(STAGE_WORKSPACE))

# Design note 146, step 7: the run a stage video replays: a run directory, its events.jsonl, or
# a run exported into runs/ (`make export RUN=...`).
STAGE_LOG = $(if $(wildcard $(RUN)/events.jsonl),$(RUN)/events.jsonl,$(if $(filter %.jsonl,$(RUN)),$(RUN),runs/$(RUN)/events.jsonl))

# The declaration the replay serves, only when WORKSPACE is given: the default workspace is not
# every run's organisation.
STAGE_WORKSPACE = $(if $(filter command line environment,$(origin WORKSPACE)),$(WORKSPACE))

.PHONY: stage-join
stage-join: ## A comparison's log and its gate's log as one replay file for the stage (COMPARISON=... GATE=... OUT=...; note 145)
	@test -n "$(COMPARISON)" -a -n "$(GATE)" -a -n "$(OUT)" || (echo "set COMPARISON, GATE and OUT to events.jsonl files" >&2; exit 2)
	uv run --script scripts/stage_join.py $(COMPARISON) $(GATE) $(OUT)

.PHONY: stage-video
stage-video: web-build ## The room's replay of the map as a 1080-line video, the same frames each time (RUN=... WORKSPACE=... SECONDS=90 FPS=25 FRAMES=...; note 146)
	@test -n "$(RUN)" || (echo "set RUN to a run directory, its events.jsonl or a run in runs/" >&2; exit 2)
	@test -f "$(STAGE_LOG)" || (echo "no event log at $(STAGE_LOG)" >&2; exit 2)
	cd web && HABITAT_CAPTURE_LOG=$(abspath $(STAGE_LOG)) HABITAT_STAGE_SECONDS=$(or $(SECONDS),90) \
	  $(if $(STAGE_WORKSPACE),HABITAT_CAPTURE_WORKSPACE=$(abspath $(STAGE_WORKSPACE))) \
	  HABITAT_STAGE_FPS=$(or $(FPS),25) $(if $(FRAMES),HABITAT_STAGE_FRAMES=$(FRAMES)) \
	  node_modules/.bin/playwright test -c playwright.capture.config.ts --project stage-video

diagrams: ## Rebuild the overview diagrams
	uv run --script scripts/build_diagrams.py

## Stack

.PHONY: up down ps logs secrets dev-up dev-down orchestrate export stack-e2e
up: secrets ## Build and start the compose stack; the app is on http://127.0.0.1:8080 (PROFILE=test: scripted)
	$(STACK_ENV) $(COMPOSE) $(STACK_FILES) $(STACK_PROFILES) up -d --build --wait

down: ## Stop the stack (runs and the scheduler log stay in the control-data volume)
	$(COMPOSE) --profile test down

ps: ## The stack's services and their health
	$(COMPOSE) ps

logs: ## Follow the stack's logs (SERVICE=control|env|grader|rollout|agentgateway|...)
	$(COMPOSE) logs -f --tail=100 $(SERVICE)

secrets: ## Create the stack's secret files under runs/secrets/ once (gitignored)
	@mkdir -p runs/secrets && chmod 700 runs/secrets
	@for name in postgres-password sealed-token control-db-password grader-db-password gateway-db-password \
	    reader-db-password measurer-db-password tracker-db-password intake-db-password; do \
	  test -s runs/secrets/$$name || (umask 077 && openssl rand -hex 32 > runs/secrets/$$name); \
	done
	@# The collector's token for control's ingest (note 150 §7): no newline, it is sent as a
	@# header; the prefix keeps it a string where the collector reads the file as YAML.
	@test -s runs/secrets/ingest-token || (umask 077 && printf 'hab-ingest-%s' "$$(openssl rand -hex 32)" > runs/secrets/ingest-token)
	@# The gateway's credential for the env runtime (note 076): no newline, it is sent as a header.
	@test -s runs/secrets/gateway-token || (umask 077 && printf '%s' "$$(openssl rand -hex 32)" > runs/secrets/gateway-token)
	@# The gateway's credential for the learning harness's servers (note 160, stage B), its own.
	@test -s runs/secrets/harness-token || (umask 077 && printf '%s' "$$(openssl rand -hex 32)" > runs/secrets/harness-token)
	@# The key canary (note 078): shaped like a gateway key, planted in the rollout's environment.
	@test -s runs/secrets/key-canary || (umask 077 && printf 'hab-%s\n' "$$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '=\n')" > runs/secrets/key-canary)
	@test -s runs/secrets/rollout.env || (umask 077 && printf 'HABITAT_GATEWAY_KEY=%s\n' "$$(cat runs/secrets/key-canary)" > runs/secrets/rollout.env)

dev-up: ## Development only: the apps as native processes, without gateway or traces
	$(HABITAT) up --workspace $(WORKSPACE)

dev-down: ## Stop the native processes
	$(HABITAT) down

orchestrate: ## Development only: the orchestrator and the app natively (NATIVE=1 jobs)
	$(HABITAT) orchestrate --serve --workspace $(WORKSPACE)

# The profile is the stack's own unless PROFILE is given (scripts/stack_e2e.py reads it).
STACK_E2E_PROFILE = $(if $(filter command line environment,$(origin PROFILE)),--profile $(PROFILE),)
stack-e2e: ## A layers run that survives a restart and a gate the person job answers, in the stack (`make up PROFILE=test WORKSPACE=fixtures/library-desk` first)
	uv run --script scripts/stack_e2e.py --project $${COMPOSE_PROJECT_NAME:-habitat} $(STACK_E2E_PROFILE) \
	  --person $(PERSON)

export: ## Copy a run out of the stack into runs/ to replay or share it (RUN=...)
	@test -n "$(RUN)" || (echo "RUN= names the run" && exit 2)
	$(COMPOSE) cp control:/data/$(RUN) runs/$(RUN)

## Run

.PHONY: validate episode play dev bakeoff
validate: ## Check the workspace and run its grader tests
	$(RUN_AT) validate $(WS)

episode: ## Run and grade one episode (DEPARTMENT=..., TASK=...)
	$(RUN_AT) episode --workspace $(WS) --department $(DEPARTMENT) --task $(TASK) \
	  --profile $(PROFILE) $(MODELS) $(RUN_FLAG)

dev: ## The dev panel against its 10-minute budget; exits 3 over it (OPTIONS="a b" for one arm each)
	$(RUN_AT) dev --workspace $(WS) --profile $(PROFILE) $(MODELS) $(foreach o,$(OPTIONS),--option $(o))

bakeoff: ## The dev panel once per model option of the profile (BAKEOFF_OPTIONS=...; note 124)
	$(RUN_AT) dev --workspace $(WS) --profile $(PROFILE) $(MODELS) $(foreach o,$(BAKEOFF_OPTIONS),--option $(o))

play: ## Play the customer or the agent in the terminal (SEAT=customer|agent)
	$(RUN_AT) play --workspace $(WS) --department $(DEPARTMENT) --task $(TASK) \
	  --as $(SEAT) --profile $(PROFILE) $(MODELS) $(RUN_FLAG)

## Jobs (the orchestrator runs them in the background; note 037)

.PHONY: town matrix serve experiment jobs job job-logs pause resume cancel rerun
town: ## Queue a working day on the floor (REGIME=..., EXECUTOR=synthetic|matrix|live)
	$(RUN_AT) jobs submit town --workspace $(WS) --regime $(REGIME) --executor $(EXECUTOR) \
	  --planner $(PLANNER) --profile $(PROFILE) $(MODELS) $(RUN_FLAG)

matrix: ## Queue the score matrix: real attempts per configuration class
	$(RUN_AT) jobs submit matrix --workspace $(WS) --profile $(PROFILE) $(MODELS)

serve: ## Queue a live floor with the visit API on 127.0.0.1:PORT (PORT=8090 to 8094)
	$(RUN_AT) jobs submit serve --workspace $(WS) --regime $(REGIME) --port $(PORT) \
	  --profile $(PROFILE) $(MODELS) $(RUN_FLAG)

experiment: ## Queue an experiment: its matrix, then one job per arm and seed (EXPERIMENT=...)
	$(RUN_AT) jobs submit experiment $(EXPERIMENT) --workspace $(WS) --profile $(PROFILE) $(MODELS)

jobs: ## Every job, its status and its progress
	$(RUN_AT) jobs list

job: ## One job's spec, attempts and checkpoints (JOB=...)
	$(RUN_AT) jobs show $(JOB)

job-logs: ## One job's output (JOB=...)
	$(RUN_AT) jobs logs $(JOB)

pause: ## Pause a job; its run resumes from its log (JOB=...)
	$(RUN_AT) jobs pause $(JOB)

resume: ## Resume a paused job (JOB=...)
	$(RUN_AT) jobs resume $(JOB)

cancel: ## Cancel a job (JOB=...)
	$(RUN_AT) jobs cancel $(JOB)

rerun: ## Queue a job's spec again as a new run (JOB=...)
	$(RUN_AT) jobs rerun $(JOB)

## Layer experiments (design note 098): what optimising each layer buys, within a token budget

# EXPERIMENT=... names the spec in constitution/experiments/ (layers-retail: up to 10 euros a
# seed); `make lab-plan` first shows what it would spend.
LAB_EXPERIMENT = $(EXPERIMENT)
SEED ?=
SEED_FLAG = $(if $(SEED),--seed $(SEED),)
CAMPAIGN ?=

.PHONY: lab-plan lab lab-jobs lab-report lab-simulate lab-campaign lab-campaign-report lab-campaign-simulate
lab-plan: ## What a layer experiment would do and cost, from its spec and priors; spends nothing (EXPERIMENT=layers-retail)
	$(RUN_AT) experiment $(LAB_EXPERIMENT) --plan --workspace $(WS) --profile $(PROFILE) $(MODELS) $(SEED_FLAG)

lab: ## Run a layer experiment here, every seed in turn (SEED=0 for one); prints its scorecard
	$(RUN_AT) experiment $(LAB_EXPERIMENT) --workspace $(WS) --profile $(PROFILE) $(MODELS) $(SEED_FLAG)

lab-jobs: ## The same as jobs in the stack, one per seed in order; they resume after a restart
	$(RUN_AT) jobs submit experiment $(LAB_EXPERIMENT) --workspace $(WS) --profile $(PROFILE) $(MODELS)

lab-report: ## The scorecards of a layer experiment's finished runs (EXPERIMENT=...)
	$(RUN_AT) experiment $(LAB_EXPERIMENT) --report --workspace $(WS) --profile $(PROFILE) $(MODELS) $(SEED_FLAG)

lab-simulate: ## The runner on the synthetic world: no stack, no model, no cost (EXPERIMENT=...)
	$(HABITAT) experiment $(LAB_EXPERIMENT) --simulate --workspace $(WORKSPACE) --profile $(PROFILE) $(SEED_FLAG)

lab-campaign: ## Every run of a campaign as jobs in the stack, each only while the cap fits (CAMPAIGN=...)
	$(RUN_AT) jobs submit experiment $(CAMPAIGN) --workspace $(WS) --profile $(PROFILE) $(MODELS)

lab-campaign-report: ## A campaign's runs pooled per layer, with intervals over runs (CAMPAIGN=...)
	$(RUN_AT) experiment $(CAMPAIGN) --report --workspace $(WS) --profile $(PROFILE) $(MODELS)

lab-campaign-simulate: ## A whole campaign on the synthetic world, then its pooled report; no cost (CAMPAIGN=...)
	$(HABITAT) experiment $(CAMPAIGN) --simulate --workspace $(WORKSPACE) --profile $(PROFILE)

## Baseline conditions (design note 119): measured once per version, under their own budget

# A lineage in constitution/baseline-conditions.yaml. An experiment that names it generates
# and measures its first version and every new scan on its first submission (note 134); a
# person adopts candidates or rolls back with `habitat baseline adopt`. BUDGET is a
# measurement's own cap in euros when a person asks for one here.
BASELINE ?=

.PHONY: baseline-status measure-baseline
baseline-status: ## A baseline's version, what its condition holds and lacks, and the cost (BASELINE=retail)
	@test -n "$(BASELINE)" || { echo "set BASELINE to a baseline in constitution/baseline-conditions.yaml"; exit 2; }
	$(RUN_AT) baseline status $(BASELINE) --workspace $(WS) --profile $(PROFILE)

measure-baseline: ## Queue the measurement of what a baseline's condition lacks, joining one already queued (BASELINE=..., BUDGET=euros)
	@test -n "$(BASELINE)" || { echo "set BASELINE to a baseline in constitution/baseline-conditions.yaml"; exit 2; }
	@test "$(origin BUDGET)" = "command line" || { echo "set BUDGET to the measurement's own cap in euros (make baseline-status shows the estimate)"; exit 2; }
	$(RUN_AT) baseline measure $(BASELINE) --budget $(BUDGET) --workspace $(WS) --profile $(PROFILE) $(MODELS)

## Gates and people (in the stack; NATIVE=1 on the host). Rounds run only inside experiments (note 121)

.PHONY: gate approve decline person-serve registry rollback
gate: ## Gate the agent's newest candidate on a layer; a person promotes (LAYER=context|harness)
	$(RUN_AT) gate --workspace $(WS) --agent $(AGENT) --layer $(LAYER) \
	  --profile $(PROFILE) $(MODELS) $(RUN_FLAG)

approve: ## Approve the agent's waiting decision on a layer (LAYER=..., DECISION=seq or the latest)
	$(RUN_AT) approve --workspace $(WS) --agent $(AGENT) --layer $(LAYER) $(DECISION_FLAG) $(RUN_FLAG)

decline: ## Decline the agent's waiting decision on a layer (LAYER=..., DECISION=..., REASON=...)
	$(RUN_AT) decline --workspace $(WS) --agent $(AGENT) --layer $(LAYER) $(DECISION_FLAG) \
	  $(RUN_FLAG) $(if $(REASON),--reason "$(REASON)",)

# Design note 083: the person serves the workspace run (or RUN) and the signal runs.
WS_NAME = $(shell sed -n 's/^name: *//p' $(WORKSPACE)/habitat.yaml)
PERSON_RUNS = --run $(or $(RUN),$(WS_NAME)) $(foreach r,$(SIGNALS),--run $(r))
PERSON_MODE = $(if $(filter scripted,$(PERSON)),--scripted $(PERSON_SCRIPT),)

person-serve: ## The simulated person as a job in the stack: answers what people may delegate (PERSON=scripted|model; SIGNALS=floor runs)
ifeq ($(filter scripted model,$(PERSON)),)
	@echo "the simulated person is off (PERSON=$(PERSON)); only real people answer"
else
	$(RUN_AT) jobs submit person --workspace $(WS) --profile $(PROFILE) $(MODELS) \
	  $(PERSON_RUNS) $(PERSON_MODE)
endif

registry: ## The agent's active artefact per layer, its candidates and decisions
	$(RUN_AT) registry --workspace $(WS) --agent $(AGENT) $(RUN_FLAG)

rollback: ## Roll one layer of the agent back (LAYER=context|harness)
	$(RUN_AT) rollback --workspace $(WS) --agent $(AGENT) --layer $(LAYER) $(RUN_FLAG)

## Plugins (code-level self-modification; notes 051 to 053; plugin tests in the stack's pool, note 074)

.PHONY: plugins plugin-test plugin-approve
PLUGIN ?= argument_repair
PLUGIN_ID ?=
plugins: ## The workspace's seed plugins and every plugin artefact in the run, with its standing
	$(RUN_AT) plugin list --workspace $(WS) $(RUN_FLAG)

plugin-test: ## Run a plugin's constitution suite in the sandbox (the pool in the stack; PLUGIN=... or PLUGIN_ID=...)
	$(RUN_AT) plugin test $(or $(PLUGIN_ID),$(PLUGIN)) --workspace $(WS) $(RUN_FLAG)

plugin-approve: ## A person approves a tested plugin after reading it (PLUGIN_ID=...)
	@test -n "$(PLUGIN_ID)" || { echo "set PLUGIN_ID to the plugin artefact's id (make plugins)"; exit 2; }
	$(RUN_AT) plugin approve $(PLUGIN_ID) --workspace $(WS) $(RUN_FLAG)

## Recursion: improver configs and the meta gate (native; notes 048 to 050 and 121)

.PHONY: gate-meta improvers rollback-improver
KIND ?= gepa
PROBE_AGENT ?= $(AGENT)
META_BUDGET ?=
gate-meta: ## The meta gate on fresh seeds for the kind's newest config; a person promotes
	$(HABITAT) gate --workspace $(WORKSPACE) --layer improver --kind $(KIND) \
	  --probe-agent $(PROBE_AGENT) --profile $(PROFILE) $(DEV_MODELS)

improvers: ## The active improver configs with their track records
	$(HABITAT) improver show --workspace $(WORKSPACE)

rollback-improver: ## Put the kind's previous improver config back (KIND=gepa)
	$(HABITAT) rollback --workspace $(WORKSPACE) --layer improver --kind $(KIND)


## People in the loop

.PHONY: review requests person scorecard rescore
review: ## A person reviews an episode or a case (EPISODE=..., VERDICT=ok|rework|grade_wrong, NOTE=...)
	$(HABITAT) review $(EPISODE) --verdict $(VERDICT) --note "$(NOTE)" --workspace $(WORKSPACE) $(RUN_FLAG)

requests: ## Requests to people in the run, by route and loop (ALL=1: answered ones too)
	$(HABITAT) requests list --workspace $(WORKSPACE) $(RUN_FLAG) $(if $(ALL),--all,)

person: ## The scripted person answers the run's open requests it may (SCRIPT=...)
	$(HABITAT) person answer --scripted $(SCRIPT) --workspace $(WORKSPACE) $(RUN_FLAG)

scorecard: ## The scorecard per agent, department and environment, people counted twice
	$(HABITAT) scorecard --workspace $(WORKSPACE) $(RUN_FLAG)

rescore: ## Decide a recorded gate decision again under gate.yaml (LOG=..., DECISION=seq)
	$(HABITAT) rescore --log $(LOG) --decision $(DECISION) --workspace $(WORKSPACE)

## Judges (native; the host is HABITAT_JUDGES; notes 079 to 081)
# HABITAT_JUDGES=scripted:<file> answers from a fixture file; genai_eval needs the Google
# Cloud project. No judge platform is part of the stack (note 150 §10): the `langfuse` host
# and its commands (`habitat judges push`, `habitat judges pull`) stay as an option for a
# workspace that runs a Langfuse elsewhere, with no target here.

.PHONY: judges-check judges-score judges-calibration
judges-check: ## Check the workspace's rubrics in constitution/judges/
	$(HABITAT) judges check --workspace $(WORKSPACE)

judges-score: ## Judge the run's unscored train and validation episodes (HABITAT_JUDGES=..., RUN=...)
	$(HABITAT) judges score --workspace $(WORKSPACE) --profile $(PROFILE) $(DEV_MODELS) $(RUN_FLAG)

judges-calibration: ## The judges' agreement with people's reviews, real and simulated apart (RUN=...)
	$(HABITAT) judges calibration --workspace $(WORKSPACE) $(RUN_FLAG)

## Infrastructure

.PHONY: gateway docker-build docker-run clean
gateway: ## Render the agentgateway configuration for the workspace
	OLLAMA_BASE_URL=$${OLLAMA_BASE_URL:-http://host.docker.internal:11434/v1} \
	  $(HABITAT) gateway render --workspace $(WORKSPACE)

docker-build: ## Build the control image (it serves the sample run)
	docker build -f apps/control/Dockerfile -t habitat .

docker-run: ## Watch the sample run from the image on http://127.0.0.1:8080
	docker run --rm -p 8080:8080 habitat

clean: ## Remove caches and build output (never runs/ or .vendor/)
	find . -name __pycache__ -type d -prune -not -path './.vendor/*' -exec rm -rf {} +
	rm -rf .ruff_cache .pytest_cache web/.next web/test-results web/playwright-report
