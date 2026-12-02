from app.db import init_database, get_db_connection
from app.config import get_llm, get_embeddings


def run_check():
    print("--- 1. Initializing PostgreSQL & pgvector ---")
    init_database()

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT extname FROM pg_extension WHERE extname = 'vector';")
            assert cur.fetchone()[0] == "vector", "pgvector not enabled!"
    print("✅ pgvector extension verified.")

    print("\n--- 2. Testing Local Ollama Embeddings ---")
    embeddings = get_embeddings()
    vec = embeddings.embed_query("What is the store return policy?")
    print(f"✅ Embedding generated! Vector length: {len(vec)}")

    print("\n--- 3. Testing Local Ollama Chat Model ---")
    llm = get_llm()
    reply = llm.invoke("Reply with only two words: System Ready")
    print(f"✅ Ollama replied: {reply.content.strip()}")


if __name__ == "__main__":
    run_check()