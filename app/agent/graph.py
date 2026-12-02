import asyncio
from logging import config
import sys
from typing import Annotated, Any, TypedDict

from distro import name
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph import graph
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.store.postgres.aio import AsyncPostgresStore
from langgraph.types import Command, interrupt
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from app.observability import tracer
from app.observability.tracer import TurnTracer
from app.config import get_llm, settings
from app.rag.store import search_store_policies
from app.security.auth import (
    UserContext,
    admin_create_user,
    admin_remove_user,
    change_user_password,
    list_store_users,
)
from app.security.guardrails import sanitize_agent_output, validate_user_input
from app.security.rbac import is_tool_allowed

INVENTORY_MCP_URL = "http://127.0.0.1:8001/mcp"

# High-risk write tools that require explicit human confirmation before execution
HITL_PROTECTED_TOOLS = {"create_reorder_request", "remove_product", "remove_store_user"}


class AgentState(TypedDict):
    """State passed between nodes in the LangGraph state machine."""
    messages: Annotated[list[BaseMessage], add_messages]
    long_term_memories: str


async def _call_stdio_audit_async(tool_name: str, arguments: dict) -> str:
    """Connects to the local stdio Audit MCP server and executes a tool."""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_servers.audit_stdio"],
    )
    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments=arguments)
            text = result.content[0].text if result.content else "Done."
            if result.isError:
                raise RuntimeError(text)
            return text


def _run_stdio_audit_sync(tool_name: str, arguments: dict) -> str:
    """Runs stdio MCP inside a ProactorEventLoop on Windows so psycopg stays on SelectorEventLoop."""
    if sys.platform == "win32":
        loop = asyncio.ProactorEventLoop()
        try:
            return loop.run_until_complete(_call_stdio_audit_async(tool_name, arguments))
        finally:
            loop.close()
            return asyncio.run(_call_stdio_audit_async(tool_name, arguments))


def _build_local_and_stdio_tools(user: UserContext, store: AsyncPostgresStore):
    """Creates user-scoped RAG, Long-Term Memory, and stdio Audit MCP tools."""

    @tool
    def search_policies(query: str = "return and warranty policy") -> str:
        """
        Searches this store's private return, warranty, and operational policy documents.
        Pass a search phrase like 'return window and restocking fee' in the 'query' field.
        """
        return search_store_policies(user=user, query=query or "return and warranty policy", k=2)

    @tool
    async def save_store_preference(fact: str) -> str:
        """
        Saves an important permanent preference or operational note for this user/store
        (e.g., preferred suppliers, reorder rules, shift notes) into long-term memory.
        """
        namespace = ("store_memories", user.store_id, user.user_id)
        key = f"note_{abs(hash(fact))}"
        await store.aput(namespace, key, {"fact": fact, "author": user.username})
        return f"Saved to long-term memory for {user.store_id}: '{fact}'"

    @tool
    async def log_audit_event(action: str, details: str) -> str:
        """
        Logs a compliance audit event via the local stdio MCP server.
        """
        args = {
            "store_id": user.store_id,
            "user_id": user.user_id,
            "role": user.role,
            "action": action,
            "details": details,
        }
        return await asyncio.to_thread(_run_stdio_audit_sync, "log_audit_event", args)

    @tool
    def change_my_password(old_password: str, new_password: str) -> str:
        """
        Changes the currently logged-in user's own password.
        Requires both old_password and new_password (min 6 characters).
        """
        return change_user_password(user=user, old_password=old_password, new_password=new_password)

    @tool
    def view_store_users() -> str:
        """Lists all staff and managers in this store (Manager only)."""
        users = list_store_users(requester=user)
        lines = [f"- {u['username']} (ID: {u['user_id']}, Role: {u['role']}, Status: {u['status']})" for u in users]
        return f"Team members in {user.store_id}:\n" + "\n".join(lines)

    @tool
    def add_store_user(username: str, password: str, role: str = "staff") -> str:
        """Adds a new active staff or manager user to this store (Manager only)."""
        created = admin_create_user(manager=user, username=username, password=password, role=role)
        return f"Created user '{created['username']}' (ID: {created['user_id']}, Role: {created['role']}) in {user.store_id}."

    @tool
    def remove_store_user(username_or_id: str) -> str:
        """Removes a user from this store by username or user_id (Manager only)."""
        return admin_remove_user(manager=user, target_identifier=username_or_id)

    candidate_tools = [
        search_policies,
        save_store_preference,
        log_audit_event,
        change_my_password,
        view_store_users,
        add_store_user,
        remove_store_user,
    ]
    # Enforce RBAC filtering on local tools as well
    rbac_map = {
        "view_store_users": "list_store_users",
        "add_store_user": "add_store_user",
        "remove_store_user": "remove_store_user",
        "change_my_password": "change_my_password",
    }
    return [
        t for t in candidate_tools
        if t.name not in rbac_map or is_tool_allowed(user, rbac_map[t.name])
    ]


