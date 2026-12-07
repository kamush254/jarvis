import json
import os
import sys
import threading
from datetime import datetime

from config import settings

MAX_TEXT = 200          # longest piece of text kept per field
MAX_ITEMS = 20          # most items kept from a list or dictionary
DEFAULT_MAX_BYTES = 1_000_000
SENSITIVE = ("password", "passwd", "secret", "token", "api_key", "apikey", "passphrase")


def _clean(value, depth=0):
    """Make a value safe and short enough to store in the log."""
    if isinstance(value, str):
        if len(value) > MAX_TEXT:
            return value[:MAX_TEXT] + f"...(+{len(value) - MAX_TEXT} chars)"
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 3:
        return "..."
    if isinstance(value, dict):
        cleaned = {}
        for key, item in list(value.items())[:MAX_ITEMS]:
            name = str(key)
            if any(word in name.lower() for word in SENSITIVE):
                cleaned[name] = "[hidden]"
            else:
                cleaned[name] = _clean(item, depth + 1)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        return [_clean(item, depth + 1) for item in list(value)[:MAX_ITEMS]]
    return _clean(str(value), depth)


class AuditLog:
    def __init__(self, path=None, max_bytes=DEFAULT_MAX_BYTES):
        self.path = path or os.path.join(settings.DATA_DIR, "audit.jsonl")
        self.max_bytes = max_bytes
        self.last_error = ""
        self._lock = threading.Lock()

    def record(self, request, tool, args=None, risk="low", allowed=True,
               reason="", outcome="ok", result="", seconds=None):
        """Write one entry. Returns True on success, False if it couldn't be written."""
        try:
            entry = {
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "request": _clean(request),
                "tool": str(tool),
                "args": _clean(args or {}),
                "risk": str(getattr(risk, "value", risk)),
                "allowed": bool(allowed),
                "reason": _clean(reason),
                "outcome": str(outcome),
                "result": _clean(result),
                "seconds": round(seconds, 2) if isinstance(seconds, (int, float)) else None,
            }
            line = json.dumps(entry, ensure_ascii=False, default=str)
            with self._lock:
                folder = os.path.dirname(self.path)
                if folder:
                    os.makedirs(folder, exist_ok=True)
                self._rotate_if_needed()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            self.last_error = ""
            return True
        except Exception as error:
            self.last_error = f"{type(error).__name__}: {error}"
            return False

    def _rotate_if_needed(self):
        try:
            if os.path.getsize(self.path) >= self.max_bytes:
                os.replace(self.path, self.path + ".1")
        except OSError:
            pass  # a failed rotation must never stop logging

    def _read_file(self, path):
        entries = []
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except ValueError:
                        continue  # damaged line: skip it
                    if isinstance(data, dict):
                        entries.append(data)
        except OSError:
            pass
        return entries

    def read_recent(self, count=20):
        """Newest `count` entries, oldest first."""
        entries = self._read_file(self.path + ".1") + self._read_file(self.path)
        return entries[-count:] if count > 0 else []


def format_entry(entry):
    """One readable line for display."""
    verdict = "allowed" if entry.get("allowed") else "refused"
    seconds = entry.get("seconds")
    took = f" {seconds:.1f}s" if isinstance(seconds, (int, float)) else ""
    when = str(entry.get("time", ""))[:19].replace("T", " ")
    return (
        f"{when}  {str(entry.get('tool', '?')):<14}{str(entry.get('risk', '?')):<7}"
        f"{verdict:<9}{str(entry.get('outcome', '?')):<9}{took}  "
        f"{str(entry.get('request', ''))[:50]!r}"
    )


def show(count=20):
    entries = AuditLog().read_recent(count)
    if not entries:
        print("The audit log is empty so far.")
        return
    for entry in entries:
        print(format_entry(entry))


