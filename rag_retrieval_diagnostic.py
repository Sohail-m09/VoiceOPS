import asyncio
import selectors

from voiceops.config import get_settings
from voiceops.database.connection import AsyncSessionLocal
from voiceops.rag.embeddings import create_gemini_client
from voiceops.rag.retrieval import retrieve_relevant_context

QUERY = "Explain the standard operating procedure for physical stock counting."


async def main():
    settings = get_settings()

    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from configuration.")

    client = create_gemini_client(
        settings.gemini_api_key.get_secret_value()
    )

    async with AsyncSessionLocal() as session:
        result = await retrieve_relevant_context(
            session=session,
            query_text=QUERY,
            client=client,
            model=settings.gemini_embedding_model,
            dimensions=settings.gemini_embedding_dimensions,
            top_k=5,
            candidate_k=20,
            rrf_constant=60,
        )

    print("\n=== RETRIEVAL SUMMARY ===")
    print("Retrieved chunks:", result["retrieved_count"])
    print("Sources:", len(result["sources"]))

    print("\n=== RETRIEVED SOURCES ===")
    for source in result["sources"]:
        print({
            "document_name": source["document_name"],
            "file_name": source["file_name"],
            "chunk_id": source["chunk_id"],
            "rrf_score": source["rrf_score"],
            "vector_rank": source["vector_rank"],
            "keyword_rank": source["keyword_rank"],
        })

    print("\n=== RETRIEVAL CONTEXT ===")
    print(result["context"])


if __name__ == "__main__":
    asyncio.run(
        main(),
        loop_factory=lambda: asyncio.SelectorEventLoop(
            selectors.SelectSelector()
        ),
    )
