from contextlib import asynccontextmanager
from contextvars import ContextVar
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP

from app.db import get_db_connection
from app.security.auth import UserContext, verify_access_token
from app.security.rbac import enforce_tool_permission

# Request-scoped storage holding the verified JWT user for the active HTTP call
current_user_var: ContextVar[UserContext | None] = ContextVar("current_user", default=None)

ALLOWED_ORIGINS = {
    "http://localhost",
    "http://localhost:8000",
    "http://localhost:8001",
    "http://127.0.0.1",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:8001",
}

# Initialize Stateless Streamable HTTP MCP Server
mcp = FastMCP(
    "StoreOps-Inventory-Server",
    stateless_http=True,
    json_response=True,
)


def _require_user() -> UserContext:
    user = current_user_var.get()
    if user is None:
        raise PermissionError("Unauthenticated MCP request: missing user context.")
    return user


@mcp.tool()
def check_stock(sku: str) -> str:
    """
    Checks current stock quantity and retail price for a product SKU
    in the authenticated user's store. Allowed for: staff, manager.
    """
    user = _require_user()
    enforce_tool_permission(user, "check_stock")

    clean_sku = sku.strip().upper()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT sku, item_name, stock_qty, retail_price, supplier_name
                FROM inventory
                WHERE store_id = %s AND sku = %s;
                """,
                (user.store_id, clean_sku),
            )
            row = cur.fetchone()

    if not row:
        raise ValueError(f"SKU '{clean_sku}' was not found in store '{user.store_id}'.")

    db_sku, item_name, qty, retail_price, supplier = row
    return (
        f"Store: {user.store_id} | SKU: {db_sku} ({item_name}) | "
        f"In Stock: {qty} units | Retail Price: ${retail_price} | Supplier: {supplier}"
    )


@mcp.tool()
def get_wholesale_margins(sku: str) -> str:
    """
    Retrieves confidential wholesale cost and profit margin for a SKU.
    Allowed for: manager ONLY.
    """
    user = _require_user()
    enforce_tool_permission(user, "get_wholesale_margins")

    clean_sku = sku.strip().upper()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT sku, item_name, retail_price, wholesale_cost
                FROM inventory
                WHERE store_id = %s AND sku = %s;
                """,
                (user.store_id, clean_sku),
            )
            row = cur.fetchone()

    if not row:
        raise ValueError(f"SKU '{clean_sku}' was not found in store '{user.store_id}'.")

    db_sku, item_name, retail_price, wholesale_cost = row
    profit = float(retail_price) - float(wholesale_cost)
    margin_pct = (profit / float(retail_price)) * 100 if retail_price > 0 else 0.0
    return (
        f"CONFIDENTIAL [{user.store_id}] {db_sku} ({item_name}): "
        f"Retail=${retail_price}, Wholesale=${wholesale_cost}, "
        f"Profit=${profit:.2f} ({margin_pct:.1f}% margin)"
    )


@mcp.tool()
def create_reorder_request(sku: str, quantity: int) -> str:
    """
    Places a supplier purchase reorder request for low-stock inventory.
    Allowed for: manager ONLY.
    """
    user = _require_user()
    enforce_tool_permission(user, "create_reorder_request")

    if quantity <= 0 or quantity > 1000:
        raise ValueError("Reorder quantity must be between 1 and 1000 units.")

    clean_sku = sku.strip().upper()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Verify SKU belongs to this manager's store
            cur.execute(
                "SELECT item_name, supplier_name FROM inventory WHERE store_id = %s AND sku = %s;",
                (user.store_id, clean_sku),
            )
            item = cur.fetchone()
            if not item:
                raise ValueError(f"Cannot reorder: SKU '{clean_sku}' not found in '{user.store_id}'.")

            cur.execute(
                """
                INSERT INTO reorder_requests (store_id, sku, quantity, requested_by, status)
                VALUES (%s, %s, %s, %s, 'APPROVED')
                RETURNING id;
                """,
                (user.store_id, clean_sku, quantity, user.user_id),
            )
            order_id = cur.fetchone()[0]
        conn.commit()

    return (
        f"Reorder #{order_id} APPROVED for {user.store_id}: "
        f"{quantity}x {clean_sku} ({item[0]}) from {item[1]}."
    )


