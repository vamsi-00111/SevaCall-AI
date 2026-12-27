# SevaCall-AI (FixFlow) — Integration Design

## 1. Architecture Overview

SevaCall-AI orchestrates outbound appliance-repair confirmation calls using a **LangGraph multi-agent workflow** backed by a dual-database design (PostgreSQL on Neon for transactional scheduling, MongoDB Atlas for unstructured call logs) and a local **ChromaDB RAG** store for FAQ grounding.
```mermaid
flowchart TD
    A([START]) --> B[calling_agent]
    B -->|"1: Confirm / 3: Reschedule"| C[detail_agent]
    B -->|"2: Cancel / No Answer"| D[decision_agent]
    B -->|"Invalid Key"| E[human_handoff]
    C -->|"Extracted / Cancel Override / DND / FAQ Hit"| D
    C -->|"Urgent Safety / Ambiguous / FAQ Miss"| E
    D -->|"Booked / Backfilled / Held"| F[persist_session]
    D -->|"Slot Full / No Technician"| E
    E --> G([END])
    F --> G
```
