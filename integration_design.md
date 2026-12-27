
# SevaCall-AI — Booking Platform Integration Design

## 1. Overview

SevaCall-AI integrates with an existing home appliance repair booking platform to automate appointment confirmations, collect customer details, manage rescheduling, and optimize technician schedules.

The existing booking platform remains the primary source of truth for customers and bookings. SevaCall-AI acts as an intelligent automation layer that communicates with the platform through REST APIs and webhooks.

## 2. Integration Architecture

```mermaid
flowchart TD
    BP["Existing Booking Platform<br/>Customers · Bookings · Technicians"]
    API["REST API Integration"]
    WH["Webhook Receiver"]
    Q["Event Queue / Job Scheduler"]
    LG["SevaCall-AI<br/>LangGraph Orchestration"]

    CA["Calling Agent"]
    DA["Detail Agent"]
    DEC["Decision Agent"]
    HR["Human Review / Escalation"]

    PG[("PostgreSQL<br/>Bookings · Responses · Schedules")]
    MG[("MongoDB<br/>Transcripts · Extracted JSON · Decision Logs")]
    RAG[("RAG Knowledge Base<br/>FAQ · Price List")]

    BP -->|"Fetch booking/customer data"| API
    BP -->|"booking.created / cancelled / rescheduled"| WH
    API --> Q
    WH --> Q
    Q --> LG

    LG --> CA
    CA --> DA
    DA -->|"FAQ lookup"| RAG
    DA --> DEC
    DA -->|"Unclear / urgent case"| HR
    DEC -->|"Scheduling conflict or exception"| HR

    CA --> PG
    DA --> PG
    DA --> MG
    DEC --> PG
    HR --> PG
    LG --> MG

    PG -->|"Persisted status and schedule updates"| API
    API -->|"PATCH booking / POST reschedule"| BP
```

## 3. API Integration

SevaCall-AI communicates with the existing booking platform using authenticated REST APIs.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/bookings?date={date}` | Retrieve upcoming appointments |
| GET | `/api/customers/{id}` | Retrieve customer information |
| PATCH | `/api/bookings/{id}` | Update confirmation or cancellation status |
| POST | `/api/reschedules` | Submit a rescheduling request |
| POST | `/api/escalations` | Create a human-support case |

All API requests use authentication, request validation, timeouts, and appropriate error handling. These endpoints represent the proposed integration contract and should be mapped to the actual booking platform's API.

## 4. Webhook Integration

The booking platform sends event notifications to SevaCall-AI whenever important booking events occur.

| Webhook Event | SevaCall-AI Action |
|---|---|
| `booking.created` | Add appointment to the confirmation queue |
| `booking.cancelled` | Release technician slot and update schedule |
| `booking.rescheduled` | Refresh appointment details |
| `call.completed` | Process and persist call outcome |

Webhook event IDs are stored to ensure idempotent processing and prevent duplicate operations. Webhook signatures are verified before processing.

## 5. Database Design

| Database | Tables / Collections | Responsibility |
|---|---|---|
| PostgreSQL | `customers`, `bookings`, `technicians` | Structured booking information |
| PostgreSQL | `call_responses`, `technician_schedule` | Call outcomes and final schedules |
| PostgreSQL | `human_escalations` | Structured escalation records |
| MongoDB | `call_transcripts` | Complete customer conversations |
| MongoDB | `extracted_details` | Structured JSON extracted from conversations |
| MongoDB | `agent_decision_logs` | Agent decisions, explanations and execution logs |

PostgreSQL enforces a unique constraint on `(technician_id, scheduled_date, time_slot)` to prevent double booking.

The existing booking platform remains authoritative for booking records. SevaCall-AI stores the data required for its workflow and synchronizes approved updates through the platform API.

## 6. Failure Handling and Reliability

| Failure Scenario | Handling Strategy |
|---|---|
| Booking API unavailable | Retry with exponential backoff; alert an operator after the retry limit |
| Customer does not answer | Record the no-answer outcome and schedule a retry |
| Duplicate webhook delivery | Check event ID and process only once |
| LLM extraction failure | Retry within limits, then escalate for human review |
| Database unavailable | Retain pending operations in a durable queue and retry |
| Technician slot unavailable | Reject conflicting assignment and find another slot or escalate |
| Urgent appliance issue | Immediately create a high-priority human escalation |
| Webhook delivery failure | Retry delivery and periodically reconcile booking status |

Additional safeguards:

- Use idempotency keys for booking updates and rescheduling requests.
- Maintain execution logs for auditing and debugging.
- Use authenticated APIs, signed webhooks and secure communication.
- Confirm a booking only after the schedule update is successfully persisted and accepted by the booking platform.
- Route unresolved failures and safety-critical cases to human operators.

## 7. End-to-End Workflow

1. The booking platform sends appointment information through a webhook or REST API.
2. SevaCall-AI retrieves customer and booking details and places the appointment in its processing queue.
3. The Calling Agent contacts the customer and records their response, including no-answer and invalid input.
4. The Detail Agent collects the appliance problem, address landmark and preferred time slot. It uses the FAQ/price-list RAG knowledge base for supported questions.
5. The Decision Agent confirms, reschedules, releases or backfills appointments while checking technician availability.
6. PostgreSQL stores structured booking and scheduling data; MongoDB stores transcripts, extracted details and agent decision logs.
7. SevaCall-AI synchronizes approved status and schedule changes with the existing platform through its API.
8. Urgent, unclear or failed operations are routed to human support.

**Design Principle:** SevaCall-AI automates customer communication and scheduling decisions while preserving the existing booking platform as the primary system of record. Human intervention is maintained for safety-critical and uncertain situations.
