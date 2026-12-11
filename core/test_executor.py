"""Self-test for core/executor.py and tools/desktop.py.   Run:  python -m core.test_executor"""

import os
import subprocess
import tempfile

from config import settings
from core import executor as executor_module
from core.executor import Executor, ToolError
from security import allowed_paths, permissions
from security.audit_log import AuditLog
from tools import desktop
from tools.registry import REGISTRY, Registry

WINDOWS = os.name == "nt"


def _self_test():
    results = []

    def expect(name, condition):
        results.append(bool(condition))
        print(("  PASS" if condition else "  FAIL"), "-", name)

    def skip(name, why):
        print(f"  SKIP - {name} ({why})")

    def make_link(link, target):
        try:
            if WINDOWS:
                done = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                                      capture_output=True, text=True)
                return done.returncode == 0
            os.symlink(target, link)
            return True
        except Exception:
            return False

    def remove_link(link):
        try:
            os.rmdir(link)
        except OSError:
            try:
                os.unlink(link)
            except OSError:
                pass

    def says(text):
        """A pretend user who always answers `text`, and remembers every question."""
        asked = []

        def ask(question):
            asked.append(question)
            return text
        ask.asked = asked
        return ask

    def eof(question):
        raise EOFError

    real_get = settings.get
    settings_file = settings.SETTINGS_FILE
    real_log_file = os.path.join(settings.DATA_DIR, "audit.jsonl")

    def file_state(path):
        return (os.path.getsize(path), os.path.getmtime(path)) if os.path.exists(path) else None

    settings_before, log_before = file_state(settings_file), file_state(real_log_file)
    real_launch, real_browse = desktop._launch, desktop._browse
    policy = {"low": "allow", "medium": "confirm", "high": "confirm"}

    def fake_get(path, default=None):
        if path.startswith("permissions."):
            return policy.get(path.split(".", 1)[1], default)
        return real_get(path, default)

    settings.get = fake_get
    links = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.realpath(tmp)
            A = os.path.join(base, "approved")
            OUT = os.path.join(base, "outside")
            for folder in (A, os.path.join(A, "sub"), OUT):
                os.makedirs(folder)
            note = os.path.join(A, "n.txt")
            for name in (note, os.path.join(A, "sub", "m.txt"), os.path.join(OUT, "o.txt")):
                with open(name, "w") as f:
                    f.write("x")

            counter = [0]
            ran = []

            def guard(path, **kwargs):
                return allowed_paths.check(path, roots=[A], protected=[], **kwargs)

            def new_log():
                counter[0] += 1
                return AuditLog(os.path.join(base, f"audit{counter[0]}.jsonl"))

            def ping(args, ctx):
                ran.append("ping")
                return "pong"

            def echo(args, ctx):
                ran.append("echo")
                return ctx.request

            def talk(args, ctx):
                ran.append("talk")
                ctx.status("halfway there")
                return "talked"

            def read_note(args, ctx):
                ran.append(("read", args["path"]))
                return "read " + os.path.basename(args["path"])

            def maybe_read(args, ctx):
                ran.append(("maybe", args.get("path")))
                return "maybe done"

            def save_note(args, ctx):
                ran.append(("save", args["path"]))
                return "saved"

            def delete_note(args, ctx):
                ran.append(("delete", args["path"]))
                return "deleted"

            def copy_note(args, ctx):
                ran.append(("copy", args["source"], args["target"]))
                return "copied"

            def boom(args, ctx):
                ran.append("boom")
                raise RuntimeError("secret detail")

            def picky(args, ctx):
                ran.append("picky")
                raise ToolError("App not found")

            def silent(args, ctx):
                ran.append("silent")
                return None

            def blank(args, ctx):
                ran.append("blank")
                return "   "

            def number(args, ctx):
                ran.append("number")
                return 123

            P = {"type": "path"}
            reg = Registry()

            def add(name, risk, function, args=None):
                reg.register(name, f"Test tool {name}.", risk, function, args)

            add("ping", "low", ping)
            add("echo", "low", echo)
            add("talk", "low", talk)
            add("read_note", "low", read_note, {"path": P})
            add("maybe_read", "low", maybe_read, {"path": {"type": "path", "required": False}})
            add("save_note", "medium", save_note,
                {"path": P, "text": {"type": "string", "allow_newlines": True}})
            add("delete_note", "high", delete_note, {"path": P})
            add("copy_note", "medium", copy_note, {"source": P, "target": P})
            for name, function in (("boom", boom), ("picky", picky), ("silent", silent),
                                   ("blank", blank), ("number", number)):
                add(name, "low", function)

            def world(registry=reg, check=guard, log=None):
                log = log if log is not None else new_log()
                return Executor(registry, check, permissions.authorize, log), log

            save_call = {"tool": "save_note",
                         "args": {"path": os.path.join(A, "new.txt"), "text": "hello"}}
            delete_call = {"tool": "delete_note", "args": {"path": note}}

            print("PART 1: a low-risk action")
            ex, log = world()
            quiet = says("n")
            statuses = []
            ran.clear()
            out = ex.run({"tool": "ping"}, request="please ping", ask=quiet, status=statuses.append)
            expect("it runs and reports what the tool said",
                   out.status == "done" and out.ok and out.message == "pong")
            expect("the tool really ran once", ran == ["ping"])
            entries = log.read_recent(10)
            expect("exactly one audit entry was written", len(entries) == 1 and out.logged)
            entry = entries[0]
            expect("the entry records the request, tool, risk and outcome",
                   entry["request"] == "please ping" and entry["tool"] == "ping"
                   and entry["risk"] == "low" and entry["allowed"] is True
                   and entry["outcome"] == "done"
                   and isinstance(entry["seconds"], (int, float)))
            out = ex.run({"tool": "echo"}, request="what I asked", ask=quiet)
            expect("the tool receives the user's original request", out.message == "what I asked")
            ex.run({"tool": "talk"}, ask=quiet, status=statuses.append)
            expect("status messages from the tool reach the display", "halfway there" in statuses)

            def broken_display(message):
                raise RuntimeError("display crashed")

            out = ex.run({"tool": "talk"}, ask=quiet, status=broken_display)
            expect("a crashing display can't stop an action", out.ok)
            expect("it works with no display attached", ex.run({"tool": "ping"}, ask=quiet).ok)
            expect("low-risk actions never ask the user", quiet.asked == [])
            expect("an Executor with no arguments uses the real pieces",
                   Executor().registry is REGISTRY and Executor().check_path is allowed_paths.check
                   and Executor().authorize is permissions.authorize
                   and isinstance(Executor().log, AuditLog))
            expect("an EMPTY registry is not swapped for the global one",
                   Executor(Registry()).registry is not REGISTRY)
            with open(executor_module.__file__, encoding="utf-8") as source:
                expect("the executor can't be run as a script (that loads it twice and "
                       "hides every tool's error message)", "__main__" not in source.read())

            print("\nPART 2: invalid proposals never run anything")
            ex, log = world()
            quiet = says("y")
            ran.clear()
            bad_calls = [
                ("not an object", "ping"),
                ("an unknown tool", {"tool": "format_disk", "args": {}}),
                ("a wrong-case tool name", {"tool": "Ping"}),
                ("an extra 'risk' field", {"tool": "ping", "risk": "low"}),
                ("an extra 'confirm' field",
                 {"tool": "delete_note", "args": {"path": note}, "confirm": True}),
                ("a missing argument", {"tool": "read_note", "args": {}}),
                ("a wrong argument type", {"tool": "read_note", "args": {"path": 5}}),
                ("an unknown argument", {"tool": "ping", "args": {"path": note}}),
                ("nothing at all", None),
            ]
            for label, call in bad_calls:
                out = ex.run(call, request="x", ask=quiet)
                expect(f"{label}: refused, with reasons the AI can retry with",
                       out.status == "invalid" and not out.ok and out.errors
                       and "couldn't use" in out.message)
            expect("none of them ran a tool or asked the user", ran == [] and quiet.asked == [])
            entries = log.read_recent(50)
            expect("each refusal was logged as refused",
                   len(entries) == len(bad_calls)
                   and all(e["allowed"] is False and e["outcome"] == "invalid" for e in entries))

            print("\nPART 3: the folder guard")
            ex, log = world()
            quiet = says("n")
            ran.clear()
            out = ex.run({"tool": "read_note", "args": {"path": note}}, ask=quiet)
            expect("a path inside an approved folder runs", out.ok and out.message == "read n.txt")
            wobbly = os.path.join(A, ".", "n.txt")
            ran.clear()
            out = ex.run({"tool": "read_note", "args": {"path": wobbly}}, ask=quiet)
            expect("the tool receives the RESOLVED path, not the text it was given",
                   out.ok and ran == [("read", os.path.realpath(note))] and ran[0][1] != wobbly)
            ran.clear()
            for label, bad in (("an outside path", os.path.join(OUT, "o.txt")),
                               ("a '..' escape",
                                os.path.join(A, "sub", "..", "..", "outside", "o.txt")),
                               ("a relative path", "n.txt")):
                out = ex.run({"tool": "read_note", "args": {"path": bad}}, ask=quiet)
                expect(f"{label}: blocked, and the tool never ran",
                       out.status == "blocked" and ran == [])
            entry = log.read_recent(1)[0]
            expect("a blocked attempt is logged as refused",
                   entry["allowed"] is False and entry["outcome"] == "blocked")
            out = ex.run({"tool": "read_note", "args": {"path": os.path.join(OUT, "o.txt")}},
                         ask=quiet)
            expect("the message says why", "outside" in out.message)
            expect("a low-risk tool may use the approved folder itself",
                   ex.run({"tool": "read_note", "args": {"path": A}}, ask=quiet).ok)
            ran.clear()
            out = ex.run({"tool": "delete_note", "args": {"path": A}}, ask=says("yes"))
            expect("a high-risk tool may NOT target the approved folder itself",
                   out.status == "blocked" and "approved folder itself" in out.message and ran == [])
            out = ex.run({"tool": "save_note", "args": {"path": A, "text": "t"}}, ask=says("y"))
            expect("neither may a medium-risk tool", out.status == "blocked" and ran == [])
            out = ex.run({"tool": "maybe_read", "args": {}}, ask=quiet)
            expect("an optional path that isn't given is skipped",
                   out.ok and ran[-1] == ("maybe", None))
            out = ex.run({"tool": "maybe_read", "args": {"path": os.path.join(OUT, "o.txt")}},
                         ask=quiet)
            expect("an optional path that IS given gets checked", out.status == "blocked")
            ran.clear()
            both = {"tool": "copy_note",
                    "args": {"source": note, "target": os.path.join(OUT, "stolen.txt")}}
            out = ex.run(both, ask=says("y"))
            expect("every path is checked: one bad path blocks the whole action",
                   out.status == "blocked" and ran == [])
            target = os.path.join(A, "sub", "copy.txt")
            out = ex.run({"tool": "copy_note", "args": {"source": note, "target": target}},
                         ask=says("y"))
            expect("two good paths run (after confirmation)",
                   out.ok and ran == [("copy", os.path.realpath(note), os.path.realpath(target))])
            none_ex, _ = world(check=lambda path, **kw: allowed_paths.check(
                path, roots=[], protected=[], **kw))
            out = none_ex.run({"tool": "read_note", "args": {"path": note}}, ask=quiet)
            expect("with no approved folders every file action is refused and says so",
                   out.status == "blocked" and "approved" in out.message)
            crash_ex, _ = world(check=lambda path, **kw: 1 / 0)
            out = crash_ex.run({"tool": "read_note", "args": {"path": note}}, ask=quiet)
            expect("a crashing folder guard means refusal, not permission", out.status == "blocked")
            leave = os.path.join(A, "link_out")
            if make_link(leave, OUT):
                links.append(leave)
                ran.clear()
                out = ex.run({"tool": "read_note",
                              "args": {"path": os.path.join(leave, "o.txt")}}, ask=quiet)
                expect("a link that leaves the approved folder is blocked",
                       out.status == "blocked" and ran == [])
            else:
                skip("a link that leaves the approved folder", "couldn't create a link here")

            print("\nPART 4: asking permission")
            ex, log = world()
            ran.clear()
            ask = says("y")
            out = ex.run(save_call, request="save it", ask=ask)
            expect("a medium-risk action asks first and runs on 'y'",
                   out.ok and len(ask.asked) == 1 and len(ran) == 1)
            expect("the question says exactly what will happen",
                   "save_note" in ask.asked[0] and "new.txt" in ask.asked[0])
            entries = log.read_recent(10)
            expect("two audit entries: 'started' before, 'done' after",
                   [e["outcome"] for e in entries] == ["started", "done"]
                   and all(e["allowed"] for e in entries))
            expect("the reason records that the user confirmed",
                   "confirmed by user" in entries[0]["reason"])
            ran.clear()
            out = ex.run(save_call, ask=says("n"))
            expect("'n' means it does not run",
                   out.status == "declined" and ran == [] and "won't do that" in out.message)
            entry = log.read_recent(1)[0]
            expect("a declined action is logged as refused",
                   entry["outcome"] == "declined" and entry["allowed"] is False)
            for label, answer in (("nothing typed", ""), ("'maybe'", "maybe"),
                                  ("'yes please'", "yes please")):
                ran.clear()
                out = ex.run(save_call, ask=says(answer))
                expect(f"{label} counts as no", out.status == "declined" and ran == [])
            ran.clear()
            out = ex.run(save_call, ask=eof)
            expect("a crashed prompt counts as no", out.status == "declined" and ran == [])
            ran.clear()
            ask = says("y")
            out = ex.run(delete_call, ask=ask)
            expect("high risk: 'y' is not enough",
                   out.status == "declined" and ran == [] and "HIGH RISK" in ask.asked[0])
            out = ex.run(delete_call, ask=says("yes"))
            expect("high risk: the full word 'yes' is accepted",
                   out.ok and ran == [("delete", os.path.realpath(note))])
            policy["medium"] = "deny"
            ran.clear()
            ask = says("y")
            out = ex.run(save_call, ask=ask)
            expect("a policy of 'deny' blocks without asking",
                   out.status == "blocked" and ask.asked == [] and ran == []
                   and "settings" in out.message)
            policy["medium"] = "allow"
            ask = says("n")
            out = ex.run(save_call, ask=ask)
            expect("a policy of 'allow' runs without asking", out.ok and ask.asked == [])
            expect("...but the action is still logged before and after",
                   [e["outcome"] for e in log.read_recent(2)] == ["started", "done"])
            policy["high"] = "allow"
            ask = says("n")
            ran.clear()
            out = ex.run(delete_call, ask=ask)
            expect("high risk can never be set to run silently",
                   len(ask.asked) == 1 and out.status == "declined" and ran == [])
            policy.update(low="allow", medium="confirm", high="confirm")

            print("\nPART 5: no audit trail, no risky action")
            blocker = os.path.join(base, "blocker")
            with open(blocker, "w") as f:
                f.write("a file, not a folder")
            ex, _ = world(log=AuditLog(os.path.join(blocker, "audit.jsonl")))
            ran.clear()
            out = ex.run(save_call, ask=says("y"))
            expect("a medium-risk action is refused when it can't be logged",
                   out.status == "blocked" and ran == [] and "audit log" in out.message)
            out = ex.run({"tool": "ping"}, ask=says("n"))
            expect("a low-risk action still runs, and the result says it wasn't logged",
                   out.ok and out.logged is False)

            class Flaky:
                def __init__(self):
                    self.calls = 0

                def record(self, *args, **kwargs):
                    self.calls += 1
                    return self.calls == 1

            ex, _ = world(log=Flaky())
            ran.clear()
            out = ex.run(save_call, ask=says("y"))
            expect("if only the final entry fails, the action stands and says it wasn't logged",
                   out.ok and out.logged is False and len(ran) == 1)

            class Raising:
                def record(self, *args, **kwargs):
                    raise OSError("disk full")

            ex, _ = world(log=Raising())
            out = ex.run({"tool": "ping"}, ask=says("n"))
            expect("a log that raises can't crash the executor", out.ok and out.logged is False)

            print("\nPART 6: failures are reported honestly")
            ex, log = world()
            quiet = says("n")
            ran.clear()
            out = ex.run({"tool": "boom"}, ask=quiet)
            expect("a crashing tool is reported as failed, not hidden",
                   out.status == "failed" and not out.ok and "boom" in out.message)
            expect("the message doesn't leak the internal detail", "secret detail" not in out.message)
            entry = log.read_recent(1)[0]
            expect("the detail is kept in the log for debugging", "secret detail" in entry["result"])
            expect("the log shows it was allowed but failed",
                   entry["allowed"] is True and entry["outcome"] == "failed")
            out = ex.run({"tool": "picky"}, ask=quiet)
            expect("an expected failure shows the tool's own message",
                   out.status == "failed" and out.message == "App not found")
            for name in ("silent", "blank", "number"):
                out = ex.run({"tool": name}, ask=quiet)
                expect(f"tool '{name}' gave no real description: not reported as success",
                       out.status == "failed" and "didn't confirm" in out.message)
            expect("the executor still works after failures", ex.run({"tool": "ping"}, ask=quiet).ok)
            expect("every attempt left a log entry", len(log.read_recent(100)) == 6)

            print("\nPART 7: checking the paths again after the user answers")
            seen = []

            def changing_guard(path, **kwargs):
                seen.append(path)
                if len(seen) == 1:
                    return True, os.path.realpath(path), "ok"
                return False, "", "That path is outside the folders you approved."

            ex, log = world(check=changing_guard)
            ran.clear()
            out = ex.run(save_call, ask=says("y"))
            expect("the path is checked a second time after confirmation", len(seen) == 2)
            expect("if it is no longer allowed, nothing runs", out.status == "blocked" and ran == [])
            expect("and no 'started' entry was written for it",
                   [e["outcome"] for e in log.read_recent(10)] == ["blocked"])
            versions = []

            def shifting_guard(path, **kwargs):
                versions.append(1)
                return True, os.path.join(A, f"version{len(versions)}.txt"), "ok"

            ex, _ = world(check=shifting_guard)
            ran.clear()
            ex.run({"tool": "save_note", "args": {"path": note, "text": "t"}}, ask=says("y"))
            expect("the tool gets the path from the SECOND check",
                   ran == [("save", os.path.join(A, "version2.txt"))])

            print("\nPART 8: the built-in desktop tools")
            expect("importing tools.desktop registered open_url", "open_url" in REGISTRY)
            launched, browsed = [], []
            desktop._launch = lambda command: launched.append(command)
            desktop._browse = lambda url: browsed.append(url) or True
            ex, log = world(registry=REGISTRY)
            quiet = says("n")
            if desktop.APPS:
                app, command = next(iter(desktop.APPS.items()))
                out = ex.run({"tool": "open_app", "args": {"name": app}}, ask=quiet)
                expect(f"open_app '{app}' launches the command from your settings",
                       out.ok and launched == [command] and app in out.message)
                launched.clear()
                for label, name in (("an app that isn't in your list", "spotify"),
                                    ("a command injection attempt", app + " & calc"),
                                    ("a path to a program", "C:\\Windows\\System32\\cmd.exe")):
                    out = ex.run({"tool": "open_app", "args": {"name": name}}, ask=quiet)
                    expect(f"{label}: refused, and nothing was launched",
                           out.status == "invalid" and launched == [])

                def cannot_find(command):
                    raise ToolError("Windows couldn't find 'x'. Is the app installed?")

                desktop._launch = cannot_find
                out = ex.run({"tool": "open_app", "args": {"name": app}}, ask=quiet)
                expect("if Windows can't find the app, that is reported honestly",
                       out.status == "failed" and "couldn't find" in out.message)
                expect("the failure is in the log", log.read_recent(1)[0]["outcome"] == "failed")
                desktop._launch = lambda command: launched.append(command)
            else:
                skip("open_app tests", "no apps in your settings")

            out = ex.run({"tool": "open_url", "args": {"url": "youtube.com"}}, ask=quiet)
            expect("open_url adds https:// and opens the site",
                   out.ok and browsed == ["https://youtube.com"])
            for url in ("http://example.com/path?q=1", "HTTPS://Example.COM", "example.com/a/b"):
                browsed.clear()
                out = ex.run({"tool": "open_url", "args": {"url": url}}, ask=quiet)
                expect(f"{url!r} is accepted", out.ok and len(browsed) == 1)
            bad_urls = ["file:///C:/Windows/win.ini", "javascript:alert(1)", "ftp://example.com",
                        "https://user:pass@evil.com", "localhost", "http://", "https://",
                        "exa mple.com", "data:text/html,hi", "https://.com", "http://example.",
                        "//example.com"]
            for url in bad_urls:
                browsed.clear()
                out = ex.run({"tool": "open_url", "args": {"url": url}}, ask=quiet)
                expect(f"{url!r} is refused and no browser was started",
                       out.status == "failed" and browsed == [])
            desktop._browse = lambda url: False
            out = ex.run({"tool": "open_url", "args": {"url": "example.com"}}, ask=quiet)
            expect("if no browser can start, that is reported honestly",
                   out.status == "failed" and "browser" in out.message)
            expect("the desktop tools never asked the user anything", quiet.asked == [])
    finally:
        for link in links:
            remove_link(link)
        settings.get = real_get
        desktop._launch, desktop._browse = real_launch, real_browse

    print("\nPART 9: housekeeping")
    expect("settings were restored", settings.get is real_get)
    expect("the launch and browser functions were put back",
           desktop._launch is real_launch and desktop._browse is real_browse)
    expect("your settings.json was not touched", file_state(settings_file) == settings_before)
    expect("your real audit log was not touched by these tests",
           file_state(real_log_file) == log_before)

    print(f"\n{sum(results)} of {len(results)} checks passed")


if __name__ == "__main__":
    _self_test()