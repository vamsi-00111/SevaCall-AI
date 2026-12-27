from typing import Any, Literal, Optional
from typing_extensions import TypedDict

from pydantic import BaseModel, Field

TimeSlot = Literal["09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"]
CallOutcome = Literal[
    "confirmed",
    "cancelled",
    "reschedule",
    "invalid_key",
    "no_answer",
    "dnd",
    "human_handoff",
]
Priority = Literal["normal", "high", "urgent"]
Intent = Literal[
    "confirm_details",
    "cancel_override",   # e.g., Case 3: pressed 1, then "Actually, I will not be home"
    "reschedule",
    "faq_question",      # e.g., Case 7: "How much will the repair cost?"
    "urgent_safety",     # e.g., Case 6: burning smell / smoke / sparks
    "dnd_opt_out",       # e.g., Case 8: "Do not call me again"
    "unclear",           # e.g., Case 4: "after lunch, maybe"
]


class CustomerReplyExtraction(BaseModel):
    """Structured JSON extracted from a customer's Hindi or English reply."""

    detected_language: Literal["en", "hi", "hinglish"] = Field(
        default="en",
        description="Language used by the customer.",
    )
    intent: Intent = Field(
        description=(
            "Primary intent of the message. Use 'cancel_override' if the customer "
            "previously confirmed but now says they won't be home or want to cancel. "
            "Use 'urgent_safety' for burning smells, smoke, sparks, or electrical shock. "
            "Use 'dnd_opt_out' if they ask not to be called again. "
            "Use 'unclear' if the time or details are vague/ambiguous."
        )
    )
    appliance_problem: Optional[str] = Field(
        default=None,
        description="Specific issue reported with the appliance, translated to concise English.",
    )
    address_landmark: Optional[str] = Field(
        default=None,
        description="Nearby landmark provided by the customer for the technician.",
    )
    preferred_time_slot: Optional[TimeSlot] = Field(
        default=None,
        description=(
            "Exact slot only if clearly stated: '09:00-11:00', '11:00-13:00', "
            "'14:00-16:00', or '16:00-18:00'. Leave null for vague phrases like 'after lunch, maybe'."
        ),
    )
    raw_time_preference: Optional[str] = Field(
        default=None,
        description="Customer's exact wording for time preference if vague or unavailable.",
    )
    is_ambiguous: bool = Field(
        default=False,
        description="True if critical info (like time slot) is vague or needs human clarification.",
    )
    is_urgent: bool = Field(
        default=False,
        description="True for safety hazards such as burning smell, smoke, sparks, or gas leak.",
    )
    question_for_faq: Optional[str] = Field(
        default=None,
        description="Any FAQ or pricing question the customer asked, if present.",
    )
    one_line_summary: str = Field(
        description="Short one-line English summary of the customer's reply."
    )


class DecisionRecord(BaseModel):
    """Single auditable decision log entry produced by an agent."""

    agent: str
    action: str
    reason: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentState(TypedDict, total=False):
    """Shared LangGraph state passed between Calling, Detail, RAG, and Decision nodes."""

    # Session & DB identifiers
    session_id: str
    visit_id: int
    customer_id: int
    customer_name: str
    customer_phone: str
    preferred_lang: str
    technician_id: Optional[int]
    appliance: str
    scheduled_date: str
    original_slot: str

    # Calling Agent inputs & outputs
    dtmf_key: Optional[str]           # "1", "2", "3", "7", or None (no answer)
    customer_reply: Optional[str]     # Free text or STT transcript (Hindi/English)
    attempt_number: int
    call_outcome: CallOutcome
    calling_reply: str

    # Detail Agent & RAG outputs
    extracted_data: Optional[dict[str, Any]]  # Dumped CustomerReplyExtraction JSON
    faq_answer: Optional[str]
    faq_found: bool

    # Routing & Handoff flags
    priority: Priority
    visit_status: str                 # Matches `visits.status` CHECK constraint in schema.sql
    handoff_to_human: bool
    handoff_reason: Optional[str]
    dnd_flagged: bool
    next_step: str                    # Conditional edge target

    # Decision Agent scheduling result
    assigned_slot: Optional[str]
    assigned_technician_id: Optional[int]
    backfilled_customer: Optional[str]
    decision_reason: Optional[str]

    # Audit trail persisted to MongoDB
    transcript: list[dict[str, Any]]
    decision_logs: list[dict[str, Any]]