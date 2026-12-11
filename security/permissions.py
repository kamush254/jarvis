"""Risk levels and confirmation policy for tool execution."""

from enum import Enum

from config import settings


class Risk(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    low = "low"
    medium = "medium"
    high = "high"

    def __str__(self):
        return self.value


def authorize(risk, description, ask=input):
    """Return whether a tool may run and why it was allowed or refused."""
    try:
        level = risk if isinstance(risk, Risk) else Risk(str(risk).strip().lower())
    except ValueError:
        return False, "blocked: unknown risk level"

    policy = settings.get(f"permissions.{level.value}", "deny")
    if not isinstance(policy, str):
        return False, "blocked: invalid permission setting"
    policy = policy.strip().lower()

    if policy == "deny":
        return False, "blocked by permission settings"
    if policy not in ("allow", "confirm"):
        return False, "blocked: invalid permission setting"
    if level is Risk.LOW:
        return True, "allowed by permission settings"
    if level is Risk.MEDIUM and policy == "allow":
        return True, "allowed by permission settings"

    risk_label = " HIGH RISK" if level is Risk.HIGH else ""
    answer_text = "yes" if level is Risk.HIGH else "y"
    prompt = f"{risk_label} Allow {description}? Type '{answer_text}' to confirm: "
    try:
        answer = ask(prompt)
    except Exception:
        return False, "declined: confirmation was unavailable"

    if isinstance(answer, str):
        normalized = answer.strip().lower()
        accepted = normalized == "yes" if level is Risk.HIGH else normalized in ("y", "yes")
    else:
        accepted = False

    if accepted:
        return True, "confirmed by user"
    return False, "declined by user"
