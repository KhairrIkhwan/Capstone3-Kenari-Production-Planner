# Kenari Production Planner

## Project Overview

An AI-assisted material supply and production planning system developed for Kenari Electronics Sdn Bhd under Capstone Project 3.

The application generates production schedules, forecasts material requirements, recommends replenishment purchases, monitors machine capacity and automatically revises production plans when operational changes occur.

The system combines deterministic planning algorithms with GPT-6 Luna for natural-language understanding of eligible unresolved operational messages. Production plans and AI review decisions are recorded in PostgreSQL.

## Main Features

- Material demand forecasting and replenishment planning.
- Production scheduling based on product routing and station capacity.
- Machine breakdown and recovery forecasting.
- Rush order and supplier delay handling.
- Automatic daily and mid-day replanning.
- Before-and-after production plan comparisons.
- GPT-6 Luna operational message extraction.
- Human confirmation of AI-generated suggestions.
- Human approval before production plan execution.
- Role-based access control.
- Prompt injection protection and structured AI output validation.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, Flask, Gunicorn |
| Frontend | HTML, CSS, JavaScript |
| Database | PostgreSQL |
| AI model | GPT-6 Luna (gpt-6-luna) |
| AI integration | OpenAI Chat Completions API |
| Deployment | Docker Compose |
| Automated testing | Python unittest |
| Planning engine | Deterministic rolling-horizon optimization heuristic |

## 1. Prerequisites

- Docker Desktop with Docker Compose.
- Windows Command Prompt (CMD), or an equivalent terminal.
- An OpenAI API key for live AI suggestions.

The deterministic planning system can operate without an OpenAI API key.

A separate PostgreSQL installation and pgAdmin are not required because PostgreSQL runs inside Docker.

## 2. Environment Configuration

Open CMD in the project root directory.

For a new installation, create the environment configuration:

```cmd
copy .env.example .env
```

Do not overwrite an existing working `.env` file.

Configure the required settings inside `.env`.

```env
OPENAI_MODEL=gpt-6-luna
OPENAI_API_KEY=your_api_key_here
PLANNER_PORT=3003
ALLOW_PRACTICE=1
COOKIE_SECURE=0
```

Generate independent secure values for POSTGRES_PASSWORD, SESSION_SECRET, SIM_TOKEN and ADMIN_PASSWORD.

Optional PLANNER_PASSWORD and VIEWER_PASSWORD values enable additional user accounts.

The available browser usernames are:

| Username | Role |
|---|---|
| admin | Administration and practice controls |
| planner | Planning and approval |
| viewer | Read-only monitoring |

Keep the actual `.env` file private. Do not commit API keys, passwords or session secrets to source control.

## 3. Start the Application

Ensure Docker Desktop is running.

From the project root directory, execute:

```cmd
docker compose up -d --build
```

Verify the services:

```cmd
docker compose ps
```

Open the planning dashboard:

http://localhost:3003

If PLANNER_PORT is configured differently, use the corresponding port.

Sign in using the admin username and ADMIN_PASSWORD configured in `.env`.

## 4. Application Views

| View | Purpose |
|---|---|
| Overview | Monitor orders, delivery risks, material gaps and operational costs. |
| Production | Inspect production queues, station routing, planned quantities and delivery forecasts. |
| Materials | Monitor stock, purchase orders, adjusted arrival dates and replenishment recommendations. |
| Machines | Monitor current station status, capacity and future recovery forecasts. |
| Inbox | Review operational messages, extracted facts and AI suggestions. |
| Plan changes | Compare plan versions and understand changes to production and purchasing decisions. |
| Practice controls | Inject events, switch practice scenarios and configure the simulation clock. |

## 5. Demonstration Workflow

1. Sign in as admin.
2. Open Practice controls.
3. Select a practice scenario.
4. Inspect the production, material and machine views.
5. Inject a machine breakdown, rush order or supplier delay.
6. Open Plan changes to observe the revised production plan.
7. Send a natural-language operational message.
8. Review and confirm any valid AI-generated suggestion.
9. Review and approve the production plan.
10. Verify that the simulation advances to the next working day.

Example AI-assisted operational message:

> Maintenance confirms that S5 will operate at seven-tenths of its normal capacity on working days three and four, returning to full capacity on working day five.

The AI assistant extracts an operational fact and presents it for human confirmation before it is accepted into the planning process.

## 6. Simulation Modes

### Manual Mode

