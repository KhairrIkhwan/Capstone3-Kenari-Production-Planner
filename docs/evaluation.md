# Evaluation

The baseline and planner each ran from a fresh copy of the same scenario. Both used the supplied simulator’s scoring rules. The planner’s historical inputs were the supplied CSVs. Heuristic settings were fixed on practice data before generating the 25-day holdout with seed **184723**. The holdout includes different order arrivals, a partly degraded station, a bilingual breakdown notice, a BOM switch, a quarantine, a yield change, a delay, an ambiguous notice and prompt injection text.

## Simulator results

| Scenario | Baseline score | Planner score | Cost reduction | On-time baseline → planner | Completed baseline → planner | Executed material shortfalls baseline → planner |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Practice 1 | RM 60,669.20 | RM 50,681.77 | 16.5% | 32.8% → 57.8% | 41 → 58 | 18 → 0 |
| Practice 2 | RM 63,309.82 | RM 50,015.90 | 21.0% | 61.3% → 80.6% | 48 → 58 | 2 → 0 |
| Holdout | RM 7,137.12 | RM 4,838.80 | 32.2% | 83.3% → 90.7% | 48 → 54 | 9 → 0 |

On-time percentage follows the simulator’s denominator of non-cancelled orders received, including orders due after the final simulated day. A shortfall event means the simulator curtailed a submitted run specifically for a material constraint. The planner anticipates shortages and withdraws infeasible units in its dry-run, so zero shortfall events does not imply that all demand was covered. Practice 1 and 2 still recorded 253 and 259 material-days with at least one uncovered firm-demand bucket across daily snapshots. A material can appear in several snapshots. Six run quantities needed trimming in Practice 1 and seven in Practice 2. See [raw benchmark results](benchmark.json).

## Parsing and guardrails

All 45 inbox messages across the three scenarios matched the expected event category or were correctly referred to review (one vague note and one quarantined instruction). Tests also check all labelled ECN substitutions and quantities, dated yield and hold details, and supplier windows where the sender supplied both bounds. A supplier message with no end date is handled as an open-ended estimate. A two-day repair notice in the practice scenarios does not disclose a third day of partial capacity loss. The dry-run reconciles currently observed capacity, and the forecast can still miss that future degradation.

The benchmark runs deterministic parsing. The OpenAI harness tests include a model response that invents a station, which was rejected, and a supported response that stayed pending until human confirmation. The live OpenAI smoke test returned one grounded suggestion and no executable output. This sample is too small to estimate a general hallucination rate. Uncertain text, implicit dates and unsupported model suggestions remain human review items.

## Speed and live run

| Test | Result |
| --- | --- |
| Local planner plus simulator preflight p95 | 34.91 ms in Practice 1, 27.38 ms in Practice 2, and 20.66 ms in the holdout |
| Full live holdout | 25 approved plans through the dashboard API, with PostgreSQL approval records |
| Time from approval to next published plan in the live holdout | 215.6 ms p95, measured by the HTTP client |
| Mid-day event to visible plan change | 410.9 ms across one Chromium run, within the 4-second target |
| Live holdout result | RM 4,838.80, 49 on time out of 54 orders, zero material shortfall events |

The live client includes polling time. Chromium also verified that a stale plan and a viewer’s approval were rejected, the write endpoint required CSRF, the mobile layout fit its viewport, and confirming a live model suggestion triggered another plan version. The complete live results are in [live-holdout.json](live-holdout.json) and [browser-qa.json](browser-qa.json).

![Holdout result in the live dashboard](screens/holdout-result.png)

## Concurrent reads and automatic mode

The Docker stack handled 132 authenticated polling requests from 11 concurrent readers during an automatic-mode replan. The request p95 was 92.9 ms, with a median payload of 218 bytes and zero request errors. The mid-day event cleared the queued approval, and the separately approved replacement executed at the simulated day boundary. This is a practice-load smoke test. See [load-qa.json](load-qa.json).

## Error analysis

