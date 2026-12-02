import asyncio
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run_check():
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_servers.audit_stdio"],
    )

    print("--- 1. Starting stdio MCP Server & Discovering Tools ---")
    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            tools_response = await session.list_tools()
            tool_names = [t.name for t in tools_response.tools]
            print(f"✅ Discovered tools via stdio: {tool_names}")
            assert "log_audit_event" in tool_names

            print("\n--- 2. Writing & Reading Store Alpha Audit Log ---")
            write_res = await session.call_tool(
                "log_audit_event",
                arguments={
                    "store_id": "store_alpha",
                    "user_id": "u_02",
                    "role": "staff",
                    "action": "CHECK_STOCK",
                    "details": "Checked stock for SKU-101",
                },
            )
            print(f"✅ Write response: {write_res.content[0].text}")

            read_res = await session.call_tool(
                "read_recent_audits",
                arguments={"store_id": "store_alpha", "limit": 3},
            )
            print(f"✅ Latest log entry:\n{read_res.content[0].text}")

            print("\n--- 3. Testing Path Traversal Security Boundary ---")
            bad_res = await session.call_tool(
                "log_audit_event",
                arguments={
                    "store_id": "../evil_hack",
                    "user_id": "u_02",
                    "role": "staff",
                    "action": "HACK",
                    "details": "Attempted directory escape",
                },
            )
            assert bad_res.isError is True, "Server should have flagged isError=True!"
            print(f"✅ Path traversal blocked cleanly (isError=True): {bad_res.content[0].text}")


if __name__ == "__main__":
    asyncio.run(run_check())