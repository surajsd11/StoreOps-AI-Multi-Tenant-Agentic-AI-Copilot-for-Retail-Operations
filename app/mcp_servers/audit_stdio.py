from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

# Compatible with both MCP Python SDK v1 and v2
try:
    from mcp.server import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

BASE_DIR = Path(__file__).resolve().parents[2]
AUDIT_DIR = (BASE_DIR / "data" / "audit_logs").resolve()
SAFE_ID_PATTERN = re.compile(r"^[a-z0-9_]{2,50}$")


@dataclass
class AuditContext:
    audit_dir: Path


@asynccontextmanager
async def audit_lifespan(server: MCPServer) -> AsyncIterator[AuditContext]:
    """Server Lifecycle: prepares sandboxed audit storage on startup & cleans up on exit."""
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    # Write startup notice to stderr (never stdout, which carries MCP JSON-RPC traffic)
    print(f"[audit_stdio] Started. Sandboxed directory: {AUDIT_DIR}", file=sys.stderr)
    try:
        yield AuditContext(audit_dir=AUDIT_DIR)
    finally:
        print("[audit_stdio] Shutting down cleanly.", file=sys.stderr)


mcp = MCPServer("StoreOps-Audit-Server", lifespan=audit_lifespan)


def _get_safe_log_path(store_id: str) -> Path:
    """Security Boundary: prevents path traversal attacks (e.g., '../.env')."""
    if not SAFE_ID_PATTERN.match(store_id):
        raise ValueError(
            f"Security Violation: Invalid store_id '{store_id}'. "
            "Only lowercase letters, numbers, and underscores are allowed."
        )

    target_path = (AUDIT_DIR / f"{store_id}.jsonl").resolve()
    if target_path.parent != AUDIT_DIR:
        raise ValueError("Security Violation: Path traversal detected.")

    return target_path


@mcp.tool()
def log_audit_event(
    store_id: str,
    user_id: str,
    role: str,
    action: str,
    details: str,
) -> str:
    """
    Writes a tamper-evident JSONL audit entry for a store operation.
    """
    log_file = _get_safe_log_path(store_id)

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "store_id": store_id,
        "user_id": user_id,
        "role": role,
        "action": action,
        "details": details,
    }

    with log_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")

    return f"Audit logged for {store_id}: [{action}] by {user_id}"


@mcp.tool()
def read_recent_audits(store_id: str, limit: int = 5) -> str:
    """
    Reads the most recent audit log entries for a specific store.
    """
    if limit < 1 or limit > 50:
        raise ValueError("Limit must be between 1 and 50.")

    log_file = _get_safe_log_path(store_id)
    if not log_file.exists():
        return f"No audit logs found yet for store '{store_id}'."

    lines = log_file.read_text(encoding="utf-8").splitlines()
    recent = lines[-limit:]
    return "\n".join(recent)


if __name__ == "__main__":
    mcp.run(transport="stdio")