Approving a production plan executes the plan and advances the simulation to the next working day.

### Automatic Mode

Approval queues the plan for execution at the simulated day boundary.

New operational events can invalidate the queued plan. A planner must review and approve the replacement plan before the clock advances.

Practice controls must be disabled for the assessment test environment when required by the supplied simulator configuration.

## 7. Automated Unit Tests

Run the following commands from the project root directory while the Docker services are running:

```cmd
docker compose cp tests planner:/srv/tests
docker compose cp evaluate.py planner:/srv/evaluate.py
docker compose cp baseline_client.py planner:/srv/baseline_client.py
docker compose exec -w /srv planner python -m unittest discover -s tests -v
```

Final verified result:

```text
Ran 8 tests in 0.086s

OK
```

The tests cover message parsing, prompt injection protection, invalid AI responses, human review, production routing, plan validation and revision invalidation.

Files copied into the running container are temporary and may need to be copied again after the container is recreated.

## 8. Benchmark Evaluation

After preparing the evaluation files using the previous commands, execute:

```cmd
docker compose exec -w /srv planner python evaluate.py scenarios/practice1.json scenarios/practice2.json scenarios/holdout.json
```

The evaluation uses isolated simulator instances and compares the deterministic planner against the conventional baseline.

To save the benchmark results:

```cmd
docker compose exec -T -w /srv planner python evaluate.py scenarios/practice1.json scenarios/practice2.json scenarios/holdout.json > docs\benchmark.json
```

### Final Benchmark Results

| Scenario | Baseline Cost | Planner Cost | Reduction |
|---|---:|---:|---:|
| Practice 1 | RM60,669.20 | RM50,681.77 | 16.46% |
| Practice 2 | RM63,309.82 | RM50,015.90 | 21.00% |
| Custom holdout | RM7,137.12 | RM4,838.80 | 32.20% |
| Total | RM131,116.14 | RM105,536.47 | 19.51% |

Combined simulated operational savings: RM25,579.67.

The planner reduced recorded execution-related material shortage events from 29 to zero and increased the combined on-time delivery rate from 57.8% to 75.6%.

These benchmarks use deterministic parsing and do not include live OpenAI inference latency.

## 9. AI Harness

The application uses GPT-6 Luna for eligible unresolved messages.

The AI workflow includes:

1. Deterministic parsing and prompt injection screening.
2. Read-only identifier lookup using function calling.
3. Structured JSON extraction.
4. Identifier, range and evidence validation.
5. Human confirmation or dismissal.
6. Automatic plan revision following an accepted fact.
7. PostgreSQL recording of AI processing traces and decisions.

The model uses reasoning_effort="none" for compatibility with function calling through the Chat Completions API.

The AI model cannot directly execute production plans or purchase materials.

## 10. Security and Load Management

The application implements role-based access, signed sessions, CSRF protection, login throttling, private database networking, prompt injection filtering and production plan validation.

Load management includes cached planning snapshots, bounded database connections, bounded AI worker queues, request timeouts, retries and deterministic fallback.

The recorded practice-load test handled 132 authenticated requests from 11 concurrent readers without request errors.

For shared deployments, configure authenticated HTTPS ingress, secure cookies and restricted practice controls.

## 11. System Limitations

The system uses a deterministic heuristic rather than exhaustive optimization. Future production conditions may differ from the current forecast.

Some natural-language messages may require human clarification. AI-generated facts must be validated and confirmed before use.

The live AI test sample is limited and does not establish a general hallucination rate.

The simulator represents a fictional factory and is not connected to real manufacturing equipment or purchasing systems.

## 12. Stop and Restart

To stop the Docker services:

```cmd
docker compose stop
```

To start the existing services again:

```cmd
docker compose start
```

Avoid deleting Docker volumes unless intentionally removing stored PostgreSQL data.

The simulator maintains its current factory state in memory. Restarting the simulator process may start a new simulation, while PostgreSQL retains stored plan and review records.

## 13. Documentation

- [System design and security](docs/design.md)
- [Evaluation and limitations](docs/evaluation.md)
- [AI cost estimation](docs/cost.md)
- [Benchmark results](docs/benchmark.json)
- [Browser test evidence](docs/browser-qa.json)
- [Load management evidence](docs/load-qa.json)
- [Live holdout evaluation](docs/live-holdout.json)
- [Original Capstone briefing](docs/capstone-brief.md)

Application screenshots are available in docs/screens/.