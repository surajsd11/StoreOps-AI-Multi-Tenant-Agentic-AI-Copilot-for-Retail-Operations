from app.rag.store import ingest_store_policies, search_store_policies
from app.security.auth import authenticate_user, verify_access_token


def run_check():
    print("--- 1. Ingesting Multi-Tenant Policies into pgvector ---")
    count = ingest_store_policies()
    print(f"✅ Embedded and stored {count} policy chunks in PostgreSQL.")

    alpha_staff = verify_access_token(authenticate_user("friend2", "pass1234"))
    beta_staff = verify_access_token(authenticate_user("friend7", "pass1234"))

    print("\n--- 2. Querying as Store Alpha Staff (friend2) ---")
    alpha_res = search_store_policies(alpha_staff, "What is the return window and restocking fee?")
    print(alpha_res)
    assert "METRO ELECTRONICS" in alpha_res or "15% restocking fee" in alpha_res
    assert "GREENLEAF GROCERS" not in alpha_res, "Tenant leak detected!"
    print("✅ Store Alpha retrieved ONLY Metro Electronics policies.")

    print("\n--- 3. Querying as Store Beta Staff (friend7) ---")
    beta_res = search_store_policies(beta_staff, "What is the return window and restocking fee?")
    print(beta_res)
    assert "GREENLEAF GROCERS" in beta_res or "never charges restocking fees" in beta_res
    assert "METRO ELECTRONICS" not in beta_res, "Tenant leak detected!"
    print("✅ Store Beta retrieved ONLY GreenLeaf Grocers policies.")


if __name__ == "__main__":
    run_check()
    