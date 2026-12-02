import json
import time
import uuid
from typing import Any

from app.db import get_db_connection
from app.security.auth import UserContext
from app.security.guardrails import sanitize_for_logs

class TurnTracer:
    """Captures latency, tool calls, and outcome status for one agent turn."""

    def __init__(self, user: UserContext, user_message: str):
        self.trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        self.user = user
        self.user_message = sanitize_for_logs(user_message)
        self.tools_called: list[str] = []
        self._start_time = time.perf_counter()

    def record_tool(self, tool_name: str, args: dict[str, Any]) -> None:
        base_name = tool_name.split("__")[-1]
        safe_args = sanitize_for_logs(json.dumps(args))
        self.tools_called.append(f"{base_name}({safe_args})")

    def finish(self, status: str) -> dict[str, Any]:
        latency_ms = int((time.perf_counter() - self._start_time) * 1000)
        tools_serialized = ", ".join(self.tools_called) if self.tools_called else "none"

        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO agent_traces (
                        trace_id, store_id, user_id, role,
                        user_message, tools_called, status, latency_ms
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    (
                        self.trace_id,
                        self.user.store_id,
                        self.user.user_id,
                        self.user.role,
                        self.user_message[:1000],
                        tools_serialized,
                        status,
                        latency_ms,
                    ),
                )
            conn.commit()

        return {
            "trace_id": self.trace_id,
            "latency_ms": latency_ms,
            "tools_called": self.tools_called,
            "status": status,
        }


def fetch_store_traces(store_id: str, limit: int = 25) -> dict[str, Any]:
    """Returns summary telemetry metrics and recent traces for a single store."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_turns,
                    COALESCE(AVG(latency_ms), 0)::INT AS avg_latency_ms,
                    COUNT(*) FILTER (WHERE status = 'error') AS error_count,
                    COUNT(*) FILTER (WHERE status = 'approval_required') AS hitl_pauses
                FROM agent_traces
                WHERE store_id = %s;
                """,
                (store_id,),
            )
            stats_row = cur.fetchone()

            cur.execute(
                """
                SELECT trace_id, user_id, role, user_message, tools_called, status, latency_ms, created_at
                FROM agent_traces
                WHERE store_id = %s
                ORDER BY id DESC
                LIMIT %s;
                """,
                (store_id, limit),
            )
            rows = cur.fetchall()

    return {
        "summary": {
            "store_id": store_id,
            "total_turns": stats_row[0],
            "avg_latency_ms": stats_row[1],
            "error_count": stats_row[2],
            "hitl_pauses": stats_row[3],
        },
        "recent_traces": [
            {
                "trace_id": r[0],
                "user_id": r[1],
                "role": r[2],
                "user_message": r[3],
                "tools_called": r[4],
                "status": r[5],
                "latency_ms": r[6],
                "created_at": r[7].isoformat(),
            }
            for r in rows
        ],
    }