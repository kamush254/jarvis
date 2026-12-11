"""Tool registry and argument validation.

A tool is something Jarvis is allowed to do. Each one declares its name,
description, risk level, an exact schema for its arguments, and the function
to run. The AI proposes {"tool": ..., "args": {...}}. Nothing runs until the
proposal passes validate_call(). The risk level always comes from the tool,
never from the AI.

    python -m tools.test_registry   run the self-test
"""

import copy
import math
import re
import importlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

try:
    Risk = getattr(importlib.import_module("security.permissions"), "Risk")
except (ImportError, AttributeError):
    class Risk(str, Enum):
        """Fallback used only when the security module is unavailable."""
        low = "low"
        medium = "medium"
        high = "high"

        # Accept the conventional uppercase names as well.
        LOW = "low"
        MEDIUM = "medium"
        HIGH = "high"

        def __str__(self):
            return self.value

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
ARG_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
TYPES = ("string", "path", "integer", "number", "boolean", "string_list")
RULE_KEYS = {"type", "required", "default", "description", "max_length", "min", "max",
             "choices", "allow_newlines", "allow_empty", "strip", "max_items"}
CALL_KEYS = {"tool", "args", "plan"}
DEFAULT_MAX_LENGTH = {"string": 500, "path": 1000}
DEFAULT_LIMIT = 10 ** 12
DEFAULT_MAX_ITEMS = 50
MAX_ERRORS = 5


# ---------------------------------------------------------------- helpers
def _short(value, limit=40):
    try:
        text = repr(value)
    except Exception:
        return "<unprintable>"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _display(value, limit=60, preserve_tail=False):
    """A value as a person would read it (paths keep their single backslashes)."""
    if isinstance(value, str):
        text = " ".join(value.split())
        if len(text) <= limit - 2:
            shown = text
        elif preserve_tail:
            shown = "..." + text[-(limit - 3):]
        else:
            shown = text[: limit - 5] + "..."
        return f"'{shown}'"
    return _short(value, limit)


def _kind(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, int):
        return "a whole number"
    if isinstance(value, float):
        return "a decimal number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


# ---------------------------------------------------------------- one value
def _check_text(label, rules, value, kind):
    if not isinstance(value, str):
        return False, None, f"'{label}' must be text (got {_kind(value)})."
    text = value.strip() if rules.get("strip", True) else value
    if not text.strip() and not rules.get("allow_empty", False):
        return False, None, f"'{label}' must not be empty."
    limit = rules.get("max_length", DEFAULT_MAX_LENGTH[kind])
    if len(text) > limit:
        return False, None, f"'{label}' is too long ({len(text)} characters; the limit is {limit})."
    newlines_ok = rules.get("allow_newlines", False) and kind == "string"
    for char in text:
        code = ord(char)
        if (code < 32 or code == 127) and not (newlines_ok and char in "\n\r\t"):
            return False, None, f"'{label}' contains a control character."
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False, None, f"'{label}' contains invalid characters."
    choices = rules.get("choices")
    if choices is not None and text not in choices:
        return False, None, f"'{label}' must be one of: {', '.join(choices)}."
    return True, text, None


def _check_number(label, rules, value, whole):
    allowed = int if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, allowed):
        want = "a whole number" if whole else "a number"
        return False, None, f"'{label}' must be {want} (got {_kind(value)})."
    if isinstance(value, float) and not math.isfinite(value):
        return False, None, f"'{label}' must be a finite number."
    low = rules.get("min", -DEFAULT_LIMIT)
    high = rules.get("max", DEFAULT_LIMIT)
    if value < low or value > high:
        return False, None, f"'{label}' must be between {low} and {high}."
    return True, value, None