Air freight accounted for RM 21,258 and RM 31,378 on the two practice runs. It bought faster coverage, but the same job’s penalty can motivate multiple component purchases. The next improvement would estimate the joint cost of making a whole job runnable before approving premium transport. Parts that arrive after the horizon and the forecast reserve also contribute to late orders or holding cost. The four dispatch policies are a bounded search. They can leave cheaper sequences unexplored when several orders compete for the same bottleneck.

## Final Regression and GPT-6 Luna Evaluation

**Evaluation date:** 10 December 2026

### Final AI model integration

The application was standardized to GPT-6 Luna (`gpt-6-luna`). An initial HTTP 400 error occurred because function calling with the model's default reasoning configuration was incompatible with the Chat Completions endpoint.

The issue was resolved by setting `reasoning_effort="none"` while retaining the existing function tools, structured JSON schema, validation, evidence checks and human approval mechanisms.

The deterministic machine breakdown parser was also corrected to avoid assuming zero capacity when the capacity fraction could not be reliably extracted. Unsupported expressions are now referred to AI assistance or human review.

### Live AI extraction evaluation

The following operational message was tested:

"Maintenance confirms that S5 will operate at seven-tenths of its normal capacity on working days three and four, returning to full capacity on working day five."

GPT-6 Luna correctly extracted:

- Event: breakdown.
- Station: S5.
- Capacity fraction: 0.7.
- Start day: 3.
- End day: 4.
- Evidence: quotation from the source message.

Two equivalent messages produced valid suggestions. Message M0010 was accepted by a human planner, while the duplicate suggestion M0009 was dismissed. Both decisions were successfully stored in PostgreSQL.

The application subsequently generated a new production plan, with the Plan changes view displaying the confirmed S5 capacity reduction as a change driver. The observed plan revision was Plan 14 to Plan 15.

### Live AI performance

Four completed AI requests consumed an average of 641.5 input tokens and 107.5 output tokens, with an average processing time of 3.425 seconds.

Two requests generated valid operational suggestions. Two requests returned no_fact and remained unresolved. No unsupported candidate was observed in these four completed requests.

This limited sample does not establish a general hallucination rate. The no_fact results may represent conservative uncertainty handling or missed extraction opportunities.

An earlier deterministic parsing error incorrectly interpreted a partial capacity reduction as a complete shutdown. The parser was corrected and the same natural-language test subsequently produced a valid AI suggestion.

### Final regression testing

All eight existing automated unit tests passed after the AI compatibility and deterministic parser modifications.

- Tests executed: 8.
- Tests passed: 8.
- Failures: 0.
- Errors: 0.
- Execution time: 0.086 seconds.

### Final operational benchmark

| Scenario | Baseline cost (RM) | Planner cost (RM) | Cost reduction |
|---|---:|---:|---:|
| Practice 1 | 60,669.20 | 50,681.77 | 16.46% |
| Practice 2 | 63,309.82 | 50,015.90 | 21.00% |
| Custom holdout | 7,137.12 | 4,838.80 | 32.20% |
| Combined | 131,116.14 | 105,536.47 | 19.51% |

The final regression evaluation reproduced the previous operational costs and KPIs across all three scenarios.

Combined operational savings were RM25,579.67. Completed orders increased from 137 to 170, on-time delivery increased from 57.8% to 75.6%, and executed material shortage events decreased from 29 to zero.

### Final measured offline planning latency

| Scenario | Planning P50 | Planning P95 | P95 including preflight |
|---|---:|---:|---:|
| Practice 1 | 41.73 ms | 51.31 ms | 55.18 ms |
| Practice 2 | 35.49 ms | 43.82 ms | 52.58 ms |
| Custom holdout | 26.30 ms | 38.30 ms | 41.48 ms |

The measurements exclude OpenAI network latency and browser communication.

Historical browser testing recorded an event-to-visible-replan latency of 410.9 ms. This historical evidence is retained separately from the final GPT-6 Luna integration test.

### Remaining limitations

The operational benchmarks use deterministic parsing rather than live AI calls. Some projected material gaps and unfinished orders remain. The planner uses a bounded heuristic rather than an exhaustive optimization search.

The corrected natural-language extraction was demonstrated successfully, but broader live AI accuracy and hallucination measurements would require a larger labelled test dataset.

The simulator represents a fictional factory and does not establish production performance in a real manufacturing environment.