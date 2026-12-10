# OpenAI Cost Estimate

## 1. Selected AI model

The Kenari Electronics production planner uses GPT-6 Luna (`gpt-6-luna`) through the OpenAI Chat Completions API.

The AI assistant is used only for eligible unresolved operational messages. Routine material forecasting, production optimization, replenishment, validation and scheduling are performed using deterministic algorithms without consuming AI tokens.

The model operates with `reasoning_effort="none"` to support function calling through the Chat Completions endpoint.

## 2. Measured AI token consumption

Four completed two-stage AI requests were measured in the running application.

| Message | Input tokens | Output tokens | Total tokens | Latency | Status |
|---|---:|---:|---:|---:|---|
| M0006 | 651 | 112 | 763 | 3.073 s | no_fact |
| M0008 | 633 | 107 | 740 | 3.739 s | no_fact |
| M0009 | 641 | 101 | 742 | 3.496 s | needs_review |
| M0010 | 641 | 110 | 751 | 3.392 s | needs_review |
| Average | 641.5 | 107.5 | 749 | 3.425 s | — |

Each completed request performed one read-only function tool call followed by structured JSON processing.

The earlier HTTP 400 request, M0007, is excluded from average successful-request consumption because no token usage was recorded.

## 3. API pricing

The published standard GPT-6 Luna API rates used for this estimate are:

- Input: USD $0.10 per million tokens.
- Output: USD $0.50 per million tokens.

Source: https://developers.openai.com/api/docs/pricing

Pricing reference date: 10 December 2026.

Cost per message = (641.5 × 0.10 + 107.5 × 0.50) / 1,000,000.

Estimated cost per AI-assisted message: USD $0.0001179.

## 4. Estimated operational cost

The normal workload assumes three AI-assisted messages per working day. A production month assumes 22 working days.

| Workload | Messages | Input tokens | Output tokens | Total tokens | Estimated USD |
|---|---:|---:|---:|---:|---:|
| Single message | 1 | 641.5 | 107.5 | 749 | $0.000118 |
| Working day | 3 | 1,924.5 | 322.5 | 2,247 | $0.000354 |
| 25-day scenario | 75 | 48,112.5 | 8,062.5 | 56,175 | $0.008843 |
| Production month | 66 | 42,339 | 7,095 | 49,434 | $0.007781 |
| High-usage month | 220 | 141,130 | 23,650 | 164,780 | $0.025938 |

The high-usage workload assumes ten AI-assisted messages per working day.

Fractional token estimates represent averages rather than individual API token counts.

## 5. Cost management

The application controls AI expenditure through:

- Deterministic parsing before AI processing.
- Bounded asynchronous AI workers.
- Limited completion tokens.
- Request timeouts.
- Bounded retry attempts.
- Prompt injection filtering before model requests.
- Human confirmation of AI-generated operational facts.
- PostgreSQL recording of actual token consumption.

## 6. Assumptions and limitations

These estimates are based on four completed AI requests and should not be interpreted as guaranteed production costs. Actual usage depends on message complexity, message frequency, retries and applicable API pricing.

Organization-provided API credits may offset the payable amount. The estimate uses published standard inference prices before credits and does not assume caching discounts.

Infrastructure, storage, electricity, network charges and simulator operational costs are excluded.