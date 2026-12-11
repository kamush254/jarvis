"""The executor: the one path every action must go through.

    validate -> folder guard -> permission -> audit "started" -> run -> audit result

Nothing the AI says can skip a step. Every attempt, including refused ones,
leaves a line in the audit log.

Never run this file directly (python -m core.executor): Python would load it
twice and the tools would raise a ToolError this copy doesn't recognise.
To try a tool by hand use:  python -m core.run_tool TOOL name=value
"""

import time
from dataclasses import dataclass, field
from typing import Callable

from security.allowed_paths import check as default_check_path
from security.audit_log import AuditLog
from security.permissions import Risk, authorize as default_authorize
from tools.registry import REGISTRY


class ToolError(Exception):
    """A tool raises this for an expected failure, with a message fit for the user."""


@dataclass
class Context:
    request: str                      # what the user originally asked for
    status: Callable[[str], None]     # call status("Working...") to update the display


@dataclass
class Outcome:
    status: str          # done | invalid | blocked | declined | failed
    message: str         # what to tell the user
    tool: str = ""
    args: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)   # for feeding back to the AI so it can retry
    seconds: float = 0.0
    logged: bool = True  # False if the audit log couldn't be written

    @property
    def ok(self):
        return self.status == "done"


def _safe_status(status):
    def say(message):
        if status is None:
            return
        try:
            status(message)
        except Exception:
            pass          # a broken display must never stop an action
    return say


class Executor:
    def __init__(self, registry=None, check_path=None, authorize=None, log=None):
        self.registry = registry if registry is not None else REGISTRY
        self.check_path = check_path if check_path is not None else default_check_path
        self.authorize = authorize if authorize is not None else default_authorize
        self.log = log if log is not None else AuditLog()

    # ------------------------------------------------------------ the pipeline
    def run(self, call, request="", ask=input, status=None):
        """Run what the AI proposed, if and only if every check passes."""
        began = time.time()
        say = _safe_status(status)

        result = self.registry.validate_call(call)
        if not result.ok:
            name = call.get("tool") if isinstance(call, dict) else None
            risk = result.tool.risk if result.tool else "unknown"
            raw_args = call.get("args") if isinstance(call, dict) else None
            outcome = Outcome("invalid", "I couldn't use that tool call: " + result.error_text(),
                              tool=str(name), errors=list(result.errors))
            return self._finish(outcome, request, raw_args, risk, began, False, "invalid call")

        tool = result.tool
        args = dict(result.args)

        refusal = self._guard_paths(tool, args)
        if refusal:
            outcome = Outcome("blocked", refusal, tool=tool.name, args=args)
            return self._finish(outcome, request, args, tool.risk, began, False, refusal)

        description = tool.summary(args)
        try:
            allowed, reason = self.authorize(tool.risk, description, ask)
        except Exception:
            allowed, reason = False, "blocked: the permission check failed"
        if not allowed:
            declined = reason.startswith("declined")
            message = (f"Okay, I won't do that ({description})." if declined
                       else f"Your settings don't allow that ({description}).")
            outcome = Outcome("declined" if declined else "blocked", message,
                              tool=tool.name, args=args)
            return self._finish(outcome, request, args, tool.risk, began, False, reason)

        # The user may have taken a while to answer: look at the paths again.
        refusal = self._guard_paths(tool, args)
        if refusal:
            outcome = Outcome("blocked", refusal, tool=tool.name, args=args)
            return self._finish(outcome, request, args, tool.risk, began, False, refusal)

        if tool.risk is not Risk.LOW:
            wrote = self._record(request, tool.name, args, tool.risk, True, reason,
                                 "started", description, None)
            if not wrote:
                outcome = Outcome(
                    "blocked",
                    "I won't do that because I can't write to the audit log, "
                    "and actions like this must always be recorded.",
                    tool=tool.name, args=args)
                return self._finish(outcome, request, args, tool.risk, began, False,
                                    "audit log unavailable")

        detail = None
        try:
            message = tool.function(args, Context(request, say))
            if not isinstance(message, str) or not message.strip():
                detail = f"returned {type(message).__name__}, not a description"
                outcome = Outcome(
                    "failed",
                    f"{tool.name} finished but didn't confirm what it did, "
                    "so I can't say it worked.", tool=tool.name, args=args)
            else:
                outcome = Outcome("done", message.strip(), tool=tool.name, args=args)
        except ToolError as error:
            detail = str(error).strip() or f"{tool.name} couldn't do that."
            outcome = Outcome("failed", detail, tool=tool.name, args=args)
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"
            outcome = Outcome("failed", f"{tool.name} failed unexpectedly "
                              f"({type(error).__name__}).", tool=tool.name, args=args)
        return self._finish(outcome, request, args, tool.risk, began, True, reason, detail)

    # ------------------------------------------------------------ helpers
    def _guard_paths(self, tool, args):
        """Check every path argument and swap in its resolved form.

        Returns a refusal message, or None if every path is allowed.
        Anything that isn't plainly low risk may not target an approved folder itself.
        """
        for name in tool.path_args:
            if name not in args:
                continue
            try:
                allowed, resolved, reason = self.check_path(
                    args[name], allow_root=tool.risk is Risk.LOW)
            except Exception:
                allowed, resolved, reason = False, "", "I couldn't check that path safely."
            if not allowed:
                shown = str(args[name])
                shown = shown if len(shown) <= 80 else shown[:77] + "..."
                return f"I can't use '{shown}' for {tool.name}. {reason}"
            args[name] = resolved
        return None

    def _record(self, request, tool, args, risk, allowed, reason, outcome, result, seconds=None):
        try:
            return bool(self.log.record(request, tool, args, risk, allowed, reason,
                                        outcome, result, seconds))
        except Exception:
            return False

    def _finish(self, outcome, request, args, risk, began, allowed, reason, detail=None):
        outcome.seconds = time.time() - began
        outcome.logged = self._record(
            request, outcome.tool, args, risk, allowed, reason, outcome.status,
            detail if detail is not None else outcome.message, outcome.seconds)
        return outcome