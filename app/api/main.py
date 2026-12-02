import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Literal
import urllib.request

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
import uvicorn

from app.agent.graph import resume_storeops_agent, run_storeops_agent
from app.db import init_database
from app.observability.tracer import fetch_store_traces
from app.security.auth import (
    UserContext,
    admin_create_user,
    admin_remove_user,
    approve_pending_user,
    authenticate_user,
    change_user_password,
    list_pending_managers,
    list_store_users,
    register_user,
    verify_access_token,
)

BASE_DIR = Path(__file__).resolve().parents[2]
INDEX_HTML_PATH = BASE_DIR / "app" / "static" / "index.html"

INVENTORY_HEALTH_URL = "http://127.0.0.1:8001/health"
security_scheme = HTTPBearer()

RATE_LIMIT_MAX_REQUESTS = 20
RATE_LIMIT_WINDOW_SECONDS = 60
_user_request_timestamps: dict[str, deque[float]] = defaultdict(deque)


def _wait_for_inventory_mcp(timeout: float = 12.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(INVENTORY_HEALTH_URL, timeout=1) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError("Inventory Streamable HTTP MCP server failed to start on port 8001.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_database()
    mcp_proc = subprocess.Popen(
        [sys.executable, "-m", "app.mcp_servers.inventory_http"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_inventory_mcp()
        app.state.inventory_mcp_proc = mcp_proc
        yield
    finally:
        mcp_proc.terminate()
        try:
            mcp_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            mcp_proc.kill()


app = FastAPI(
    title="StoreOps AI — Multi-Tenant Store Operations Copilot",
    version="1.2.0",
    lifespan=lifespan,
)


# --- Schemas ---

class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserContext


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=6, max_length=100)
    store_id: Literal["store_alpha", "store_beta"]
    role: Literal["staff", "manager"] = "staff"


class ApproveUserRequest(BaseModel):
    user_id: str


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=6)


class AdminCreateUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=6, max_length=100)
    role: Literal["staff", "manager"] = "staff"


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    thread_id: str = Field(default="default_session", min_length=1, max_length=64)


class ApproveRequest(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=64)
    approved: bool


class ChatResponse(BaseModel):
    status: Literal["completed", "approval_required"]
    reply: str
    pending_action: dict[str, Any] | None = None
    telemetry: dict[str, Any] | None = None
    user_id: str
    store_id: str
    role: str
    thread_id: str


# --- Auth & Rate Limit Dependency ---

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
) -> tuple[UserContext, str]:
    raw_jwt = credentials.credentials
    try:
        user_ctx = verify_access_token(raw_jwt)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    now = time.time()
    timestamps = _user_request_timestamps[user_ctx.user_id]
    while timestamps and now - timestamps[0] > RATE_LIMIT_WINDOW_SECONDS:
        timestamps.popleft()

    if len(timestamps) >= RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait a minute.",
        )
    timestamps.append(now)
    return user_ctx, raw_jwt


# --- Routes ---

@app.get("/", include_in_schema=False)
async def serve_ui():
    """Serves the ChatGPT-style Web UI."""
    return FileResponse(INDEX_HTML_PATH)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "StoreOps AI Gateway"}


@app.post("/auth/login", response_model=LoginResponse)
async def login(payload: LoginRequest):
    try:
        token = authenticate_user(payload.username, payload.password)
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    user_ctx = verify_access_token(token)
    return LoginResponse(access_token=token, user=user_ctx)


@app.post("/auth/register")
async def register(payload: RegisterRequest):
    try:
        created = register_user(
            username=payload.username,
            password=payload.password,
            store_id=payload.store_id,
            role=payload.role,
        )
        msg = (
            "Registration successful! You can sign in now."
            if created["status"] == "active"
            else "Manager registration submitted! An active Store Manager must approve your account before you can log in."
        )
        return {"message": msg, "user": created}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post("/auth/change-password")
async def change_password_endpoint(
    payload: ChangePasswordRequest,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    """Allows any authenticated staff or manager to change their own password."""
    user_ctx, _ = auth_data
    try:
        msg = change_user_password(user_ctx, payload.old_password, payload.new_password)
        return {"message": msg}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.get("/admin/pending-users")
async def get_pending_users(auth_data: tuple[UserContext, str] = Depends(get_current_user)):
    user_ctx, _ = auth_data
    try:
        return {"pending": list_pending_managers(user_ctx)}
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@app.post("/admin/approve-user")
async def approve_user_endpoint(
    payload: ApproveUserRequest,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    user_ctx, _ = auth_data
    try:
        msg = approve_pending_user(user_ctx, payload.user_id)
        return {"message": msg}
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.get("/admin/users")
async def get_store_users_endpoint(auth_data: tuple[UserContext, str] = Depends(get_current_user)):
    """Lists all users in the manager's store."""
    user_ctx, _ = auth_data
    try:
        return {"users": list_store_users(user_ctx)}
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@app.post("/admin/users")
async def create_store_user_endpoint(
    payload: AdminCreateUserRequest,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    """Allows a manager to add an active staff or manager user directly."""
    user_ctx, _ = auth_data
    try:
        created = admin_create_user(
            manager=user_ctx,
            username=payload.username,
            password=payload.password,
            role=payload.role,
        )
        return {"message": f"Created {created['role']} account '{created['username']}'.", "user": created}
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.delete("/admin/users/{target_identifier}")
async def delete_store_user_endpoint(
    target_identifier: str,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    """Allows a manager to remove a user from their store."""
    user_ctx, _ = auth_data
    try:
        msg = admin_remove_user(manager=user_ctx, target_identifier=target_identifier)
        return {"message": msg}
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.get("/admin/traces")
async def get_observability_traces(
    limit: int = 25,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    """Returns tenant-isolated latency, tool usage, and trace logs for Store Managers."""
    user_ctx, _ = auth_data
    if user_ctx.role != "manager":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Store Managers can inspect observability traces.",
        )
    return fetch_store_traces(store_id=user_ctx.store_id, limit=min(limit, 100))


@app.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    user_ctx, raw_jwt = auth_data
    try:
        result = await run_storeops_agent(
            user=user_ctx,
            raw_jwt=raw_jwt,
            user_message=payload.message,
            thread_id=payload.thread_id,
        )
        return ChatResponse(
            status=result["status"],
            reply=result["reply"],
            pending_action=result.get("pending_action"),
            telemetry=result.get("telemetry"),
            user_id=user_ctx.user_id,
            store_id=user_ctx.store_id,
            role=user_ctx.role,
            thread_id=payload.thread_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Agent execution failed: {exc}",
        ) from exc


@app.post("/chat/approve", response_model=ChatResponse)
async def approve_action(
    payload: ApproveRequest,
    auth_data: tuple[UserContext, str] = Depends(get_current_user),
):
    """Resumes a paused Human-in-the-Loop action request."""
    user_ctx, raw_jwt = auth_data
    try:
        result = await resume_storeops_agent(
            user=user_ctx,
            raw_jwt=raw_jwt,
            thread_id=payload.thread_id,
            approved=payload.approved,
        )
        return ChatResponse(
            status=result["status"],
            reply=result["reply"],
            pending_action=result.get("pending_action"),
            telemetry=result.get("telemetry"),
            user_id=user_ctx.user_id,
            store_id=user_ctx.store_id,
            role=user_ctx.role,
            thread_id=payload.thread_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to resume action: {exc}",
        ) from exc


if __name__ == "__main__":
    config = uvicorn.Config("app.api.main:app", host="0.0.0.0", port=8000, reload=False)
    server = uvicorn.Server(config)

    if sys.platform == "win32":
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(server.serve())