def _check_value(label, rules, value):
    """Returns (ok, cleaned_value, error_message)."""
    kind = rules["type"]
    if kind in ("string", "path"):
        return _check_text(label, rules, value, kind)
    if kind == "integer":
        return _check_number(label, rules, value, True)
    if kind == "number":
        return _check_number(label, rules, value, False)
    if kind == "boolean":
        if isinstance(value, bool):
            return True, value, None
        return False, None, f"'{label}' must be true or false (got {_kind(value)})."
    # string_list
    if not isinstance(value, list):
        return False, None, f"'{label}' must be a list of text (got {_kind(value)})."
    limit = rules.get("max_items", DEFAULT_MAX_ITEMS)
    if len(value) > limit:
        return False, None, f"'{label}' has too many items ({len(value)}; the limit is {limit})."
    if not value and not rules.get("allow_empty", False):
        return False, None, f"'{label}' must not be empty."
    item_rules = {k: v for k, v in rules.items()
                  if k in ("max_length", "choices", "strip", "allow_newlines")}
    cleaned = []
    for number, item in enumerate(value, 1):
        ok, text, error = _check_text(f"{label}[{number}]", item_rules, item, "string")
        if not ok:
            return False, None, error
        cleaned.append(text)
    return True, cleaned, None


def validate_args(spec, args):
    """Check a dictionary of arguments against a tool's schema.

    Returns (ok, cleaned_args, errors). Never raises. cleaned_args is {} unless ok.
    """
    if not isinstance(args, dict):
        return False, {}, ["'args' must be an object like {\"name\": \"value\"}."]
    errors = []
    cleaned = {}
    for key in args:
        if not isinstance(key, str) or key not in spec:
            allowed = ", ".join(spec) or "none"
            errors.append(f"Unknown argument {_short(key)}. Allowed: {allowed}.")
    for name, rules in spec.items():
        required = rules.get("required", True) and "default" not in rules
        value = args.get(name)
        if name in args and not (value is None and not required):
            ok, clean, error = _check_value(name, rules, value)
            if ok:
                cleaned[name] = clean
            else:
                errors.append(error)
        elif "default" in rules:
            cleaned[name] = copy.deepcopy(rules["default"])
        elif required:
            errors.append(f"Missing required argument '{name}'.")
    if len(errors) > MAX_ERRORS:
        errors = errors[:MAX_ERRORS] + [f"...and {len(errors) - MAX_ERRORS} more problems."]
    return (not errors), (cleaned if not errors else {}), errors


def _check_spec(name, rules):
    """Reject a badly written schema when the tool is registered (a programmer error)."""
    if not isinstance(name, str) or not ARG_PATTERN.match(name):
        raise ValueError(f"Bad argument name {_short(name)}.")
    if not isinstance(rules, dict):
        raise ValueError(f"The rules for '{name}' must be a dictionary.")
    unknown = set(rules) - RULE_KEYS
    if unknown:
        raise ValueError(f"Argument '{name}' has unknown rule(s): {sorted(unknown)}.")
    kind = rules.get("type")
    if kind not in TYPES:
        raise ValueError(f"Argument '{name}' needs a type: {', '.join(TYPES)}.")
    if "choices" in rules:
        choices = rules["choices"]
        if kind not in ("string", "string_list") or not isinstance(choices, (list, tuple)) \
                or not choices or not all(isinstance(c, str) and c for c in choices):
            raise ValueError(f"Argument '{name}' has invalid choices.")
    for key in ("max_length", "max_items"):
        if key in rules and (isinstance(rules[key], bool) or not isinstance(rules[key], int)
                             or rules[key] < 1):
            raise ValueError(f"Argument '{name}': {key} must be a positive whole number.")
    for key in ("min", "max"):
        if key in rules and (isinstance(rules[key], bool)
                             or not isinstance(rules[key], (int, float))):
            raise ValueError(f"Argument '{name}': {key} must be a number.")
    if "min" in rules and "max" in rules and rules["min"] > rules["max"]:
        raise ValueError(f"Argument '{name}': min is larger than max.")
    if "default" in rules:
        ok, _, error = _check_value(name, rules, rules["default"])
        if not ok:
            raise ValueError(f"The default for '{name}' is invalid: {error}")


# ---------------------------------------------------------------- tools
@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk: Risk
    function: Callable
    args: dict
    describe: Optional[Callable] = None

    @property
    def path_args(self):
        """Names of every file-path argument. The executor must check each one."""
        return tuple(n for n, r in self.args.items() if r["type"] == "path")

    def summary(self, args):
        """One line saying what this call would do (for confirmations and the log)."""
        try:
            if self.describe:
                return str(self.describe(args))
        except Exception:
            pass
        shown = ", ".join(
            f"{k}={_display(v, preserve_tail=self.args.get(k, {}).get('type') == 'path')}"
            for k, v in args.items()
        )
        return f"{self.name}({shown})"


