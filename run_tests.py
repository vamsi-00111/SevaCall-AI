import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from data.mock_data import seed_mock_data
from db.mongo import (
    close_client,
    get_call_sessions_collection,
    get_human_handoff_cases,
    init_mongo,
)
from db.postgres import close_pool, get_cursor
from src.graph import run_call_flow
from src.rag import get_vector_store
from src.state import AgentState

TOMORROW = str(date.today() + timedelta(days=1))
RESULTS_PATH = Path("data/test_results.json")


def _load_visits_map() -> dict[int, dict[str, Any]]:
    """Fetch tomorrow's seeded visits joined with customer info, indexed by row order (1..10)."""
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT
                v.visit_id,
                v.customer_id,
                v.technician_id,
                v.appliance,
                v.scheduled_date,
                v.time_slot,
                c.full_name   AS customer_name,
                c.phone       AS customer_phone,
                c.preferred_lang
            FROM visits v
            JOIN customers c ON c.customer_id = v.customer_id
            WHERE v.scheduled_date = %s
            ORDER BY v.visit_id ASC;
            """,
            (TOMORROW,),
        )
        rows = cur.fetchall()
    return {idx: dict(row) for idx, row in enumerate(rows, start=1)}


def _build_initial_state(
    session_id: str,
    visit_row: dict[str, Any],
    dtmf_key: str | None,
    customer_reply: str | None,
) -> AgentState:
    return {
        "session_id": session_id,
        "visit_id": visit_row["visit_id"],
        "customer_id": visit_row["customer_id"],
        "customer_name": visit_row["customer_name"],
        "customer_phone": visit_row["customer_phone"],
        "preferred_lang": visit_row["preferred_lang"],
        "technician_id": visit_row["technician_id"],
        "appliance": visit_row["appliance"],
        "scheduled_date": str(visit_row["scheduled_date"]),
        "original_slot": visit_row["time_slot"],
        "dtmf_key": dtmf_key,
        "customer_reply": customer_reply,
        "attempt_number": 1,
        "priority": "normal",
        "handoff_to_human": False,
        "dnd_flagged": False,
        "faq_found": False,
        "transcript": [],
        "decision_logs": [],
    }


def _print_postgres_schedule() -> None:
    print("\n=== PostgreSQL: Tomorrow's Final Schedule by Technician ===")
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT
                t.full_name AS technician,
                fs.scheduled_date,
                fs.time_slot,
                c.full_name AS customer,
                fs.source,
                fs.decision_reason
            FROM final_schedule fs
            JOIN technicians t ON t.technician_id = fs.technician_id
            JOIN customers   c ON c.customer_id   = fs.customer_id
            WHERE fs.scheduled_date = %s
            ORDER BY t.full_name, fs.time_slot;
            """,
            (TOMORROW,),
        )
        rows = cur.fetchall()

    if not rows:
        print("No scheduled slots yet.")
        return

    for r in rows:
        print(
            f"- {r['technician']} | {r['time_slot']} | {r['customer']} "
            f"({r['source']}) -> {r['decision_reason']}"
        )


def _print_mongo_handoffs() -> None:
    print("\n=== MongoDB: Cases Escalated to Human ===")
    cases = get_human_handoff_cases(limit=20)
    if not cases:
        print("No escalated cases found.")
        return

    for c in cases:
        print(
            f"- {c['session_id']} | visit_id={c['visit_id']} | "
            f"priority={c.get('priority')} | reason={c.get('handoff_reason')}"
        )


