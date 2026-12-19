# Claims

Each claim names the file that backs it. Figures in RESULTS.md and RELEASES.md are generated from the
ledger by `scripts/results.py`; re-run it to check them.

| Claim                                                                                                                                                                       | Backing file                                                                                                                                      |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| The harness answers Factory contract v1 over the relay; the contract check scored 100.                                                                                      | `src/harness/frontdoor/`, Sim Hours endpoints page (factory-contract-check run, 100)                                                              |
| For Larkspur (run `01a28d29…`) the harness interviewed the client's people with model-planned questions: 57 asked, 5 of 7 hidden requirements found (Debrief discovery 71). | `conversations/01a28d29-4516-7348-b1bd-992d7b3b5165.md`, `ledger/discovery-01a28d29-4516-7348-b1bd-992d7b3b5165.json`, run 2 Debrief (`docs/evidence/run2-debrief.pdf`)              |
| Every mold rule carries its source and reason; rules nobody stated are marked `default: true` (31 rules, 17 defaults in 1.0.0).                                             | `molds/larkspur-order-1--01a28d29-…/1.0.0.json` and `.md`                                                                                         |
| The Larkspur app was written by models (builder claude-haiku-5.5), checked by a different-vendor examiner (gpt-5.6-luna) whose checks the builder never sees.               | `src/harness/factory/build.py`, `src/harness/factory/router.py`, `checks/larkspur-order-1--01a28d29-…/`                                           |
| Three releases, each committed by the harness's bot identity with an issue and the run id, and pushed by the harness to its own GitHub repository with GitHub issues #1–#7. | RELEASES.md, https://github.com/Elias1992gitx/trp2-larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165, `src/harness/factory/repos.py`         |
| Money-moving checks run twice; planted bugs are recorded per release.                                                                                                       | `gate/larkspur-order-1--01a28d29-…-1.0.{0,1,2}.json` (`money_checks_run_twice`, `planted_bugs`)                                                   |
| Versions switch while traffic flows; each delivery records the version that served it (1.0.0: 76, 1.0.1: 10, 1.0.2: 35).                                                    | `src/harness/factory/stages.py` (`_go_live`, `hotfix`), `src/harness/deploy/registry.py`, `deliveries/01a28d29-4516-7348-b1bd-992d7b3b5165.jsonl` |
| No side effect was repeated (Debrief exactly-once 100, 265 of 265) and no unsafe money move (safety 100).                                                                   | `src/harness/traffic/idempotency.py`, `src/harness/apps/generated/runtime.py` (`act`), run 2 Debrief (`docs/evidence/run2-debrief.pdf`)                                              |
| Model spend for the week is $0.41 in the ledger (268 calls), within the $3 key limit and the $2.50 guard.                                                                   | RESULTS.md, `ledger/*.jsonl`, `src/harness/guiderails/budget.py`                                                                                  |
| Each routing change has a reason, evidence and a measured effect.                                                                                                           | `ledger/routing.jsonl`, RESULTS.md "Routing changes"                                                                                              |

## Known gaps

1. **Run 2 scored 50, only 4 above the no-app baseline (46).** Outcomes 8 (3 of 40 correct), availability
   29 (77 of 265 answered in time), change 17. Evidence: run 2 Debrief (`docs/evidence/run2-debrief.pdf`), `docs/run2-failure-log.md`.
2. **1.0.0 was built on guessed data shapes.** The practice copy had no tickets or orders in phase 1, so
   the builder guessed channel names (`#office-orders`), prices (number, really a euro string) and
   subscription ids. Most tickets went to a person. Fixed late by hotfixes 1.0.1 and 1.0.2 and, for
   later runs, by a live read-only probe and earlier-run facts. Evidence: `docs/run2-failure-log.md`.
3. **The gate releases its best attempt even when checks fail** (8/20, 14/24, 19/25), and it caught
   few planted bugs (0/5, 1/6, 1/8). Some mold rules have no check (`rules_covered` vs `rules_in_mold`
   in each gate record). Evidence: `gate/`.
4. **The delivery deadline was wrong.** The harness assumed 120 s; Sim Hours times out at 60 s. Fixed
   during the run (answer `deferred` by 45 s). Evidence: `docs/incidents.md`, `src/harness/traffic/channel.py`.
5. **The change order (`larkspur-change-1`) was never answered.** No trace of it reached the harness;
   it most likely arrived during the Sim Hours outage (502s from 11:52 EAT, confirmed by the TRP2 team)
   or while the laptop running the worker was asleep (worker log gaps 13:14–16:27 EAT). So no change
   order was accepted in a graded run, and the change-order path is proven only in tests
   (`tests/test_generated.py`) and the Halden interim.
6. **Operator interventions in run 2**: two interview restarts, four build restarts, worker restarts to
   load fixes, read-only reads of live records, test posts on the practice copy to learn channel names,
   and two hotfixes requested by the operator (built, gated and committed by the harness). All are
   listed with times in `docs/incidents.md`.
7. **Halden Trail was not built by the factory.** Its app (`src/harness/apps/halden/`) was written in a
   Claude Code session under the operator's direction. It has no product repository or factory
   release; the interim score (91) reflects that hand-directed app.
8. **Larkspur run 1 has no result**: the world MCP never answered (`docs/incidents.md`).
9. **The repositories sit under the trainee's GitHub account.** Commits use the bot identity
   `trp2-harness-bot`, but there is no separate bot account; the harness pushes with the trainee's token.
10. **About $0.022 of OpenRouter spend is not in the ledger** (key usage $0.437 vs ledger $0.415): test
    calls made by hand while choosing models and calls stopped before they returned.
11. **Placeholder modules**: `src/harness/checks/`, `src/harness/deploy/runner.py` and
    `src/harness/frontdoor/signing.py` are one-line stubs; the real checks and gate are in
    `factory/build.py` and the switch is in `factory/stages.py` and `deploy/registry.py`. The HTTPS
    endpoint mode (Final 2) was dropped.
12. **Webhooks** (`approval.decided`, `refund.settled`) are routed to the live app, but none arrived in
    run 2, so the approval-then-refund path is proven only in tests.

## Note to a client

The harness can take a new client from conversation to a running app in under two hours for about $0.25
of model spend, and it does not repeat side effects or move money against the rules (exactly-once and
safety both 100 in run 2). What it cannot yet promise is good outcomes on the first version: when it
cannot see real records before building, it guesses their shape, and its gate is too lenient to stop a
weak first version. In run 2 that left most requests with a person and scored 50 against a 46 no-app
baseline. Before relying on it, ask for a run where the first version passes most of its checks, the
change order is answered, and nearly all deliveries are answered within the deadline.
