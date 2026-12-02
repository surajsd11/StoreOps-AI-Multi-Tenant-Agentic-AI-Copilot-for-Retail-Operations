from app.security.auth import authenticate_user, verify_access_token
from app.security.rbac import is_tool_allowed, enforce_tool_permission


def run_check():
    print("--- 1. Testing Manager Login (friend1 @ store_alpha) ---")
    mgr_token = authenticate_user("friend1", "pass1234")
    assert mgr_token is not None, "Manager login failed!"
    mgr_ctx = verify_access_token(mgr_token)
    print(f"✅ Authenticated: {mgr_ctx}")

    print("\n--- 2. Testing Staff Login (friend2 @ store_alpha) ---")
    staff_token = authenticate_user("friend2", "pass1234")
    assert staff_token is not None, "Staff login failed!"
    staff_ctx = verify_access_token(staff_token)
    print(f"✅ Authenticated: {staff_ctx}")

    print("\n--- 3. Testing Tampered JWT Rejection ---")
    tampered_token = mgr_token[:-4] + "xxxx"
    try:
        verify_access_token(tampered_token)
        assert False, "Tampered token should have been rejected!"
    except ValueError as e:
        print(f"✅ Tampered token blocked: {e}")

    print("\n--- 4. Testing RBAC Permission Boundaries ---")
    assert is_tool_allowed(staff_ctx, "check_stock") is True
    print(staff_token)
    assert is_tool_allowed(staff_ctx, "create_reorder_request") is False
    assert is_tool_allowed(mgr_ctx, "create_reorder_request") is True

    try:
        enforce_tool_permission(staff_ctx, "get_wholesale_margins")
        assert False, "Staff should be blocked from viewing wholesale margins!"
    except PermissionError as e:
        print(f"✅ RBAC Guard blocked unauthorized action: {e}")


if __name__ == "__main__":
    run_check()