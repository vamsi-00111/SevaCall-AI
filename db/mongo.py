from datetime import datetime, timezone
from typing import Any, Optional

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.database import Database

from config import settings

_client: Optional[MongoClient] = None


def get_client() -> MongoClient:
    """Lazily create and return a reusable, pooled MongoClient."""
    global _client
    if _client is None:
        _client = MongoClient(
            settings.MONGO_URI,
            maxPoolSize=settings.MONGO_POOL_MAX,
            serverSelectionTimeoutMS=30000,
        )
    return _client


def get_db() -> Database:
    """Return the configured MongoDB database handle."""
    return get_client()[settings.MONGO_DB]


def get_call_sessions_collection() -> Collection:
    """Return the collection storing transcripts, extracted JSON, and decision logs."""
    return get_db()["call_sessions"]


def init_mongo() -> None:
    """Verify connectivity and create indexes idempotently."""
    client = get_client()
    client.admin.command("ping")

    sessions = get_call_sessions_collection()
    sessions.create_index([("session_id", ASCENDING)], unique=True)
    sessions.create_index([("visit_id", ASCENDING)])
    sessions.create_index([("handoff_to_human", ASCENDING), ("updated_at", DESCENDING)])
    print(f"MongoDB initialized (db={settings.MONGO_DB}, collection=call_sessions)")


def save_call_session(
    session_id: str,
    visit_id: int,
    customer_id: int,
    transcript: list[dict[str, Any]],
    extracted_json: Optional[dict[str, Any]] = None,
    decision_logs: Optional[list[dict[str, Any]]] = None,
    handoff_to_human: bool = False,
    handoff_reason: Optional[str] = None,
    priority: str = "normal",
    status: str = "completed",
) -> str:
    """Insert or update a full call session document."""
    now = datetime.now(timezone.utc)
    sessions = get_call_sessions_collection()

    doc = {
        "session_id": session_id,
        "visit_id": visit_id,
        "customer_id": customer_id,
        "transcript": transcript,
        "extracted_json": extracted_json or {},
        "decision_logs": decision_logs or [],
        "handoff_to_human": handoff_to_human,
        "handoff_reason": handoff_reason,
        "priority": priority,
        "status": status,
        "updated_at": now,
    }

    sessions.update_one(
        {"session_id": session_id},
        {"$set": doc, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )
    return session_id


def append_transcript_turn(
    session_id: str,
    speaker: str,
    text: str,
    channel: str = "text",
) -> None:
    """Append a single message turn to a call session's transcript."""
    now = datetime.now(timezone.utc)
    get_call_sessions_collection().update_one(
        {"session_id": session_id},
        {
            "$push": {
                "transcript": {
                    "speaker": speaker,
                    "text": text,
                    "channel": channel,
                    "timestamp": now,
                }
            },
            "$set": {"updated_at": now},
        },
        upsert=True,
    )


def log_agent_decision(
    session_id: str,
    agent_name: str,
    action: str,
    reason: str,
    handoff_to_human: bool = False,
    metadata: Optional[dict[str, Any]] = None,
) -> None:
    """Record a single agent routing/scheduling decision."""
    now = datetime.now(timezone.utc)
    update: dict[str, Any] = {
        "$push": {
            "decision_logs": {
                "agent": agent_name,
                "action": action,
                "reason": reason,
                "metadata": metadata or {},
                "timestamp": now,
            }
        },
        "$set": {"updated_at": now},
    }
    if handoff_to_human:
        update["$set"]["handoff_to_human"] = True
        update["$set"]["handoff_reason"] = reason

    get_call_sessions_collection().update_one(
        {"session_id": session_id},
        update,
        upsert=True,
    )


def get_human_handoff_cases(limit: int = 50) -> list[dict[str, Any]]:
    """Query all call sessions escalated to a human agent."""
    cursor = (
        get_call_sessions_collection()
        .find(
            {"handoff_to_human": True},
            {"_id": 0},
        )
        .sort("updated_at", DESCENDING)
        .limit(limit)
    )
    return list(cursor)


def close_client() -> None:
    """Cleanly close the MongoDB client pool on shutdown."""
    global _client
    if _client is not None:
        _client.close()
        _client = None


if __name__ == "__main__":
    try:
        init_mongo()
    finally:
        close_client()