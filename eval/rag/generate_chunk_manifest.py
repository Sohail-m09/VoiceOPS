
import json
from pathlib import Path

from voiceops.rag.chunking import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    chunk_document,
)
from voiceops.rag.ingestion import discover_documents
from voiceops.rag.parsing import extract_document

PROJECT_ROOT = Path(__file__).resolve().parents[2]

CORPUS_DIRECTORY = PROJECT_ROOT / "data" / "evaluation" / "warehouse_sops"

OUTPUT_FILE = (
    PROJECT_ROOT / "eval" / "rag" / "artifacts" / "chunk_manifest.jsonl"
)


def generate_manifest() -> None:
    """Generate a deterministic manifest of evaluation corpus chunks."""

    if not CORPUS_DIRECTORY.is_dir():
        raise FileNotFoundError(
            f"Evaluation corpus directory not found: {CORPUS_DIRECTORY}"
        )

    documents = discover_documents(CORPUS_DIRECTORY)

    if not documents:
        raise ValueError("No supported documents found in evaluation corpus.")

    all_chunks: list[dict] = []
    seen_chunk_ids: set[str] = set()

    for document_metadata in documents:
        extracted_document = extract_document(
            CORPUS_DIRECTORY,
            document_metadata,
        )

        chunks = chunk_document(
            extracted_document,
            chunk_size=DEFAULT_CHUNK_SIZE,
            chunk_overlap=DEFAULT_CHUNK_OVERLAP,
        )

        for chunk in chunks:
            chunk_id = chunk["chunk_id"]

            if chunk_id in seen_chunk_ids:
                raise ValueError(
                    f"Duplicate chunk ID detected: {chunk_id}"
                )

            seen_chunk_ids.add(chunk_id)

            all_chunks.append(
                {
                    "chunk_id": chunk_id,
                    "document_name": chunk["document_name"],
                    "file_name": chunk["file_name"],
                    "file_path": chunk["file_path"],
                    "sha256": chunk["sha256"],
                    "chunk_index": chunk["chunk_index"],
                    "source_segment_index": chunk["source_segment_index"],
                    "source_segment_type": chunk["source_segment_type"],
                    "source_page": chunk["source_page"],
                    "chunk_size": DEFAULT_CHUNK_SIZE,
                    "chunk_overlap": DEFAULT_CHUNK_OVERLAP,
                    "char_count": chunk["char_count"],
                    "text": chunk["text"],
                }
            )

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    with OUTPUT_FILE.open("w", encoding="utf-8", newline="\n") as file:
        for chunk in all_chunks:
            file.write(
                json.dumps(chunk, ensure_ascii=False) + "\n"
            )

    print("\nRAG evaluation chunk manifest generated.")
    print("----------------------------------------")
    print(f"Corpus directory : {CORPUS_DIRECTORY}")
    print(f"Documents        : {len(documents)}")
    print(f"Total chunks     : {len(all_chunks)}")
    print(f"Unique chunk IDs : {len(seen_chunk_ids)}")
    print(f"Chunk size       : {DEFAULT_CHUNK_SIZE}")
    print(f"Chunk overlap    : {DEFAULT_CHUNK_OVERLAP}")
    print(f"Output file      : {OUTPUT_FILE}")


if __name__ == "__main__":
    generate_manifest()