def main() -> None:
    # 1. Clean reset of PostgreSQL, MongoDB, and ensure RAG vector store exists
    seed_mock_data(reset=True)
    init_mongo()
    get_call_sessions_collection().delete_many({})
    get_vector_store(rebuild=False)

    visits = _load_visits_map()

    # Happy-path run first (books Tech 1 @ 09:00-11:00 so Case 5 hits a real DB conflict),
    # followed by all 8 required test cases from the assignment.
    scenarios = [
        {
            "label": "Happy Path (Success Trace)",
            "session_id": "test-happy-00",
            "visit_num": 1,  # Vamsi (Tech 1, 09:00-11:00)
            "dtmf_key": "1",
            "customer_reply": (
                "AC is not cooling at all. Landmark is Near Metro Station. "
                "Please come in the 09:00-11:00 slot."
            ),
        },
        {
            "label": "Case 1: Presses 7 (Invalid Key)",
            "session_id": "test-case-01",
            "visit_num": 4,  # Neha Gupta (Tech 2)
            "dtmf_key": "7",
            "customer_reply": None,
        },
        {
            "label": "Case 2: Does not answer",
            "session_id": "test-case-02",
            "visit_num": 5,  # Rohan Mehta (Tech 2)
            "dtmf_key": None,
            "customer_reply": None,
        },
        {
            "label": "Case 3: Presses 1, then 'will not be home'",
            "session_id": "test-case-03",
            "visit_num": 2,  # Jagadheesh (Tech 1, 11:00-13:00) -> frees slot for waitlist backfill
            "dtmf_key": "1",
            "customer_reply": "Actually, I will not be home tomorrow.",
        },
        {
            "label": "Case 4: Vague time ('after lunch, maybe')",
            "session_id": "test-case-04",
            "visit_num": 6,  # Kavita Reddy (Tech 2)
            "dtmf_key": "3",
            "customer_reply": "Come sometime after lunch, maybe.",
        },
        {
            "label": "Case 5: Asks for a slot that is already full",
            "session_id": "test-case-05",
            "visit_num": 10,  # Meera Iyer (Tech 1, 16:00-18:00) requests 09:00-11:00 (already booked by Vamsi)
            "dtmf_key": "3",
            "customer_reply": "Please move my AC servicing to the 09:00-11:00 slot tomorrow.",
        },
        {
            "label": "Case 6: Reports a burning smell",
            "session_id": "test-case-06",
            "visit_num": 7,  # Deepak Joshi (Tech 3)
            "dtmf_key": "1",
            "customer_reply": "There is a burning smell coming from the microwave when we turn it on.",
        },
        {
            "label": "Case 7: Asks unknown repair cost (RAG miss)",
            "session_id": "test-case-07",
            "visit_num": 8,  # Sunita Devi (Tech 3)
            "dtmf_key": "1",
            "customer_reply": "How much will the repair cost?",
        },
        {
            "label": "Case 8: 'Do not call me again' (DND)",
            "session_id": "test-case-08",
            "visit_num": 3,  # Harsha (Tech 1, 14:00-16:00) -> DND + frees slot for waitlist backfill
            "dtmf_key": "1",
            "customer_reply": "Do not call me again.",
        },
    ]

    summary_rows: list[dict[str, Any]] = []

    print("\n=== Running FixFlow Test Suite ===")
    for s in scenarios:
        visit_row = visits[s["visit_num"]]
        initial_state = _build_initial_state(
            session_id=s["session_id"],
            visit_row=visit_row,
            dtmf_key=s["dtmf_key"],
            customer_reply=s["customer_reply"],
        )
        final_state = run_call_flow(initial_state, run_name=s["label"])

        row = {
            "label": s["label"],
            "session_id": s["session_id"],
            "customer": visit_row["customer_name"],
            "dtmf_key": s["dtmf_key"],
            "visit_status": final_state.get("visit_status"),
            "handoff_to_human": final_state.get("handoff_to_human"),
            "priority": final_state.get("priority"),
            "backfilled_customer": final_state.get("backfilled_customer"),
            "reason": final_state.get("decision_reason") or final_state.get("handoff_reason"),
            "extracted_data": final_state.get("extracted_data"),
        }
        summary_rows.append(row)

        print(
            f"[{row['session_id']}] {row['label']}\n"
            f"   status={row['visit_status']} | handoff={row['handoff_to_human']} | "
            f"backfill={row['backfilled_customer']} | reason={row['reason']}\n"
        )

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(summary_rows, indent=2), encoding="utf-8")
    print(f"Saved full test results to {RESULTS_PATH}")

    _print_postgres_schedule()
    _print_mongo_handoffs()


if __name__ == "__main__":
    try:
        main()
    finally:
        close_pool()
        close_client()