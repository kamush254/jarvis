from enum import Enum

from config import settings


class Risk(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Decision(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


def _risk(value):
    """Turn anything into a Risk. Anything unrecognised is treated as HIGH."""
    if isinstance(value, Risk):
        return value
    try:
        return Risk(str(value).strip().lower())
    except ValueError:
        return Risk.HIGH


def decide(risk):
    """What the policy says about an action of this risk level."""
    risk = _risk(risk)
    wanted = str(settings.get(f"permissions.{risk.value}", "confirm")).strip().lower()
    if wanted not in {d.value for d in Decision}:
        wanted = Decision.CONFIRM.value        # garbled policy -> ask
    if risk is Risk.HIGH and wanted == Decision.ALLOW.value:
        wanted = Decision.CONFIRM.value        # high risk can never run silently
    return Decision(wanted)


def _ask(question, ask):
    try:
        return str(ask(question)).strip().lower()
    except (Exception, KeyboardInterrupt):
        return ""                              # no answer counts as "no"


def confirm(description, risk, ask=input):
    """Ask the user. Anything except a clear yes is a no."""
    if _risk(risk) is Risk.HIGH:
        answer = _ask(
            f"\n[HIGH RISK] {description}\n"
            "Type 'yes' in full to allow, anything else cancels: ",
            ask,
        )
        return answer == "yes"
    answer = _ask(f"\n[confirm] {description}\nAllow? (y/n): ", ask)
    return answer in ("y", "yes")


def authorize(risk, description, ask=input):
    """Return (allowed, reason). The reason is written for the audit log."""
    risk = _risk(risk)
    decision = decide(risk)
    if decision is Decision.ALLOW:
        return True, f"allowed by policy ({risk.value} risk)"
    if decision is Decision.DENY:
        return False, f"blocked by policy ({risk.value} risk)"
    if confirm(description, risk, ask):
        return True, f"confirmed by user ({risk.value} risk)"
    return False, f"declined by user ({risk.value} risk)"


if __name__ == "__main__":
    import os

    results = []

    def check(name, ok):
        results.append(ok)
        print(("  PASS" if ok else "  FAIL"), "-", name)

    def never_asked(question):
        raise AssertionError("the user should not have been asked")

    def says(text):
        return lambda question: text

    def eof(question):
        raise EOFError

    def interrupt(question):
        raise KeyboardInterrupt

    def broken(question):
        raise RuntimeError("the interface crashed")

    real_get = settings.get
    settings_file = settings.SETTINGS_FILE
    before = os.path.getmtime(settings_file) if os.path.exists(settings_file) else None

    def policy(**values):
        table = {f"permissions.{key}": value for key, value in values.items()}
        settings.get = lambda path, default=None: table.get(path, default)

    print("PART 1: your real settings")
    for level, expected in (("low", Decision.ALLOW), ("medium", Decision.CONFIRM),
                            ("high", Decision.CONFIRM)):
        check(f"{level} -> {decide(level).value} (expected {expected.value})",
              decide(level) is expected)

    try:
        print("\nPART 2: the policy can't be weakened for high risk")
        policy(low="allow", medium="confirm", high="allow")
        check("high set to 'allow' still needs confirmation",
              decide("high") is Decision.CONFIRM)
        policy(low="allow", medium="allow", high="confirm")
        check("medium can be set to allow", decide("medium") is Decision.ALLOW)
        policy(low="maybe", medium="", high=None)
        check("garbled values fall back to confirm",
              all(decide(r) is Decision.CONFIRM for r in ("low", "medium", "high")))
        policy()
        check("missing settings fall back to confirm",
              all(decide(r) is Decision.CONFIRM for r in ("low", "medium", "high")))
        policy(low="deny", medium="deny", high="deny")
        check("deny is honoured", all(decide(r) is Decision.DENY for r in ("low", "medium", "high")))
        check("unknown risk levels follow the HIGH policy",
              all(decide(v) is Decision.DENY for v in ("critical", None, 5, "")))
        policy(low="allow", medium="allow", high="confirm")
        check("unknown risk is never allowed silently",
              all(decide(v) is Decision.CONFIRM for v in ("critical", None, 5, "")))

        print("\nPART 3: authorize()")
        policy(low="allow", medium="confirm", high="confirm")
        ok, why = authorize("low", "open notepad", never_asked)
        check(f"low risk runs without asking ({why})", ok and "policy" in why)

        for text, expected in (("y", True), ("YES", True), (" yes ", True), ("n", False),
                               ("", False), ("maybe", False), ("yes please", False)):
            ok, why = authorize("medium", "save a copy", says(text))
            check(f"medium, user typed {text!r} -> {ok}", ok is expected)
        for label, fn in (("end of input", eof), ("Ctrl+C", interrupt), ("a crashing interface", broken)):
            ok, why = authorize("medium", "save a copy", fn)
            check(f"medium, {label} counts as no", ok is False)

        for text, expected in (("y", False), ("yes", True), ("YES", True), ("  yes  ", True),
                               ("yes please", False), ("yeah", False), ("", False)):
            ok, why = authorize("high", "delete a folder", says(text))
            check(f"high, user typed {text!r} -> {ok}", ok is expected)
        ok, _ = authorize("high", "delete a folder", broken)
        check("high, a crashing interface counts as no", ok is False)

        policy(low="allow", medium="deny", high="confirm")
        ok, why = authorize("medium", "rename a file", never_asked)
        check(f"denied by policy without asking ({why})", ok is False and "blocked by policy" in why)

        policy(low="allow", medium="confirm", high="confirm")
        ok, why = authorize("medium", "save a copy", says("y"))
        check(f"reason for a yes: {why}", why == "confirmed by user (medium risk)")
        ok, why = authorize("medium", "save a copy", says("n"))
        check(f"reason for a no: {why}", why == "declined by user (medium risk)")

        seen = []
        authorize("high", "delete the folder C:\\old", lambda q: seen.append(q) or "no")
        check("the question shows what is about to happen and says HIGH RISK",
              "delete the folder C:\\old" in seen[0] and "HIGH RISK" in seen[0])
    finally:
        settings.get = real_get

    print("\nPART 4: housekeeping")
    check("settings.get was restored", settings.get is real_get)
    after = os.path.getmtime(settings_file) if os.path.exists(settings_file) else None
    check("your settings.json was not touched by these tests", before == after)

    print(f"\n{sum(results)} of {len(results)} checks passed")