"""Try a tool by hand:   python -m core.run_tool TOOL name=value ...

It goes through the same executor the assistant uses, including the audit
log, so a manual test leaves a real entry.
"""

import sys

import tools.desktop  # noqa: F401  (registers the built-in tools)
from core.executor import Executor
from tools.registry import REGISTRY


def main(argv):
    if not argv:
        print("Usage: python -m core.run_tool TOOL name=value ...")
        print("Tools:", ", ".join(REGISTRY.names()) or "none")
        return 1
    args = {}
    for item in argv[1:]:
        key, separator, value = item.partition("=")
        if separator:
            args[key] = value
        else:
            print(f"Ignoring '{item}' (use name=value).")
    outcome = Executor().run({"tool": argv[0], "args": args},
                             request="manual test: " + " ".join(argv))
    print(f"{outcome.status.upper()}: {outcome.message}")
    if not outcome.logged:
        print("(Warning: this could not be written to the audit log.)")
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))