import psycopg
from app.config import settings


def get_db_connection():
    """Opens a standard PostgreSQL connection."""
    return psycopg.connect(settings.database_url)


def init_database():
    """Creates/updates the pgvector extension and core multi-tenant shop tables."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS stores (
                    store_id VARCHAR(50) PRIMARY KEY,
                    store_name VARCHAR(100) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id VARCHAR(50) PRIMARY KEY,
                    username VARCHAR(50) UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    store_id VARCHAR(50) REFERENCES stores(store_id) ON DELETE CASCADE,
                    role VARCHAR(20) NOT NULL CHECK (role IN ('staff', 'manager')),
                    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'pending')),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Safe migration for existing databases
            cur.execute("""
                ALTER TABLE users
                ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'active';
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS inventory (
                    id SERIAL PRIMARY KEY,
                    store_id VARCHAR(50) REFERENCES stores(store_id) ON DELETE CASCADE,
                    sku VARCHAR(50) NOT NULL,
                    item_name VARCHAR(100) NOT NULL,
                    stock_qty INT NOT NULL DEFAULT 0,
                    retail_price NUMERIC(10, 2) NOT NULL,
                    wholesale_cost NUMERIC(10, 2) NOT NULL,
                    supplier_name VARCHAR(100) NOT NULL,
                    UNIQUE(store_id, sku)
                );
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS reorder_requests (
                    id SERIAL PRIMARY KEY,
                    store_id VARCHAR(50) REFERENCES stores(store_id) ON DELETE CASCADE,
                    sku VARCHAR(50) NOT NULL,
                    quantity INT NOT NULL,
                    requested_by VARCHAR(50) REFERENCES users(user_id),
                    status VARCHAR(20) DEFAULT 'APPROVED',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Observability table (used in Phase B)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS agent_traces (
                    id SERIAL PRIMARY KEY,
                    trace_id VARCHAR(64) NOT NULL,
                    store_id VARCHAR(50) NOT NULL,
                    user_id VARCHAR(50) NOT NULL,
                    role VARCHAR(20) NOT NULL,
                    user_message TEXT NOT NULL,
                    tools_called TEXT NOT NULL,
                    status VARCHAR(30) NOT NULL,
                    latency_ms INT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
        conn.commit()
    print("✅ Database tables and pgvector extension initialized successfully!")