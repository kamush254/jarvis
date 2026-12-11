"""Append-only JSON Lines audit log for tool execution attempts."""

import json
import os
import sys
from argparse import ArgumentParser
from collections import deque
from datetime import datetime, timezone

from config import settings


class AuditLog:
    def __init__(self, path=None):
        self.path = path or os.path.join(settings.DATA_DIR, "audit.jsonl")

    def record(self, request, tool, args, risk, allowed, reason, outcome, result, seconds=None):
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request": request,
            "tool": tool,
            "args": args,
            "risk": getattr(risk, "value", risk),
            "allowed": bool(allowed),
            "reason": reason,
            "outcome": outcome,
            "result": result,
            "seconds": seconds,
        }
        try:
            folder = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(folder, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as file:
                file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            return False
        return True

    def read_recent(self, limit=10):
        if (limit is not None and limit <= 0) or not os.path.exists(self.path):
            return []
        entries = deque(maxlen=limit)
        with open(self.path, encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    entries.append(json.loads(line))
        return list(entries)


def main(argv=None):
    parser = ArgumentParser(description="Inspect Jarvis tool audit entries.")
    parser.add_argument("--show", action="store_true", help="show every recorded attempt")
    args = parser.parse_args(argv)
    if not args.show:
        parser.print_help()
        return 0

    entries = AuditLog().read_recent(limit=None)
    if not entries:
        print("No audit entries found.")
        return 0

    print(f"Audit log: {len(entries)} attempt(s)")
    for number, entry in enumerate(entries, 1):
        outcome = str(entry.get("outcome", "unknown")).upper()
        decision = "allowed" if entry.get("allowed") is True else "refused"
        print(f"{number}. {entry.get('timestamp', 'unknown')} | {outcome} | "
              f"{decision} | {entry.get('tool', 'unknown')}")
        print(f"   request: {entry.get('request', '')}")
        print(f"   args: {json.dumps(entry.get('args', {}), ensure_ascii=False)}")
        print(f"   reason: {entry.get('reason', '')}")
        print(f"   result: {entry.get('result', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
