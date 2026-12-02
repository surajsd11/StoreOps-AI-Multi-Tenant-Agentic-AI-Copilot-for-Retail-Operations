from pathlib import Path
from langchain_core.documents import Document
from langchain_postgres import PGVector
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config import get_embeddings, settings
from app.security.auth import UserContext

BASE_DIR = Path(__file__).resolve().parents[2]
POLICIES_DIR = BASE_DIR / "data" / "policies"


def _sqlalchemy_db_url() -> str:
    """Converts standard postgresql:// URL to SQLAlchemy's psycopg3 dialect."""
    if settings.database_url.startswith("postgresql://"):
        return settings.database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return settings.database_url


def get_vector_store() -> PGVector:
    """Initializes the PGVector store backed by local Ollama embeddings."""
    return PGVector(
        embeddings=get_embeddings(),
        collection_name="store_policies",
        connection=_sqlalchemy_db_url(),
        use_jsonb=True,
    )


def ingest_store_policies() -> int:
    """
    Reads policy files from data/policies/, chunks them, tags each chunk
    with its tenant store_id, and upserts them into PostgreSQL pgvector.
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=100,
    )

    policy_files = {
        "store_alpha": POLICIES_DIR / "store_alpha_policy.txt",
        "store_beta": POLICIES_DIR / "store_beta_policy.txt",
    }

    all_docs: list[Document] = []
    all_ids: list[str] = []

    for store_id, file_path in policy_files.items():
        if not file_path.exists():
            raise FileNotFoundError(f"Missing policy file: {file_path}")

        raw_text = file_path.read_text(encoding="utf-8")
        chunks = splitter.split_text(raw_text)

        for idx, chunk in enumerate(chunks):
            doc_id = f"{store_id}_{file_path.stem}_chunk_{idx}"
            all_ids.append(doc_id)
            all_docs.append(
                Document(
                    page_content=chunk,
                    metadata={
                        "store_id": store_id,
                        "source": file_path.name,
                    },
                )
            )

    vector_store = get_vector_store()
    vector_store.delete_collection()
    vector_store = get_vector_store()
    vector_store.add_documents(documents=all_docs, ids=all_ids)
    return len(all_docs)


def search_store_policies(user: UserContext, query: str, k: int = 2) -> str:
    """
    Searches store policies with mandatory tenant isolation (filter by user.store_id).
    """
    vector_store = get_vector_store()
    results = vector_store.similarity_search(
        query=query,
        k=k,
        filter={"store_id": user.store_id},
    )

    if not results:
        return f"No relevant policy documents found for store '{user.store_id}'."

    formatted = []
    for doc in results:
        source = doc.metadata.get("source", "unknown")
        formatted.append(f"\n{doc.page_content}")

    return "\n\n---\n\n".join(formatted)