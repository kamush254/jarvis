"""Shows which Python files changed since you last said "everything works".

    python integrity.py --save        remember the current files as known-good
    python integrity.py               list files changed, new or missing since then
    python integrity.py --hash FILE   print one file's fingerprint

Line endings and blank lines at the end of a file are ignored, so Windows
versus Unix formatting never counts as a change.
"""

import hashlib
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(ROOT, "data", "known_good.json")
SKIP_DIRS = {"__pycache__", "backup", ".git", ".venv", "venv", "node_modules", "data"}


def fingerprint(path):
    with open(path, "rb") as f:
        data = f.read()
    data = data.replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
    return hashlib.sha256(data).hexdigest()


def scan():
    found = {}
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            if name.endswith(".py"):
                full = os.path.join(folder, name)
                relative = os.path.relpath(full, ROOT).replace("\\", "/")
                try:
                    found[relative] = fingerprint(full)
                except OSError:
                    found[relative] = "unreadable"
    return found


def save():
    files = scan()
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    record = {"saved": datetime.now().isoformat(timespec="seconds"), "files": files}
    with open(STORE, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2, sort_keys=True)
    print(f"Saved the current state of {len(files)} Python files as known-good.")
    return 0


def verify():
    try:
        with open(STORE, encoding="utf-8") as f:
            record = json.load(f)
        known = record["files"]
        when = str(record.get("saved", "unknown time"))
        if not isinstance(known, dict):
            raise ValueError("bad record")
    except (OSError, ValueError, KeyError, TypeError):
        print("There is no known-good record yet, or it is damaged.")
        print("Run your tests, then:  python integrity.py --save")
        return 1

    now = scan()
    changed = sorted(n for n in now if n in known and now[n] != known[n])
    new = sorted(n for n in now if n not in known)
    missing = sorted(n for n in known if n not in now)

    print(f"Compared with the known-good state saved {when}:")
    for name in changed:
        print(f"  CHANGED  {name}")
    for name in new:
        print(f"  NEW      {name}")
    for name in missing:
        print(f"  MISSING  {name}")
    if not (changed or new or missing):
        print(f"  All {len(now)} files match.")
        return 0
    print("\nPaste any CHANGED or NEW file you want me to build on, and re-run your tests first.")
    return 1


def main(args):
    if not args:
        return verify()
    if args == ["--save"]:
        return save()
    if len(args) == 2 and args[0] == "--hash":
        try:
            print(fingerprint(args[1]))
            return 0
        except OSError as error:
            print(f"Can't read that file: {error}")
            return 1
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))