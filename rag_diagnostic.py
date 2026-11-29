import asyncio
import selectors

from sqlalchemy import text

from voiceops.database.connection import close_db, engine


async def main():
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("""
                SELECT
                    COUNT(*) AS total_chunks,
                    COUNT(DISTINCT document_name) AS total_documents,
                    COUNT(*) FILTER (
                        WHERE embedding IS NOT NULL
                    ) AS embedded_chunks,
                    MIN(vector_dims(embedding)) AS min_dimensions,
                    MAX(vector_dims(embedding)) AS max_dimensions
                FROM document_chunks
            """))

            print("\n=== RAG DATABASE SUMMARY ===")
            print(result.mappings().one())

            result = await connection.execute(text("""
                SELECT
                    document_name,
                    file_name,
                    COUNT(*) AS chunk_count
                FROM document_chunks
                GROUP BY document_name, file_name
                ORDER BY document_name
            """))

            print("\n=== STORED SOP DOCUMENTS ===")
            for row in result.mappings():
                print(dict(row))
    finally:
        await close_db()


asyncio.run(
    main(),
    loop_factory=lambda: asyncio.SelectorEventLoop(
        selectors.SelectSelector()
    ),
)
