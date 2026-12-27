from pathlib import Path
from typing import Any, Optional

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from pydantic import BaseModel, Field

from config import settings

FAQ_PATH = Path("data/faq_price_list.md")
COLLECTION_NAME = "fixflow_faq"

# Chroma returns L2 distance by default (lower = closer match).
# Tune this if needed after running your first test queries.
MAX_DISTANCE_THRESHOLD = 1.15

_vector_store: Optional[Chroma] = None


class RagAnswer(BaseModel):
    """Structured RAG response enforcing grounded answers or human handoff."""

    found: bool = Field(
        description=(
            "True ONLY if the provided FAQ context directly answers the user's exact question. "
            "False if the exact price, cost, or policy is missing or says it requires a technician/human."
        )
    )
    answer: str = Field(
        description=(
            "Concise, helpful answer strictly based on the FAQ context. "
            "If found is False, politely say the exact information is not available and "
            "you are passing the request to a human specialist."
        )
    )


def load_faq_documents(faq_path: Path = FAQ_PATH) -> list[Document]:
    """Split the markdown FAQ by '##' sections into clean, retrievable chunks."""
    raw_text = faq_path.read_text(encoding="utf-8").strip()
    sections = [s.strip() for s in raw_text.split("\n## ") if s.strip()]

    docs: list[Document] = []
    for idx, section in enumerate(sections):
        cleaned = section.removeprefix("## ").strip()
        lines = cleaned.splitlines()
        title = lines[0].strip() if lines else f"Section {idx + 1}"
        body = "\n".join(lines[1:]).strip()
        content = f"{title}\n{body}" if body else title

        docs.append(
            Document(
                page_content=content,
                metadata={"source": str(faq_path), "section": title},
            )
        )
    return docs


def _get_embeddings() -> GoogleGenerativeAIEmbeddings:
    """Create Gemini text embeddings (supports English, Hindi, and Hinglish)."""
    return GoogleGenerativeAIEmbeddings(model="gemini-embedding-001")


def get_vector_store(rebuild: bool = False) -> Chroma:
    """Load or build the persistent Chroma vector store for the FAQ."""
    global _vector_store
    if _vector_store is not None and not rebuild:
        return _vector_store

    persist_dir = Path(settings.CHROMA_PERSIST_DIR)
    persist_dir.mkdir(parents=True, exist_ok=True)
    embeddings = _get_embeddings()

    store = Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=str(persist_dir),
    )

    existing_count = store._collection.count()
    if rebuild or existing_count == 0:
        if rebuild and existing_count > 0:
            store.delete_collection()
            store = Chroma(
                collection_name=COLLECTION_NAME,
                embedding_function=embeddings,
                persist_directory=str(persist_dir),
            )
        docs = load_faq_documents()
        store.add_documents(docs)

    _vector_store = store
    return _vector_store


def answer_faq_question(question: str, k: int = 3) -> dict[str, Any]:
    """
    Answer a customer question strictly from the FAQ/price list.
    Returns {'found': bool, 'answer': str, 'sources': list[str], 'best_distance': float | None}.
    """
    store = get_vector_store()
    results = store.similarity_search_with_score(question, k=k)

    if not results:
        return {
            "found": False,
            "answer": (
                "I don't have that information in our FAQ right now. "
                "Let me pass this to a human support specialist who can help you."
            ),
            "sources": [],
            "best_distance": None,
        }

    best_doc, best_distance = results[0]
    sources = [doc.metadata.get("section", "FAQ") for doc, _ in results]

    if best_distance > MAX_DISTANCE_THRESHOLD:
        return {
            "found": False,
            "answer": (
                "I don't have exact information for that question in our FAQ. "
                "I'll connect you with a human support specialist."
            ),
            "sources": sources,
            "best_distance": float(best_distance),
        }

    context = "\n\n---\n\n".join(doc.page_content for doc, _ in results)

    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "You are a support assistant for FixFlow home appliance repair. "
                "Answer ONLY using the FAQ context below. Never invent prices, timelines, or policies. "
                "If the customer asks for a specific repair cost or anything the FAQ says is unavailable "
                "or requires a technician/human, set found=False and clearly state that you do not have "
                "that exact information and are handing it off to a human specialist.",
            ),
            (
                "human",
                "FAQ Context:\n{context}\n\nCustomer Question: {question}",
            ),
        ]
    )

    llm = ChatGoogleGenerativeAI(model=settings.LLM_MODEL, temperature=0)
    chain = prompt | llm.with_structured_output(RagAnswer)
    result: RagAnswer = chain.invoke({"context": context, "question": question})

    return {
        "found": result.found,
        "answer": result.answer,
        "sources": sources,
        "best_distance": float(best_distance),
    }


if __name__ == "__main__":
    # Quick smoke test: one known FAQ question + Test Case 7 (unknown cost)
    get_vector_store(rebuild=True)
    for q in [
        "What is the inspection fee?",
        "How much will the repair cost?",
    ]:
        print(f"\nQ: {q}")
        print(answer_faq_question(q))