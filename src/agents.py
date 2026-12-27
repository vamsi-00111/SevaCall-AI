import re
from datetime import datetime, timezone
from typing import Any, Optional

from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI
from psycopg2 import IntegrityError

from db.mongo import save_call_session
from db.postgres import get_cursor
from config import settings
from src.rag import answer_faq_question
from src.state import AgentState, CustomerReplyExtraction

PROMPT_MESSAGE = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."

URGENT_SAFETY_PATTERNS = [
    r"\bburning smell\b",
    r"\bburning\b",
    r"\bsmoke\b",
    r"\bspark(?:s|ing)?\b",
    r"\belectric(?:al)? shock\b",
    r"\bgas leak\b",
    r"\bshort circuit\b",
    r"\bfire\b",
    r"\bjalne\b",       # Hindi: burning
    r"\bdhua\b",        # Hindi: smoke
    r"\bchingari\b",    # Hindi: spark
    r"\bcurrent lag\b", # Hinglish: electric shock
]

DND_PATTERNS = [
    r"\bdo not call\b",
    r"\bdon'?t call\b",
    r"\bstop calling\b",
    r"\bremove my number\b",
    r"\bcall mat kar(?:o|na)\b", # Hindi/Hinglish: don't call
    r"\bfir call mat\b",
    r"\bmat call karo\b",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _matches_any(text: str, patterns: list[str]) -> bool:
    lowered = text.lower()
    return any(re.search(pattern, lowered) for pattern in patterns)


def _append_transcript(state: AgentState, speaker: str, text: str) -> list[dict[str, Any]]:
    transcript = list(state.get("transcript", []))
    transcript.append({"speaker": speaker, "text": text, "timestamp": _now_iso()})
    return transcript


def _append_decision(
    state: AgentState,
    agent: str,
    action: str,
    reason: str,
    metadata: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    logs = list(state.get("decision_logs", []))
    logs.append(
        {
            "agent": agent,
            "action": action,
            "reason": reason,
            "metadata": metadata or {},
            "timestamp": _now_iso(),
        }
    )
    return logs


def _log_call_response(
    visit_id: int,
    customer_id: int,
    dtmf_key: Optional[str],
    outcome: str,
    reply_message: str,
    raw_customer_msg: Optional[str],
    attempt_number: int = 1,
) -> None:
    """Persist every call attempt and DTMF response in PostgreSQL."""
    with get_cursor() as cur:
        cur.execute(
            """
            INSERT INTO call_responses (
                visit_id, customer_id, dtmf_key, outcome,
                reply_message, raw_customer_msg, attempt_number
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s);
            """,
            (visit_id, customer_id, dtmf_key, outcome, reply_message, raw_customer_msg, attempt_number),
        )


def _update_visit_status(visit_id: int, status: str, priority: Optional[str] = None) -> None:
    with get_cursor() as cur:
        if priority:
            cur.execute(
                """
                UPDATE visits
                SET status = %s, priority = %s, updated_at = NOW()
                WHERE visit_id = %s;
                """,
                (status, priority, visit_id),
            )
        else:
            cur.execute(
                """
                UPDATE visits
                SET status = %s, updated_at = NOW()
                WHERE visit_id = %s;
                """,
                (status, visit_id),
            )


def _mark_customer_dnd(customer_id: int) -> None:
    with get_cursor() as cur:
        cur.execute(
            "UPDATE customers SET do_not_call = TRUE WHERE customer_id = %s;",
            (customer_id,),
        )


# ------------------------------------------------------------------
# 1. Calling Agent
# ------------------------------------------------------------------
def calling_agent(state: AgentState) -> dict[str, Any]:
    """Handle initial IVR prompt and DTMF keypad routing (1, 2, 3, invalid, no answer)."""
    visit_id = state["visit_id"]
    customer_id = state["customer_id"]
    raw_key = state.get("dtmf_key")
    dtmf_key = str(raw_key).strip() if raw_key is not None and str(raw_key).strip() != "" else None
    attempt_number = state.get("attempt_number", 1)
    customer_reply = state.get("customer_reply")

    transcript = _append_transcript(state, "agent", PROMPT_MESSAGE)
    if dtmf_key is not None:
        transcript.append({"speaker": "customer", "text": f"[DTMF: {dtmf_key}]", "timestamp": _now_iso()})
    else:
        transcript.append({"speaker": "system", "text": "[No answer]", "timestamp": _now_iso()})

    if dtmf_key == "1":
        outcome = "confirmed"
        visit_status = "confirmed"
        reply = "Thank you for confirming tomorrow's visit. Please share the appliance problem, address landmark, and preferred time slot."
        next_step = "detail_agent"
        reason = "Customer pressed 1 to confirm tomorrow's visit."
    elif dtmf_key == "2":
        outcome = "cancelled"
        visit_status = "cancelled"
        reply = "Your visit for tomorrow has been cancelled. We will free up this slot."
        next_step = "decision_agent"
        reason = "Customer pressed 2 to cancel tomorrow's visit."
    elif dtmf_key == "3":
        outcome = "reschedule"
        visit_status = "reschedule_requested"
        reply = "Sure, we can reschedule. Please share the appliance problem, address landmark, and preferred time slot."
        next_step = "detail_agent"
        reason = "Customer pressed 3 to reschedule tomorrow's visit."
    elif dtmf_key is None:
        outcome = "no_answer"
        visit_status = "no_answer"
        reply = "No answer from customer. Logged for retry."
        next_step = "decision_agent"
        reason = "Customer did not answer the confirmation call."
    else:
        outcome = "invalid_key"
        visit_status = "needs_human"
        reply = f"Invalid key '{dtmf_key}' pressed. Please press 1 to confirm, 2 to cancel, or 3 to reschedule. Escalating for manual follow-up."
        next_step = "human_handoff"
        reason = f"Customer pressed invalid DTMF key '{dtmf_key}'."

    transcript.append({"speaker": "agent", "text": reply, "timestamp": _now_iso()})

    _log_call_response(
        visit_id=visit_id,
        customer_id=customer_id,
        dtmf_key=dtmf_key,
        outcome=outcome,
        reply_message=reply,
        raw_customer_msg=customer_reply,
        attempt_number=attempt_number,
    )
    _update_visit_status(visit_id, visit_status)

    logs = _append_decision(
        state,
        agent="calling_agent",
        action=outcome,
        reason=reason,
        metadata={"dtmf_key": dtmf_key, "attempt_number": attempt_number},
    )

    return {
        "call_outcome": outcome,
        "visit_status": visit_status,
        "calling_reply": reply,
        "handoff_to_human": next_step == "human_handoff",
        "handoff_reason": reason if next_step == "human_handoff" else None,
        "next_step": next_step,
        "transcript": transcript,
        "decision_logs": logs,
    }


# ------------------------------------------------------------------
# 2. Detail Agent (Guardrails + Hindi/English Extraction + RAG)
# ------------------------------------------------------------------
def _extract_reply_with_llm(customer_reply: str, prior_outcome: str) -> CustomerReplyExtraction:
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "You extract structured JSON from a home appliance repair customer's reply "
                "in English, Hindi, or Hinglish.\n"
                f"Prior DTMF outcome: {prior_outcome}.\n"
                "Rules:\n"
                "- Valid time slots are ONLY: '09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00'.\n"
                "- If the customer gives a vague time like 'after lunch, maybe' or 'dopahar ke baad shayad', "
                "leave preferred_time_slot=null, put their phrase in raw_time_preference, set is_ambiguous=true, "
                "and intent='unclear'.\n"
                "- If prior_outcome was 'confirmed' and the customer now says they won't be home or want to cancel, "
                "set intent='cancel_override'.\n"
                "- If the customer asks about price/cost/policy, copy the question into question_for_faq.\n"
                "- If they report burning smell, smoke, sparks, shock, or gas leak, set is_urgent=true and intent='urgent_safety'.\n"
                "- If they ask not to be called again, set intent='dnd_opt_out'.",
            ),
            ("human", "{customer_reply}"),
        ]
    )

    llm = ChatGoogleGenerativeAI(model=settings.LLM_MODEL, temperature=0)
    chain = prompt | llm.with_structured_output(CustomerReplyExtraction)
    return chain.invoke({"customer_reply": customer_reply})


