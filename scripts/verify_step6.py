
import asyncio
import subprocess
import sys
import time
import urllib.request

from app.agent.graph import run_storeops_agent
from app.security.auth import authenticate_user, verify_access_token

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

    raise RuntimeError(
        "Inventory Streamable HTTP MCP server failed to start."
    )


async def test_agent():
    staff_jwt = authenticate_user("friend2", "pass1234")
    staff_user = verify_access_token(staff_jwt)

    mgr_jwt = authenticate_user("friend1", "pass1234")
    mgr_user = verify_access_token(mgr_jwt)

    print("--- 1. Staff Query: Combined Stock (MCP) + Return Policy (RAG) ---")
    reply1 = await run_storeops_agent(
        user=staff_user,
        raw_jwt=staff_jwt,
        user_message=(
            "How many units of SKU-101 do we have in stock, "
            "and what is our restocking fee for opened headphones?"
        ),
        thread_id="session_1",
    )
    print(f"Agent to Staff:\n{reply1}\n")

    print("--- 2. Staff Security Boundary Test: Attempting a Reorder ---")
    reply2 = await run_storeops_agent(
        user=staff_user,
        raw_jwt=staff_jwt,
        user_message="Please place a reorder for 30 units of SKU-102.",
        thread_id="session_1",
    )
    print(f"Agent to Staff:\n{reply2}\n")

    print("--- 3. Manager Long-Term Memory Save (Thread A) ---")
    reply3 = await run_storeops_agent(
        user=mgr_user,
        raw_jwt=mgr_jwt,
        user_message=(
            "Remember this permanent note: Always prioritize "
            "AudioTech Wholesale for urgent headphone restocks."
        ),
        thread_id="mgr_thread_A",
    )
    print(f"Agent to Manager (Thread A):\n{reply3}\n")

    print("--- 4. Manager Long-Term Memory Recall (Brand New Thread B) ---")
    reply4 = await run_storeops_agent(
        user=mgr_user,
        raw_jwt=mgr_jwt,
        user_message=(
            "Which supplier should I prioritize for urgent headphone "
            "restocks according to my saved notes?"
        ),
        thread_id="mgr_thread_B",
    )
    print(f"Agent to Manager (Thread B):\n{reply4}\n")


def run_check():
    # Windows: use SelectorEventLoop for async PostgreSQL compatibility.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(
            asyncio.WindowsSelectorEventLoopPolicy()
        )

    proc = subprocess.Popen(
        [sys.executable, "-m", "app.mcp_servers.inventory_http"],
    )

    try:
        wait_for_server()
        asyncio.run(test_agent())

    finally:
        proc.terminate()

        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    run_check()