@dataclass
class CallResult:
    ok: bool
    tool: Optional[Tool] = None
    args: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)

    def error_text(self):
        return " ".join(self.errors)


class Registry:
    def __init__(self):
        self._tools = {}

    def __len__(self):
        return len(self._tools)

    def __contains__(self, name):
        return name in self._tools

    def names(self):
        return list(self._tools)

    def get(self, name):
        return self._tools.get(name) if isinstance(name, str) else None

    def register(self, name, description, risk, function, args=None, describe=None):
        if not isinstance(name, str) or not NAME_PATTERN.match(name):
            raise ValueError(f"Bad tool name {_short(name)}: use lowercase letters, digits and _.")
        if name in self._tools:
            raise ValueError(f"A tool named '{name}' is already registered.")
        if not isinstance(description, str) or not description.strip() or len(description) > 300:
            raise ValueError(f"Tool '{name}' needs a description of 1 to 300 characters.")
        try:
            level = risk if isinstance(risk, Risk) else Risk(str(risk).strip().lower())
        except ValueError:
            raise ValueError(f"Tool '{name}' needs a risk of low, medium or high.") from None
        if not callable(function):
            raise ValueError(f"Tool '{name}' needs a function that can be called.")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise ValueError(f"Tool '{name}': args must be a dictionary.")
        spec = copy.deepcopy(args)
        for arg_name, rules in spec.items():
            _check_spec(arg_name, rules)
        if describe is not None and not callable(describe):
            raise ValueError(f"Tool '{name}': describe must be a function.")
        tool = Tool(name, description.strip(), level, function, spec, describe)
        self._tools[name] = tool
        return tool

    def validate_call(self, call):
        """Check what the AI proposed. Never raises, never runs anything."""
        if not isinstance(call, dict):
            return CallResult(False, errors=[
                "The request must be a JSON object with 'tool' and 'args'."])

        errors = []
        extra = [k for k in call if k not in CALL_KEYS]
        if extra:
            shown = ", ".join(_short(k) for k in extra[:3])
            errors.append(f"Unexpected field(s): {shown}. Only 'tool', 'args' and 'plan' are allowed.")

        name = call.get("tool")
        if not isinstance(name, str) or not name:
            errors.append("Missing 'tool' (the name of the tool to use).")
            return CallResult(False, errors=errors)
        tool = self._tools.get(name)
        if tool is None:
            available = ", ".join(self._tools) or "none"
            errors.append(f"Unknown tool {_short(name)}. Available: {available}.")
            return CallResult(False, errors=errors)

        args = call.get("args")
        ok, cleaned, arg_errors = validate_args(tool.args, {} if args is None else args)
        errors += arg_errors

        plan = call.get("plan")
        if plan is None:
            plan = {}
        elif not isinstance(plan, dict):
            errors.append("'plan' must be an object.")
            plan = {}

        if errors:
            return CallResult(False, tool=tool, errors=errors)
        return CallResult(True, tool=tool, args=cleaned, plan=plan)

    def describe_for_model(self):
        """A compact list of tools for the AI's prompt."""
        words = {"string": "text", "path": "file path", "integer": "whole number",
                 "number": "number", "boolean": "true/false", "string_list": "list of text"}
        lines = []
        for tool in self._tools.values():
            parts = []
            for name, rules in tool.args.items():
                optional = "default" in rules or not rules.get("required", True)
                note = f"{words[rules['type']]}, {'optional' if optional else 'required'}"
                if "choices" in rules:
                    note += ", one of: " + ", ".join(rules["choices"])
                parts.append(f"{name} ({note})")
            lines.append(f"- {tool.name}: {tool.description} Args: {', '.join(parts) or 'none'}")
        return "\n".join(lines)


REGISTRY = Registry()


def tool(name, description, risk, args=None, describe=None, registry=None):
    """Decorator: register a function as a tool."""
    def wrap(function):
        target = registry if registry is not None else REGISTRY
        target.register(name, description, risk, function, args, describe)
        return function
    return wrap