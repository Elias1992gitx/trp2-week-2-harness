# Design

The harness takes an order from Sim Hours, finds out what the client's people know, builds an app with
models, checks it with an examiner the builder never sees, releases it, serves its live traffic, and
switches versions while traffic keeps flowing. One Python process (`uv run harness`) does all of it.

## Front door

`src/harness/frontdoor/relay.py` connects out to the Sim Hours relay with the relay key and polls the
inbox. Each item is a Factory contract v1 call (`describe`, `submit_order`, `order_status`, `deliver`), a
webhook or a health probe. `tools.py` answers the calls. `submit_order` answers within its 10 s budget
and starts the order's work in the background (`after_reply`), so the relay is never blocked by a build.
The worker reconnects with backoff (1 s up to 30 s) after any relay error. On restart it resumes
unfinished orders from the store (`stages.unfinished_orders`).

State lives in sqlite (`workspace/state.db`, table `kv(ns, key, value)`): orders, worlds (tokens per
run), products, the run-once store and delivery results. Tokens stay in the store and `.env` and never
reach a log, a commit or a prompt.

## Discovery and the mold

`stages.discover_generic` runs before any code is written:

1. **Read the client's systems.** `build.probe` calls every read-only tool on the practice copy
   (policies first, then a second pass with ids found in the first) and saves the answers to
   `docs/world-samples/<run>.json`. Since run 2 it also reads the live app copy read-only
   (`_probe_live`), and adds facts observed live in earlier runs of the same order
   (`_earlier_observations`: channel names, data shapes, id patterns, each marked with its run).
2. **Interview the people** (`discovery/interviewer.py`). A planner model writes round-1 questions per
   person from the brief, the tool list and the written policies (one fact per question, under 120
   characters, sent to the owner of that area, never asking what a policy already states). Round 2 asks
   follow-ups on the answers. At most 56 questions per order. Every question and answer goes to
   `conversations/<run>.md`; an interrupted interview resumes from that file.
3. **Write the mold** (`discovery/mold.py`). A model turns the conversation and the written policies into
   numbered rules (`R1`…), each with its source (`person:<id>` or `policy:<tool>`) and its reason.
   Rules nobody stated are marked `default: true` with the reason the default was chosen (for example
   "every refund goes to approval: no limit was ever stated"). Molds are saved per version under
   `molds/<product>/` and committed to the product repository as `releases/<v>/mold.json`.

## Stages and routing

`factory/build.py` runs **implement → examine → gate → repair (×2) → planted-bug test → commit**.
Every model call goes through `factory/models.py` (OpenRouter), which writes one ledger row per call
(`ledger/<product>.jsonl`: model, tokens, cost, seconds, outcome) and stops when the budget guard
($2.50 of the key's $3 weekly limit, `guiderails/budget.py`) would be passed. Routes are in
`factory/router.py`:

| Stage                               | Model                           | Why                                                                       |
| ----------------------------------- | ------------------------------- | ------------------------------------------------------------------------- |
| analyse (interview planning)        | deepseek-v4.1-flash             | cheap, good at structured planning                                        |
| mold                                | claude-haiku-5.5                | on the critical path; a reasoning model stalled here                      |
| implement, repair                   | claude-haiku-5.5, reasoning off | fast and complete code; hidden reasoning ate the whole budget twice       |
| examine (writes checks)             | gpt-5.6-luna                    | a different vendor from the builder, so it does not share its blind spots |
| read (the live app's judge/extract) | deepseek-v4.1-flash, 400 tokens | cheapest per call; runs once per ambiguous ticket                         |

Every routing change is appended to `ledger/routing.jsonl` with its reason and evidence;
`scripts/results.py` measures its effect from the ledger (RESULTS.md).

## Checks and the gate

The examiner gets the mold, the tool list and the sample data, never the builder's code. It writes
holdout checks as JSON: a delivery, the world it sees (fixtures), the tools that must and must not be
called, and the expected status. They are written to `checks/<product>/<version>.json`, which no
builder prompt ever includes; the builder only learns which checks failed and why during repair.
`validate_checks` sets aside checks that are impossible (unknown tools, a tool both required and
forbidden) and records them.

The gate runs each check against the candidate code in a fake world (`apps/generated/runtime.py`,
`FakeSvc`). Checks that move money run twice to prove the second run does nothing. The fake world
rejects channel names the live world did not accept. The planted-bug test mutates the code (for
example `<=` to `<`) and counts a bug as caught only when a check that passed on the clean code fails.
Results are in `gate/<product>-<version>.json` (passed, total, rules covered, rules in the mold,
planted bugs).

Release rule: the best attempt is released even when not every check passes. A person can hold a
release with the gate file. This is a known weakness (CLAIMS.md).

## Deployment and the traffic channel

A released version is a Python module (`products/<product>/releases/<v>/app.py`) loaded by
`apps/generated/app.py`. `deploy/registry.py` keeps every registered version and which one is live.
`traffic/channel.py` passes each `deliver` to the live version:

- **Repeats**: the result is stored per run and `request_id` (`traffic/idempotency.once`); a repeat,
  even a concurrent one, gets the first result.
- **Side effects at most once**: the app's `svc.act(tool, key, …)` keys each changing call per run and
  product, shared by every version, so a version switch cannot repeat a refund.
- **Deadline**: Sim Hours waits 60 s. The channel answers by 45 s; if the work is not done it answers
  `deferred` and finishes in the background, and a repeat then gets the final result.
- **Failure**: if the app raises, `safe_handoff` hands the ticket to a person and moves no money.
- Every delivery is logged to `deliveries/<run>.jsonl` with the version that served it.

## How a change goes live

A change order (`submit_order` with kind `change`) rebuilds the mold with the change text, then builds
the next minor version on top of the live code. It starts fresh from the mold only when the live version
passed under 80% of its gate and is not a hotfix; a fresh build is given every recorded finding so it
keeps the live fixes. A hotfix (`uv run harness hotfix <product> <reason>`) builds the next patch
version from the same mold, on top of the live code when that is already a hotfix. Hotfixes and change
orders for one product build one at a time (`stages.build_lock`), so a change order waits for a hotfix
in progress and builds on it.

Each hotfix reason is saved as a finding (`observed:finding:*` in `docs/world-samples/<run>.json`,
`stages._record_finding`). Later builds of the same run, and the first build of later runs of the same
order (`_earlier_observations`), are given every finding. A ticket sent again under a new request id
gets the decision it got the first time (`traffic/channel.py`, `_ticket_key`), unless that decision was
an error fallback. Either way the new version is registered **beside** the live one and
then made live (`stages._go_live`): the next delivery goes to it, deliveries already running finish on
the old one, and traffic never stops. Each version is committed to the product repository with an
issue and published (`factory/repos.py`: GitHub repo, push, issues). For a change order the harness
then calls `report_change_live` with the commit; a hotfix is not a change order and reports nothing to
Sim Hours.
