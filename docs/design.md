# Design and operating model

## Users and decisions

A viewer can read the forecast and the factory state. A planner can approve a plan or confirm an AI inbox suggestion. The practice admin can reset the simulation and inject test events. The same-day plan includes a review list for overtime, air freight and uncertain inbox facts. A confirmed suggestion generates a new plan version. After a mid-day event, the planner reviews the version difference before submitting the replacement.

| View | Decision it supports |
| --- | --- |
| Overview | Check open and at-risk orders, material gaps, cost, and station capacity before opening a plan. |
| Production | Inspect due dates, priority, WIP by routed station, estimated completion and the cause of risk. Use the sequence and station filter for today or tomorrow. |
| Materials | Inspect firm demand by order and date, a separate historical forecast, stock, promised and adjusted receipts, coverage after proposed purchases, and purchase choices. |
| Machines | Check regular capacity, scheduled minutes, overtime, remaining capacity, recovery date and the next week’s outlook. |
| Inbox | Read the original notice, the extracted fact and uncertainty. Confirm or dismiss an optional model suggestion. |
| Plan changes | Compare the latest two same-day versions by station, job run, material purchase and order outlook. Review any quantity reductions made by the simulator dry-run. |

![Planning overview](screens/overview.png)

## Planning and replenishment

The web service runs one background coordinator. It reads the simulator master and current briefing and acquires 60 working days of order history, supplier reliability samples, and historical maintenance downtime at startup. A simulator run ID separates scenario sessions. A revision changes after a working day advances or a practice event is injected. Accepted inbox suggestions also increase the plan generation.

1. Rules identify sales messages, machine loss and recovery, ECNs, supplier delay windows, quality holds, and yield changes. Missing fields stay unresolved. Estimated, incomplete, or inferred details carry a review flag. Structured order and current machine status take precedence where available.
2. The planner estimates station-specific job demand backwards from good units due, accounting for existing WIP and yield. An unconstrained-material rollout turns the backlog into dated demand. The reserve uses average daily orders by product, dated BOMs and observed supplier lateness. Quality holds reduce stock, and announced windows shift eligible PO arrivals. Open-ended notices use the horizon end for existing eligible orders.
3. Purchasing compares projected firm gaps with regular lead times, the reserve, supplier MOQ, lot multiples and air-freight costs. The rules allow air freight when firm-order penalty exposure is large enough relative to the premium. The forecast never triggers air freight by itself.
4. The dispatcher compares four policies over five working days, including overtime variants. It scores projected overdue penalties, overtime and unfinished workload. Within a station it ranks jobs by due-date slack, penalty per remaining unit, rush status, downstream WIP and previous product. It charges setup, uses only routed stations, and models same-day station flow. The next-day view extends the selected schedule on the information currently available.
5. Code validates each candidate and dry-runs it against the simulator. It trims any unexpected run reduction, rechecks the adjusted quantities, and saves an executable plan only after the checks pass. An approver’s second check uses the same plan version. Explanations are assembled from the plan inputs, observed disruptions and modelled constraints.

The optimizer is a deterministic heuristic and can be benchmarked against identical scenarios. OpenAI handles ambiguous language as an optional inbox assistant. It has no way to place orders, change simulator state, or generate executable instructions.

## Security and AI harness

- The access-controlled API uses signed HTTP-only sessions and CSRF tokens on writes. Passwords are set outside the code, hashed in memory, and checked under a login throttle. The preview is owner-only. The internal simulator can require a separate token and has no published Docker port. PostgreSQL is also private by default. pgAdmin binds to loopback.
- Inbox text is passed as data and displayed with HTML escaping. A pattern filter quarantines obvious injection attempts, with no upstream model request for those messages. Other ambiguous messages enter a bounded asynchronous queue. Application credentials are used only in authorization headers or database connections.
- The versioned system prompt requires one evidence-backed candidate. A first model call may use only a read-only, message-scoped identifier lookup. The second call has a strict JSON schema and no tools. Code validates types, master identifiers, ranges and an exact source quote. Model output enters a separate human review queue. Suspicious or invalid output cannot modify a plan.
- A structured trace records model, prompt version, lookup calls, elapsed time, status and token counts. The model uses four-second per-request timeouts and one bounded retry on transient errors. The rules run immediately, even if OpenAI times out or returns invalid data. The pending suggestion never blocks a deterministic plan.
- Stored plan IDs and simulator revision checks reject stale approvals. An idempotency key allows a retry after a lost response within the same simulator run. PostgreSQL records approval intent before submission, then records acceptance or rejection. Simulator idempotency receipts are in memory, so restarting the simulator starts a fresh run and requires a new plan.

## Load and availability

The coordinator checks for a new simulator revision approximately once per second and wakes immediately after a dashboard command. The event-driven wake flag coalesces bursts. One worker performs optimization and mutations for the factory, and browser reads use its cached snapshot. Browsers poll at a 1.25-second interval. Unchanged snapshots return only a clock and status marker. The PostgreSQL pool is bounded at eight connections, and the model pool permits two active workers and four queued or active jobs combined. Slow or unavailable upstream services leave the last snapshot visible with a stale-state warning. Planner execution stays disabled while the state is unverified.

The target for an injected event is **under 4 seconds to an updated browser view** for a practice-sized factory. Model suggestions have a separate latency budget. The Docker deployment is single-instance by design because the supplied simulator is stateful. Reads and approvals are supported concurrently through the threaded HTTP service. Keep one coordinator per factory when expanding beyond the demo. The simulator, database, and model are independent dependencies. Hardware sizing and high availability need a separate deployment test.

## Operational limits

The historical reserve is a lightweight demand signal, not a calibrated service-level forecast. Parsed repair dates and supplier windows are estimates. The planner uses the open-order snapshot and time-phased BOMs, which means future surprises can invalidate the projection. The workbench models a single factory. It does not connect to real machines or issue real purchase orders.
