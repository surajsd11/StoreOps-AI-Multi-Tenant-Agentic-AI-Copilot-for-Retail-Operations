import asyncio
import subprocess
import sys
import time
import urllib.request
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app.security.auth import authenticate_user

SERVER_URL = "http://127.0.0.1:8001/mcp"
HEALTH_URL = "http://127.0.0.1:8001/health"


def wait_for_server(timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(HEALTH_URL, timeout=1) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError("Inventory Streamable HTTP MCP server failed to start.")


async def test_mcp_calls():
    staff_token = authenticate_user("friend2", "pass1234")     # staff @ store_alpha
    manager_token = authenticate_user("friend1", "pass1234")   # manager @ store_alpha

    print("--- 1. Connecting as STAFF (friend2 @ store_alpha) via Streamable HTTP ---")
    async with streamablehttp_client(
        SERVER_URL,
        headers={"Authorization": f"Bearer {staff_token}"},
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            tools = await session.list_tools()
            print(f"✅ Discovered Streamable HTTP tools: {[t.name for t in tools.tools]}")

            # Staff checking stock -> Allowed
            stock_res = await session.call_tool("check_stock", {"sku": "SKU-101"})
            assert not stock_res.isError
            print(f"✅ Staff check_stock succeeded: {stock_res.content[0].text}")

            # Staff checking profit margins -> Blocked by RBAC
            margin_res = await session.call_tool("get_wholesale_margins", {"sku": "SKU-101"})
            assert margin_res.isError is True
            print(f"✅ Staff get_wholesale_margins blocked: {margin_res.content[0].text}")

    print("\n--- 2. Connecting as MANAGER (friend1 @ store_alpha) via Streamable HTTP ---")
    async with streamablehttp_client(
        SERVER_URL,
        headers={"Authorization": f"Bearer {manager_token}"},
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            # Manager viewing margins -> Allowed
            margin_res = await session.call_tool("get_wholesale_margins", {"sku": "SKU-101"})
            assert not margin_res.isError
            print(f"✅ Manager margins succeeded: {margin_res.content[0].text}")

            # Manager placing reorder -> Allowed
            order_res = await session.call_tool(
                "create_reorder_request", {"sku": "SKU-102", "quantity": 25}
            )
            assert not order_res.isError
            print(f"✅ Manager reorder succeeded: {order_res.content[0].text}")

            # Cross-tenant boundary: store_alpha manager looking up store_beta SKU-201
            leak_res = await session.call_tool("check_stock", {"sku": "SKU-201"})
            assert leak_res.isError is True
            print(f"✅ Cross-tenant isolation verified: {leak_res.content[0].text}")


def run_check():
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.mcp_servers.inventory_http"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        wait_for_server()
        asyncio.run(test_mcp_calls())
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    run_check()