@mcp.tool()
def add_product(
    sku: str,
    item_name: str,
    stock_qty: int,
    retail_price: float,
    wholesale_cost: float,
    supplier_name: str,
) -> str:
    """
    Adds a new product (or updates an existing SKU) in the manager's store inventory.
    Allowed for: manager ONLY.
    """
    user = _require_user()
    enforce_tool_permission(user, "add_product")

    clean_sku = sku.strip().upper()
    if stock_qty < 0 or retail_price <= 0 or wholesale_cost < 0:
        raise ValueError("Stock quantity cannot be negative and prices must be positive.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO inventory (store_id, sku, item_name, stock_qty, retail_price, wholesale_cost, supplier_name)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (store_id, sku) DO UPDATE SET
                    item_name = EXCLUDED.item_name,
                    stock_qty = EXCLUDED.stock_qty,
                    retail_price = EXCLUDED.retail_price,
                    wholesale_cost = EXCLUDED.wholesale_cost,
                    supplier_name = EXCLUDED.supplier_name;
                """,
                (user.store_id, clean_sku, item_name.strip(), stock_qty, retail_price, wholesale_cost, supplier_name.strip()),
            )
        conn.commit()

    return (
        f"Product saved in {user.store_id}: {clean_sku} — {item_name} "
        f"(Qty: {stock_qty}, Retail: ${retail_price:.2f}, Wholesale: ${wholesale_cost:.2f}, Supplier: {supplier_name})."
    )


@mcp.tool()
def remove_product(sku: str) -> str:
    """
    Permanently removes a product SKU from the manager's store inventory.
    Allowed for: manager ONLY.
    """
    user = _require_user()
    enforce_tool_permission(user, "remove_product")

    clean_sku = sku.strip().upper()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM inventory
                WHERE store_id = %s AND sku = %s
                RETURNING item_name;
                """,
                (user.store_id, clean_sku),
            )
            deleted = cur.fetchone()
        conn.commit()

    if not deleted:
        raise ValueError(f"SKU '{clean_sku}' was not found in store '{user.store_id}'.")

    return f"Removed SKU {clean_sku} ({deleted[0]}) from {user.store_id} inventory."

# Server Lifecycle Management
@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="StoreOps Inventory MCP Server", lifespan=lifespan)


@app.middleware("http")
async def mcp_security_middleware(request: Request, call_next):
    """
    Enforces MCP HTTP security standards on /mcp:
    1. Origin header validation (prevents DNS rebinding)
    2. Bearer JWT Authentication (AuthN)
    """
    if request.url.path == "/health":
        return await call_next(request)

    # 1. Validate Origin if sent by a browser/client
    origin = request.headers.get("origin")
    if origin and origin not in ALLOWED_ORIGINS:
        return JSONResponse(
            status_code=403,
            content={"error": f"Forbidden Origin: {origin}"},
        )

    # 2. Verify JWT Bearer Token
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        return JSONResponse(
            status_code=401,
            content={"error": "Missing or invalid Authorization Bearer header."},
        )

    token = auth_header.removeprefix("Bearer ").strip()
    try:
        user_ctx = verify_access_token(token)
    except ValueError as exc:
        return JSONResponse(status_code=401, content={"error": str(exc)})

    reset_token = current_user_var.set(user_ctx)
    try:
        return await call_next(request)
    finally:
        current_user_var.reset(reset_token)


@app.get("/health")
async def health():
    return {"status": "healthy", "transport": "streamable-http"}


# Mount Streamable HTTP MCP endpoint at /mcp
app.mount("/", mcp.streamable_http_app())


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)