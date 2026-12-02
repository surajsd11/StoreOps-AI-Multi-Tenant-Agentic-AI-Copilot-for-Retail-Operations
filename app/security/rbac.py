from app.security.auth import UserContext

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "staff": {
        "check_stock",
        "search_policies",
        "log_audit_event",
        "change_my_password",
    },
    "manager": {
        "check_stock",
        "search_policies",
        "log_audit_event",
        "change_my_password",
        "get_wholesale_margins",
        "create_reorder_request",
        "add_product",
        "remove_product",
        "list_store_users",
        "add_store_user",
        "remove_store_user",
    },
}

def is_tool_allowed(user: UserContext, tool_name: str) -> bool:
    base_tool_name = tool_name.split("__")[-1]
    allowed_tools = ROLE_PERMISSIONS.get(user.role, set())
    return base_tool_name in allowed_tools


def enforce_tool_permission(user: UserContext, tool_name: str) -> None:
    if not is_tool_allowed(user, tool_name):
        raise PermissionError(
            f"Access Denied: Role '{user.role}' (user '{user.username}') "
            f"is not authorized to execute '{tool_name}'."
        )