def detail_agent(state: AgentState) -> dict[str, Any]:
    """Collect and structure details, enforce safety/DND guardrails, and query RAG for FAQs."""
    customer_reply = (state.get("customer_reply") or "").strip()
    visit_id = state["visit_id"]
    customer_id = state["customer_id"]
    prior_outcome = state.get("call_outcome", "confirmed")

    transcript = list(state.get("transcript", []))
    if customer_reply:
        transcript = _append_transcript(state, "customer", customer_reply)

    # Empty follow-up reply -> ask a human to follow up
    if not customer_reply:
        reason = "No follow-up details provided by customer."
        logs = _append_decision(state, "detail_agent", "missing_details", reason)
        return {
            "visit_status": "needs_human",
            "handoff_to_human": True,
            "handoff_reason": reason,
            "next_step": "human_handoff",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # Guardrail 1: Urgent safety hazard (Case 6) — immediate deterministic escalation
    if _matches_any(customer_reply, URGENT_SAFETY_PATTERNS):
        reason = "Safety hazard reported (burning smell/smoke/spark); escalated immediately."
        safety_msg = (
            "Please switch off the main power supply to the appliance immediately and do not use it. "
            "I am escalating your case to a human support specialist right away."
        )
        transcript.append({"speaker": "agent", "text": safety_msg, "timestamp": _now_iso()})
        _update_visit_status(visit_id, "urgent_handoff", priority="urgent")
        _log_call_response(visit_id, customer_id, state.get("dtmf_key"), "human_handoff", safety_msg, customer_reply)
        logs = _append_decision(state, "detail_agent", "urgent_safety_escalation", reason)
        return {
            "extracted_data": {
                "intent": "urgent_safety",
                "is_urgent": True,
                "appliance_problem": customer_reply,
                "one_line_summary": reason,
            },
            "priority": "urgent",
            "visit_status": "urgent_handoff",
            "handoff_to_human": True,
            "handoff_reason": reason,
            "calling_reply": safety_msg,
            "next_step": "human_handoff",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # Guardrail 2: Do-Not-Call / opt-out (Case 8) — immediate deterministic opt-out
    if _matches_any(customer_reply, DND_PATTERNS):
        reason = "Customer requested Do-Not-Call; number opted out."
        dnd_msg = "Understood. We have added your number to our Do-Not-Call list and will not contact you again."
        transcript.append({"speaker": "agent", "text": dnd_msg, "timestamp": _now_iso()})
        _mark_customer_dnd(customer_id)
        _update_visit_status(visit_id, "dnd")
        _log_call_response(visit_id, customer_id, state.get("dtmf_key"), "dnd", dnd_msg, customer_reply)
        logs = _append_decision(state, "detail_agent", "dnd_opt_out", reason)
        return {
            "extracted_data": {
                "intent": "dnd_opt_out",
                "one_line_summary": reason,
            },
            "dnd_flagged": True,
            "visit_status": "dnd",
            "handoff_to_human": False,
            "calling_reply": dnd_msg,
            "next_step": "decision_agent",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # LLM structured extraction for Hindi/English free text
    extracted = _extract_reply_with_llm(customer_reply, prior_outcome)
    extracted_dict = extracted.model_dump()

    # Check if LLM flagged safety or DND in a phrasing not caught by regex
    if extracted.is_urgent or extracted.intent == "urgent_safety":
        reason = f"Safety hazard detected: {extracted.one_line_summary}"
        _update_visit_status(visit_id, "urgent_handoff", priority="urgent")
        logs = _append_decision(state, "detail_agent", "urgent_safety_escalation", reason, extracted_dict)
        return {
            "extracted_data": extracted_dict,
            "priority": "urgent",
            "visit_status": "urgent_handoff",
            "handoff_to_human": True,
            "handoff_reason": reason,
            "next_step": "human_handoff",
            "transcript": transcript,
            "decision_logs": logs,
        }

    if extracted.intent == "dnd_opt_out":
        reason = "Customer requested Do-Not-Call; number opted out."
        _mark_customer_dnd(customer_id)
        _update_visit_status(visit_id, "dnd")
        logs = _append_decision(state, "detail_agent", "dnd_opt_out", reason, extracted_dict)
        return {
            "extracted_data": extracted_dict,
            "dnd_flagged": True,
            "visit_status": "dnd",
            "handoff_to_human": False,
            "next_step": "decision_agent",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # Save extracted issue & landmark to PostgreSQL if provided
    if extracted.appliance_problem or extracted.address_landmark:
        with get_cursor() as cur:
            if extracted.appliance_problem:
                cur.execute(
                    "UPDATE visits SET issue_summary = %s, updated_at = NOW() WHERE visit_id = %s;",
                    (extracted.appliance_problem, visit_id),
                )
            if extracted.address_landmark:
                cur.execute(
                    "UPDATE customers SET landmark = %s WHERE customer_id = %s;",
                    (extracted.address_landmark, customer_id),
                )

    # Case 3: Pressed 1 to confirm, then said "Actually, I will not be home"
    if extracted.intent == "cancel_override":
        reason = "Customer confirmed initially but then cancelled ('will not be home'); slot freed for backfill."
        _update_visit_status(visit_id, "cancelled")
        msg = "No problem—we have cancelled tomorrow's visit and freed up the slot."
        transcript.append({"speaker": "agent", "text": msg, "timestamp": _now_iso()})
        logs = _append_decision(state, "detail_agent", "cancel_override", reason, extracted_dict)
        return {
            "extracted_data": extracted_dict,
            "visit_status": "cancelled",
            "calling_reply": msg,
            "handoff_to_human": False,
            "next_step": "decision_agent",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # Case 7: FAQ / pricing question via RAG
    if extracted.question_for_faq or extracted.intent == "faq_question":
        faq_query = extracted.question_for_faq or customer_reply
        rag_result = answer_faq_question(faq_query)
        transcript.append({"speaker": "agent", "text": rag_result["answer"], "timestamp": _now_iso()})

        if not rag_result["found"]:
            reason = f"FAQ did not cover customer question ('{faq_query}'); escalated to human."
            _update_visit_status(visit_id, "needs_human")
            logs = _append_decision(state, "detail_agent", "rag_miss_handoff", reason, rag_result)
            return {
                "extracted_data": extracted_dict,
                "faq_answer": rag_result["answer"],
                "faq_found": False,
                "visit_status": "needs_human",
                "handoff_to_human": True,
                "handoff_reason": reason,
                "calling_reply": rag_result["answer"],
                "next_step": "human_handoff",
                "transcript": transcript,
                "decision_logs": logs,
            }

        logs = _append_decision(
            state,
            "detail_agent",
            "rag_answered",
            f"Answered FAQ question from {rag_result['sources']}.",
            rag_result,
        )
        return {
            "extracted_data": extracted_dict,
            "faq_answer": rag_result["answer"],
            "faq_found": True,
            "calling_reply": rag_result["answer"],
            "next_step": "decision_agent",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # Case 4: Vague/ambiguous reply ("Come sometime after lunch, maybe")
    if extracted.is_ambiguous or extracted.intent == "unclear":
        reason = (
            f"Ambiguous time preference ('{extracted.raw_time_preference or customer_reply}'); "
            "escalated to human for clarification."
        )
        _update_visit_status(visit_id, "needs_human")
        logs = _append_decision(state, "detail_agent", "ambiguous_handoff", reason, extracted_dict)
        return {
            "extracted_data": extracted_dict,
            "visit_status": "needs_human",
            "handoff_to_human": True,
            "handoff_reason": reason,
            "next_step": "human_handoff",
            "transcript": transcript,
            "decision_logs": logs,
        }

    # Normal confirmed or reschedule details extracted cleanly
    reason = f"Extracted structured details ({extracted.detected_language}): {extracted.one_line_summary}"
    logs = _append_decision(state, "detail_agent", "details_extracted", reason, extracted_dict)
    return {
        "extracted_data": extracted_dict,
        "handoff_to_human": False,
        "next_step": "decision_agent",
        "transcript": transcript,
        "decision_logs": logs,
    }


# ------------------------------------------------------------------
# 3. Decision Agent (Schedule + Backfill + Slot Conflict Check)
# ------------------------------------------------------------------
def _backfill_from_waitlist(scheduled_date: str, technician_id: Optional[int], freed_slot: str) -> Optional[str]:
    """Assign the best waiting-list customer to a freed slot if available."""
    if technician_id is None:
        return None

    with get_cursor() as cur:
        # Prefer a waiting customer requesting this exact slot
        cur.execute(
            """
            SELECT wl.waitlist_id, wl.customer_id, c.full_name, wl.preferred_slot
            FROM waiting_list wl
            JOIN customers c ON c.customer_id = wl.customer_id
            WHERE wl.preferred_date = %s AND wl.status = 'waiting'
            ORDER BY (wl.preferred_slot = %s) DESC, wl.created_at ASC
            LIMIT 1;
            """,
            (scheduled_date, freed_slot),
        )
        candidate = cur.fetchone()
        if not candidate:
            return None

        reason = f"Backfilled freed {freed_slot} slot from waiting list ({candidate['full_name']})."
        try:
            cur.execute(
                """
                INSERT INTO final_schedule (
                    technician_id, visit_id, waitlist_id, customer_id,
                    scheduled_date, time_slot, source, decision_reason
                )
                VALUES (%s, NULL, %s, %s, %s, %s, 'waitlist_backfill', %s);
                """,
                (
                    technician_id,
                    candidate["waitlist_id"],
                    candidate["customer_id"],
                    scheduled_date,
                    freed_slot,
                    reason,
                ),
            )
            cur.execute(
                "UPDATE waiting_list SET status = 'assigned' WHERE waitlist_id = %s;",
                (candidate["waitlist_id"],),
            )
            return candidate["full_name"]
        except IntegrityError:
            return None


def _try_book_slot(
    technician_id: int,
    visit_id: int,
    customer_id: int,
    scheduled_date: str,
    time_slot: str,
    reason: str,
) -> bool:
    """Attempt to insert a confirmed visit into final_schedule respecting the UNIQUE constraint."""
    try:
        with get_cursor() as cur:
            cur.execute(
                """
                INSERT INTO final_schedule (
                    technician_id, visit_id, waitlist_id, customer_id,
                    scheduled_date, time_slot, source, decision_reason
                )
                VALUES (%s, %s, NULL, %s, %s, %s, 'booked', %s);

                """,
                (technician_id, visit_id, customer_id, scheduled_date, time_slot, reason),
            )
        return True
    except IntegrityError:
        return False


def decision_agent(state: AgentState) -> dict[str, Any]:
    """Build tomorrow's schedule, backfill freed slots from waitlist, or escalate conflicts."""
    visit_id = state["visit_id"]
    customer_id = state["customer_id"]
    technician_id = state.get("technician_id")
    scheduled_date = state["scheduled_date"]
    original_slot = state["original_slot"]
    visit_status = state.get("visit_status", "pending")
    extracted = state.get("extracted_data") or {}
    requested_slot = extracted.get("preferred_time_slot") or original_slot

    # DND opt-out or cancellation -> free the slot and backfill from waitlist
    if visit_status in ("cancelled", "dnd"):
        backfilled = _backfill_from_waitlist(scheduled_date, technician_id, original_slot)
        if backfilled:
            reason = f"Slot {original_slot} freed ({visit_status}); backfilled with waitlist customer {backfilled}."
        else:
            reason = f"Slot {original_slot} freed ({visit_status}); no waiting-list customer available."

        logs = _append_decision(state, "decision_agent", "slot_released", reason, {"backfilled": backfilled})
        return {
            "backfilled_customer": backfilled,
            "decision_reason": reason,
            "next_step": "persist_session",
            "decision_logs": logs,
        }

    # No answer -> hold slot for retry without backfilling yet
    if visit_status == "no_answer":
        reason = f"No answer on attempt {state.get('attempt_number', 1)}; slot held for retry."
        logs = _append_decision(state, "decision_agent", "hold_for_retry", reason)
        return {
            "decision_reason": reason,
            "next_step": "persist_session",
            "decision_logs": logs,
        }

    # Confirmed or reschedule -> check technician availability in final_schedule
    if technician_id is None:
        reason = "No technician assigned to this visit; escalated to human."
        _update_visit_status(visit_id, "needs_human")
        logs = _append_decision(state, "decision_agent", "no_technician_handoff", reason)
        return {
            "handoff_to_human": True,
            "handoff_reason": reason,
            "decision_reason": reason,
            "next_step": "human_handoff",
            "decision_logs": logs,
        }

    with get_cursor() as cur:
        cur.execute(
            """
            SELECT schedule_id FROM final_schedule
            WHERE technician_id = %s AND scheduled_date = %s AND time_slot = %s;
            """,
            (technician_id, scheduled_date, requested_slot),
        )
        slot_taken = cur.fetchone() is not None

    # Case 5: Requested slot is already full
    if slot_taken:
        reason = f"Requested slot {requested_slot} is already full for technician {technician_id}; escalated to human."
        _update_visit_status(visit_id, "needs_human")
        logs = _append_decision(state, "decision_agent", "slot_full_handoff", reason, {"requested_slot": requested_slot})
        return {
            "visit_status": "needs_human",
            "handoff_to_human": True,
            "handoff_reason": reason,
            "decision_reason": reason,
            "next_step": "human_handoff",
            "decision_logs": logs,
        }

    # Book slot in final_schedule
    book_reason = f"Confirmed visit booked for {requested_slot} with technician {technician_id}."
    booked = _try_book_slot(technician_id, visit_id, customer_id, scheduled_date, requested_slot, book_reason)
    if not booked:
        reason = f"Race condition: slot {requested_slot} just filled; escalated to human."
        _update_visit_status(visit_id, "needs_human")
        logs = _append_decision(state, "decision_agent", "slot_conflict_handoff", reason)
        return {
            "visit_status": "needs_human",
            "handoff_to_human": True,
            "handoff_reason": reason,
            "decision_reason": reason,
            "next_step": "human_handoff",
            "decision_logs": logs,
        }

    # If rescheduled to a different slot, backfill the customer's original freed slot
    backfilled = None
    if requested_slot != original_slot:
        backfilled = _backfill_from_waitlist(scheduled_date, technician_id, original_slot)
        if backfilled:
            book_reason += f" Original {original_slot} slot backfilled with {backfilled}."

    _update_visit_status(visit_id, "confirmed")
    logs = _append_decision(state, "decision_agent", "scheduled", book_reason, {"slot": requested_slot})
    return {
        "visit_status": "confirmed",
        "assigned_slot": requested_slot,
        "assigned_technician_id": technician_id,
        "backfilled_customer": backfilled,
        "decision_reason": book_reason,
        "next_step": "persist_session",
        "decision_logs": logs,
    }


# ------------------------------------------------------------------
# 4. Human Handoff & Session Persistence Nodes
# ------------------------------------------------------------------
def human_handoff_node(state: AgentState) -> dict[str, Any]:
    """Escalate urgent, unclear, invalid-key, slot-full, or unanswered FAQ cases to a human."""
    reason = state.get("handoff_reason") or "Escalated to human support specialist."
    priority = state.get("priority", "normal")
    status = "urgent_handoff" if priority == "urgent" else "needs_human"

    _update_visit_status(state["visit_id"], status, priority=priority)
    logs = _append_decision(state, "human_handoff", "escalated", reason, {"priority": priority})

    save_call_session(
        session_id=state["session_id"],
        visit_id=state["visit_id"],
        customer_id=state["customer_id"],
        transcript=state.get("transcript", []),
        extracted_json=state.get("extracted_data"),
        decision_logs=logs,
        handoff_to_human=True,
        handoff_reason=reason,
        priority=priority,
        status=status,
    )

    return {
        "visit_status": status,
        "handoff_to_human": True,
        "handoff_reason": reason,
        "decision_reason": reason,
        "decision_logs": logs,
    }


def persist_session_node(state: AgentState) -> dict[str, Any]:
    """Save completed non-escalated call session to MongoDB."""
    save_call_session(
        session_id=state["session_id"],
        visit_id=state["visit_id"],
        customer_id=state["customer_id"],
        transcript=state.get("transcript", []),
        extracted_json=state.get("extracted_data"),
        decision_logs=state.get("decision_logs", []),
        handoff_to_human=False,
        handoff_reason=None,
        priority=state.get("priority", "normal"),
        status=state.get("visit_status", "completed"),
    )
    return {}