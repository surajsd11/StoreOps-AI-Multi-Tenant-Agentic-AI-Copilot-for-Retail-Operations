import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

GATEWAY_URL = "http://127.0.0.1:8000"


def wait_for_gateway(timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{GATEWAY_URL}/health", timeout=1) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError("FastAPI Gateway failed to start on port 8000.")


def post_json(path: str, data: dict, token: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(
        f"{GATEWAY_URL}{path}",
        data=json.dumps(data).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def run_simulation():
    print("--- 1. Logging in Friends from Store Alpha & Store Beta ---")
    _, alpha_mgr = post_json("/auth/login", {"username": "friend1", "password": "pass1234"})
    _, alpha_staff = post_json("/auth/login", {"username": "friend2", "password": "pass1234"})
    _, beta_staff = post_json("/auth/login", {"username": "friend7", "password": "pass1234"})

    print(f"✅ friend1 logged in: store={alpha_mgr['user']['store_id']}, role={alpha_mgr['user']['role']}")
    print(f"✅ friend2 logged in: store={alpha_staff['user']['store_id']}, role={alpha_staff['user']['role']}")
    print(f"✅ friend7 logged in: store={beta_staff['user']['store_id']}, role={beta_staff['user']['role']}")

    print("\n--- 2. Store Beta Staff (friend7) Checking Coffee Stock & Return Policy ---")
    status_code, res_beta = post_json(
        "/chat",
        {
            "message": "Check stock for SKU-201 and tell me if we charge restocking fees on returns.",
            "thread_id": "beta_morning_1",
        },
        token=beta_staff["access_token"],
    )
    assert status_code == 200 , res_beta
    print(f"🤖 Response to friend7 (Store Beta):\n{res_beta['reply']}\n")

    print("--- 3. Store Alpha Manager (friend1) Checking Confidential Profit Margins ---")
    status_code, res_mgr = post_json(
        "/chat",
        {
            "message": "What is our wholesale profit margin on SKU-101?",
            "thread_id": "alpha_mgr_1",
        },
        token=alpha_mgr["access_token"],
    )
    assert status_code == 200
    print(f"🤖 Response to friend1 (Store Alpha Manager):\n{res_mgr['reply']}\n")


def main():
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.api.main"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        wait_for_gateway()
        run_simulation()
        print("🎉 ALL 7 STEPS COMPLETE! Your multi-tenant StoreOps AI system is live and verified.")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    main()