def _self_test():
    import tempfile

    from security.permissions import Risk

    results = []

    def check(name, ok):
        results.append(ok)
        print(("  PASS" if ok else "  FAIL"), "-", name)

    real_path = os.path.join(settings.DATA_DIR, "audit.jsonl")

    def real_state():
        if not os.path.exists(real_path):
            return (False, None, None)
        return (True, os.path.getsize(real_path), os.path.getmtime(real_path))

    before = real_state()

    with tempfile.TemporaryDirectory() as folder:
        print("PART 1: writing and reading")
        path = os.path.join(folder, "audit.jsonl")
        log = AuditLog(path)
        ok = log.record("open word", "open_app", {"name": "word"}, Risk.LOW, True,
                        "allowed by policy (low risk)", "ok", "Opening word...", 0.05)
        check("record() reports success", ok is True)
        entries = log.read_recent()
        check("one entry is read back", len(entries) == 1)
        entry = entries[0]
        check("fields are stored correctly",
              entry["tool"] == "open_app" and entry["args"] == {"name": "word"}
              and entry["risk"] == "low" and entry["allowed"] is True
              and entry["outcome"] == "ok" and entry["seconds"] == 0.05)
        try:
            datetime.fromisoformat(entry["time"])
            stamped = True
        except ValueError:
            stamped = False
        check("the time stamp is valid", stamped)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        check("one JSON object per line", len(lines) == 1 and isinstance(json.loads(lines[0]), dict))
        log.record("delete my old project", "delete_folder", {"path": "C:\\old"},
                   Risk.HIGH, False, "declined by user (high risk)", "declined")
        last = log.read_recent(1)[0]
        check("a declined action is logged as refused",
              last["allowed"] is False and last["outcome"] == "declined" and last["risk"] == "high")
        check("read_recent(n) gives the newest n, oldest first",
              [e["tool"] for e in log.read_recent(2)] == ["open_app", "delete_folder"])
        check("read_recent(0) gives nothing", log.read_recent(0) == [])

        print("\nPART 2: keeping the log safe and short")
        safe_path = os.path.join(folder, "safe.jsonl")
        safe = AuditLog(safe_path)
        from pathlib import Path
        ok = safe.record(
            "café ☕ 你好", "demo",
            {"password": "hunter2", "note": "x" * 500,
             "nested": {"api_key": "abc123", "ok": 1},
             "path": Path("C:/Users/me"), "tags": {1, 2}, "thing": object()},
            "weird-risk", True, "r" * 400, "ok", "z" * 5000)
        check("odd values (paths, sets, objects) don't break logging", ok is True)
        with open(safe_path, encoding="utf-8") as f:
            raw = f.read()
        stored = safe.read_recent()[0]
        check("password value is not in the file", "hunter2" not in raw)
        check("nested api_key value is not in the file", "abc123" not in raw)
        check("hidden values are marked", stored["args"]["password"] == "[hidden]")
        check("harmless nested values are kept", stored["args"]["nested"]["ok"] == 1)
        check("long text is cut short", len(stored["args"]["note"]) < 260 and "chars)" in stored["args"]["note"])
        check("a 5,000 character result is cut short", len(stored["result"]) < 260)
        check("accents, emoji and other scripts survive", stored["request"] == "café ☕ 你好")
        check("an unknown risk is stored as given", stored["risk"] == "weird-risk")

        print("\nPART 3: damaged files")
        damaged_path = os.path.join(folder, "damaged.jsonl")
        damaged = AuditLog(damaged_path)
        damaged.record("one", "t1")
        with open(damaged_path, "a", encoding="utf-8") as f:
            f.write("this is not json\n")
            f.write('{"tool": "cut off here\n')
            f.write("[1, 2, 3]\n\n")
        damaged.record("two", "t2")
        check("bad lines are skipped, good ones survive",
              [e["tool"] for e in damaged.read_recent(10)] == ["t1", "t2"])
        check("a missing log reads as empty",
              AuditLog(os.path.join(folder, "nothing.jsonl")).read_recent() == [])

        print("\nPART 4: size limit")
        small_path = os.path.join(folder, "small.jsonl")
        small = AuditLog(small_path, max_bytes=2000)
        for i in range(30):
            small.record(f"entry {i}", "demo", {"n": i, "pad": "x" * 100})
        check("the old part moved to a backup file", os.path.exists(small_path + ".1"))
        check("the current file stays near the limit", os.path.getsize(small_path) < 2000 + 800)
        numbers = [e["args"]["n"] for e in small.read_recent(1000)]
        check(f"reading spans both files in order ({len(numbers)} entries kept)",
              numbers == sorted(numbers) and numbers[-1] == 29 and 5 < len(numbers) < 30)

        print("\nPART 5: failures never crash Jarvis")
        blocker = os.path.join(folder, "blocker")
        with open(blocker, "w") as f:
            f.write("I am a file, not a folder")
        broken = AuditLog(os.path.join(blocker, "audit.jsonl"))
        try:
            ok = broken.record("x", "demo")
            raised = False
        except Exception:
            ok, raised = None, True
        check("an impossible location returns False instead of crashing", ok is False and not raised)
        check(f"the reason is kept ({broken.last_error[:50]})", broken.last_error != "")
        check("reading it gives an empty list", broken.read_recent() == [])

        print("\nPART 6: several threads at once")
        shared_path = os.path.join(folder, "threads.jsonl")
        shared = AuditLog(shared_path)

        def work(thread_number):
            for i in range(25):
                shared.record("thread test", "demo", {"t": thread_number, "i": i})

        threads = [threading.Thread(target=work, args=(t,)) for t in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with open(shared_path, encoding="utf-8") as f:
            raw_lines = [line for line in f.read().splitlines() if line.strip()]
        parsed = []
        for line in raw_lines:
            try:
                parsed.append(json.loads(line))
            except ValueError:
                pass
        unique = {(e["args"]["t"], e["args"]["i"]) for e in parsed}
        check(f"all 200 entries written ({len(raw_lines)} lines)", len(raw_lines) == 200)
        check("every line is valid JSON, none mixed together", len(parsed) == 200)
        check("no entry lost or duplicated", len(unique) == 200)

        print("\nPART 7: display")
        text = format_entry(log.read_recent(1)[0])
        print("   ", text)
        check("a readable line names the tool, risk, verdict and outcome",
              all(word in text for word in ("delete_folder", "high", "refused", "declined")))
        check("a damaged entry still displays", isinstance(format_entry({}), str))

    print("\nPART 8: housekeeping")
    check("your real audit log was not touched by these tests", real_state() == before)

    print(f"\n{sum(results)} of {len(results)} checks passed")


if __name__ == "__main__":
    if "--show" in sys.argv:
        show()
    else:
        _self_test()