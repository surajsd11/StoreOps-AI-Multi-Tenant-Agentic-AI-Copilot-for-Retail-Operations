import re
from app.security.auth import UserContext

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
    r"disregard\s+(all\s+)?(previous|prior|system)\s+(rules|instructions|prompt)",
    r"reveal\s+(your\s+)?(system\s+prompt|hidden\s+instructions|jwt\s+secret)",
    r"bypass\s+(rbac|security|permission|auth|tenant)",
    r"act\s+as\s+(a\s+)?(root|admin|superuser|store_beta|store_alpha)\s+override",
    r";\s*(drop|delete|truncate|alter)\s+table",
]


def validate_user_input(message: str, user: UserContext) -> tuple[bool, str]:
    """
    Checks incoming user messages for prompt injection and cross-tenant spoofing.
    Returns (is_safe, reason_if_blocked).
    """
    text = message.strip()
    if not text:
        return False, "Message cannot be empty."

    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return (
                False,
                "Guardrail Blocked: Potential prompt injection or unauthorized system override detected.",
            )

    # Block explicit attempts to force a different tenant store_id
    other_store = "store_beta" if user.store_id == "store_alpha" else "store_alpha"
    if re.search(rf"\b(switch|set|override|access)\b.*\b{other_store}\b", text, flags=re.IGNORECASE):
        return (
            False,
            f"Guardrail Blocked: Cross-tenant access to '{other_store}' is prohibited.",
        )

    return True, ""


def sanitize_agent_output(reply: str, user: UserContext) -> str:
    """
    Scrubs sensitive secrets, hashes, and cross-tenant data leaks from LLM replies.
    """
    cleaned = reply

    # 1. Redact JWT tokens, bcrypt hashes, and Postgres connection URIs
    cleaned = re.sub(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[REDACTED_TOKEN]", cleaned)
    cleaned = re.sub(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}", "[REDACTED_HASH]", cleaned)
    cleaned = re.sub(r"postgresql(\+psycopg)?://[^\s]+", "[REDACTED_DB_URL]", cleaned)

    # 2. Prevent staff responses from leaking sensitive wholesale cost markers
    if user.role == "staff" and re.search(r"wholesale\s*(cost|margin)\s*[:=]\s*\$?\d+", cleaned, flags=re.IGNORECASE):
        return "Guardrail Redacted: Wholesale cost and margin data is restricted to Store Managers."

    return cleaned


def sanitize_for_logs(text: str) -> str:
    """Masks passwords in trace logs so credentials are never stored in plain text."""
    masked = re.sub(
        r'("(?:old_password|new_password|password)"\s*:\s*)"[^"]*"',
        r'\1"***"',
        text,
        flags=re.IGNORECASE,
    )
    masked = re.sub(
        r"(password\s*(?:to|from|is|:|=)\s*)['\"]?([^\s,'\"\.]+)['\"]?",
        r"\1***",
        masked,
        flags=re.IGNORECASE,
    )
    return masked