def _clean_reply(messages: list[BaseMessage]) -> str:
    last_msg = messages[-1]
    text = str(last_msg.content or "")
    if "</think>" in text:
        text = text.split("</think>")[-1]
    text = text.strip()

    # Fallback if qwen3 returned empty content after running tools
    if not text:
        valid_outputs = [
            str(m.content).strip()
            for m in messages
            if isinstance(m, ToolMessage)
            and getattr(m, "status", "success") != "error"
            and m.content
        ]
        if valid_outputs:
            return "\n\n".join(valid_outputs)
        return "I couldn't complete that lookup. Please try asking again."
    return text


async def _execute_graph(
    user: UserContext,
    raw_jwt: str,
    thread_id: str,
    graph_input: Any,
    tracer: TurnTracer,
) -> dict[str, Any]:
    """Shared execution engine for starting or resuming a LangGraph turn."""
    scoped_thread_id = f"{user.store_id}:{user.user_id}:{thread_id}"

    mcp_client = MultiServerMCPClient(
        {
            "inventory": {
                "transport": "http",
                "url": INVENTORY_MCP_URL,
                "headers": {"Authorization": f"Bearer {raw_jwt}"},
            },
        },
        tool_name_prefix=False,
        handle_tool_errors=True,
    )

    discovered_mcp_tools = await mcp_client.get_tools()
    allowed_mcp_tools = [
        t for t in discovered_mcp_tools if is_tool_allowed(user, t.name)
    ]

    async with (
        AsyncPostgresSaver.from_conn_string(settings.database_url) as checkpointer,
        AsyncPostgresStore.from_conn_string(settings.database_url) as store,
    ):
        await checkpointer.setup()
        await store.setup()

        local_tools = _build_local_and_stdio_tools(user, store)
        all_tools = allowed_mcp_tools + local_tools
        tools_by_name = {t.name: t for t in all_tools}

        llm_with_tools = get_llm(temperature=0.0).bind_tools(all_tools)

        async def load_memory_node(state: AgentState) -> dict:
            namespace = ("store_memories", user.store_id, user.user_id)
            items = await store.asearch(namespace, limit=5)
            if not items:
                return {"long_term_memories": "None yet."}
            facts = [f"- {item.value.get('fact')}" for item in items]
            return {"long_term_memories": "\n".join(facts)}

        async def agent_node(state: AgentState) -> dict:
            system_prompt = SystemMessage(
                content=(
                    f"You are StoreOps AI, a helpful retail operations assistant.\n"
                    f"Current User: {user.username} (ID: {user.user_id}) | "
                    f"Store: {user.store_id} | Role: {user.role.upper()}.\n"
                    f"Saved Long-Term Notes for this user:\n{state['long_term_memories']}\n\n"
                    f"Rules:\n"
                    f"1. MANDATORY: You MUST call `search_policies` before answering ANY question about returns, warranties, suppliers, fees, or store rules.\n"
                    f"2. Always call `check_stock` for stock quantities and retail prices.\n"
                    f"3. Any user can call `change_my_password` if they provide their current and new password. Never repeat passwords back in your reply.\n"
                    f"4. Managers can also call `get_wholesale_margins`, `create_reorder_request`, `add_product`, `remove_product`, `view_store_users`, `add_store_user`, and `remove_store_user`.\n"
                    f"5. If a user asks for an action not in your available tools, politely explain that only a Store Manager has permission for that action."
                )
            )
            response = await llm_with_tools.ainvoke([system_prompt] + state["messages"])
            return {"messages": [response]}

        async def tool_node(state: AgentState) -> dict:
            last_msg = state["messages"][-1]
            tool_messages: list[ToolMessage] = []

            for call in last_msg.tool_calls:
                name = call["name"]
                args = call["args"]
                tracer.record_tool(name, args)
                selected_tool = tools_by_name.get(name)

                if not selected_tool:
                    tool_messages.append(
                        ToolMessage(
                            tool_call_id=call["id"],
                            name=name,
                            content=f"Security Error: Tool '{name}' is not permitted for role '{user.role}'.",
                            status="error",
                        )
                    )
                    continue

                # Human-in-the-Loop Gate for high-risk write tools
                if name in HITL_PROTECTED_TOOLS:
                    if name == "remove_product":
                        desc = f"Confirm permanent deletion of product {args.get('sku')} from {user.store_id}?"
                    elif name == "remove_store_user":
                        desc = f"Confirm permanent removal of user '{args.get('username_or_id')}' from {user.store_id}?"
                    else:
                        desc = f"Confirm supplier reorder of {args.get('quantity')} units for {args.get('sku')} in {user.store_id}?"
                    decision = interrupt({"tool": name, "args": args, "description": desc})

                    if not isinstance(decision, dict) or not decision.get("approved"):
                        # Log cancellation via stdio audit MCP
                        await asyncio.to_thread(
                            _run_stdio_audit_sync,
                            "log_audit_event",
                            {
                                "store_id": user.store_id,
                                "user_id": user.user_id,
                                "role": user.role,
                                "action": "REORDER_REJECTED",
                                "details": f"Manager rejected reorder: {args}",
                            },
                        )
                        tool_messages.append(
                            ToolMessage(
                                tool_call_id=call["id"],
                                name=name,
                                content="Action cancelled: Manager rejected the reorder request.",
                            )
                        )
                        continue

                try:
                    result = await selected_tool.ainvoke(args)
                    # Automatically write an audit log when a manager approves a reorder
                    if name in HITL_PROTECTED_TOOLS:
                        await asyncio.to_thread(
                            _run_stdio_audit_sync,
                            "log_audit_event",
                            {
                                "store_id": user.store_id,
                                "user_id": user.user_id,
                                "role": user.role,
                                "action": "REORDER_APPROVED",
                                "details": str(result),
                            },
                        )
                    tool_messages.append(
                        ToolMessage(
                            tool_call_id=call["id"],
                            name=name,
                            content=str(result),
                        )
                    )
                except Exception as exc:
                    tool_messages.append(
                        ToolMessage(
                            tool_call_id=call["id"],
                            name=name,
                            content=f"Tool execution error: {exc}",
                            status="error",
                        )
                    )

            return {"messages": tool_messages}

        def should_continue(state: AgentState) -> str:
            last_msg = state["messages"][-1]
            if isinstance(last_msg, AIMessage) and last_msg.tool_calls:
                return "tools"
            return END

        builder = StateGraph(AgentState)
        builder.add_node("load_memory", load_memory_node)
        builder.add_node("agent", agent_node)
        builder.add_node("tools", tool_node)

        builder.add_edge(START, "load_memory")
        builder.add_edge("load_memory", "agent")
        builder.add_conditional_edges("agent", should_continue, {"tools": "tools", END: END})
        builder.add_edge("tools", "agent")

        graph = builder.compile(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": scoped_thread_id}}

        try:
           final_state = await graph.ainvoke(graph_input, config=config)
        except Exception:
           tracer.finish("error")
           raise

        snapshot = await graph.aget_state(config)
        if snapshot.next:
            pending_payload = None
            for task in snapshot.tasks:
                if getattr(task, "interrupts", None):
                    pending_payload = task.interrupts[0].value
                    break
            telemetry = tracer.finish("approval_required")
            return {
                "status": "approval_required",
                "reply": pending_payload.get("description", "Approval required before proceeding."),
                "pending_action": pending_payload,
                "telemetry": telemetry,
            }

        safe_reply = sanitize_agent_output(_clean_reply(final_state["messages"]), user)
        telemetry = tracer.finish("completed")
        return {
            "status": "completed",
            "reply": safe_reply,
            "pending_action": None,
            "telemetry": telemetry,
        }


async def run_storeops_agent(
    user: UserContext,
    raw_jwt: str,
    user_message: str,
    thread_id: str,
) -> dict[str, Any]:
    is_safe, block_reason = validate_user_input(user_message, user)
    if not is_safe:
        tracer = TurnTracer(user=user, user_message=user_message)
        telemetry = tracer.finish("guardrail_blocked")
        return {
            "status": "completed",
            "reply": block_reason,
            "pending_action": None,
            "telemetry": telemetry,
        }
    tracer = TurnTracer(user=user, user_message=user_message)
    return await _execute_graph(
        user=user,
        raw_jwt=raw_jwt,
        thread_id=thread_id,
        graph_input={
            "messages": [("user", user_message)],
            "long_term_memories": "",
        },
        tracer=tracer,
    )


async def resume_storeops_agent(
    user: UserContext,
    raw_jwt: str,
    thread_id: str,
    approved: bool,
) -> dict[str, Any]:
    tracer = TurnTracer(
        user=user,
        user_message=f"[HITL_RESUME] approved={approved}",
    )
    return await _execute_graph(
        user=user,
        raw_jwt=raw_jwt,
        thread_id=thread_id,
        graph_input=Command(resume={"approved": approved}),
        tracer=tracer,
    )