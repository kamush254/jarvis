"""The folder guard.

Every file tool must call check() before touching a path, and must then use the
RESOLVED path that check() returns (not the text it was originally given).

    allowed, resolved, reason = check(path)

Nothing here trusts the AI. A path is refused unless it ends up inside a folder
you approved, after '..', links and junctions have been followed.

Commands (run from the jarvis folder):
    python -m security.allowed_paths               run the self-test
    python -m security.allowed_paths --list        show approved and protected folders
    python -m security.allowed_paths --add PATH    approve a folder
    python -m security.allowed_paths --remove PATH stop approving a folder
    python -m security.allowed_paths --check PATH  ask what would happen to a path
"""

import os
import re
import sys

from config import settings

WINDOWS = os.name == "nt"
MAX_PATH_TEXT = 1000
BAD_CHARS = set('<>"|?*')
RESERVED_NAMES = (
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
NO_FOLDERS = (
    "No folders are approved yet, so I can't touch any files. "
    "Approve a folder first (python -m security.allowed_paths --add \"FOLDER\")."
)


# ---------------------------------------------------------------- helpers
def _key(path):
    """A form of the path that is safe to compare (case-folded on Windows)."""
    return os.path.normcase(path)


def _inside(path, root):
    """True if path is root or lies under it. Both must be resolved and _key()ed."""
    root = root.rstrip("\\/")
    return path == root or path.startswith(root + os.sep)


def _safe_real(path):
    try:
        return os.path.realpath(path)
    except Exception:
        return str(path)


def _protected():
    """Places that no tool may touch, even inside an approved folder."""
    places = [settings.BASE_DIR, os.path.expanduser(os.path.join("~", ".ssh"))]
    if WINDOWS:
        for name in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)",
                     "ProgramW6432", "ProgramData", "APPDATA", "LOCALAPPDATA"):
            value = os.environ.get(name)
            if value:
                places.append(value)
    for extra in settings.get("protected_folders", []) or []:
        if isinstance(extra, str) and extra.strip():
            places.append(extra)
    return places


def _raw_problem(path):
    """Look at the text of a path before resolving it. Returns a problem or None."""
    if not isinstance(path, str) or not path.strip():
        return "No path was given."
    text = path.strip()
    if len(text) > MAX_PATH_TEXT:
        return "That path is far too long to be real."
    if any(ord(char) < 32 for char in text):
        return "The path contains invalid characters."

    if WINDOWS:
        if text.startswith(("\\\\", "//")):
            return "Network and device paths are not allowed."
        drive, rest = os.path.splitdrive(text)
        if not drive or not rest.startswith(("\\", "/")):
            return "I need a full path that starts with a drive letter, like C:\\Users\\..."
        parts = re.split(r"[\\/]+", rest)
    else:
        if not os.path.isabs(text):
            return "I need a full path."
        parts = re.split(r"/+", text)

    for part in parts:
        if part == "..":
            return "Paths containing '..' are not allowed."
        if not WINDOWS or part in ("", "."):
            continue
        if part[-1] in " .":
            return f"'{part}' ends in a dot or space, which Windows quietly ignores."
        if BAD_CHARS & set(part):
            return f"'{part}' contains characters Windows doesn't allow."
        if ":" in part:
            return "Alternate data streams (name:stream) are not allowed."
        if part.split(".")[0].strip().lower() in RESERVED_NAMES:
            return f"'{part}' is a reserved Windows device name."
    return None


def _root_problem(path, protected=None):
    """Can this folder be an approved folder? Returns (ok, resolved, reason)."""
    problem = _raw_problem(path)
    if problem:
        return False, "", problem
    resolved = _safe_real(path.strip())
    if not os.path.isdir(resolved):
        return False, resolved, f"'{resolved}' isn't an existing folder."
    if os.path.dirname(resolved) == resolved:
        return False, resolved, "A whole drive can't be approved. Pick a specific folder."
    key = _key(resolved)
    for blocked in (_protected() if protected is None else protected):
        if _inside(key, _key(_safe_real(blocked))):
            return False, resolved, f"'{resolved}' is a protected location."
    return True, resolved, "ok"


# ---------------------------------------------------------------- public API
def approved_roots(protected=None):
    """The approved folders that are still valid, fully resolved."""
    roots = []
    for entry in settings.get("approved_folders", []) or []:
        ok, resolved, _ = _root_problem(entry, protected)
        if ok and resolved not in roots:
            roots.append(resolved)
    return roots


def check(path, roots=None, protected=None, allow_root=True):
    """Decide whether a path may be touched.

    Returns (allowed, resolved_path, reason). Never raises.
    Use the returned resolved_path for the real operation.
    allow_root=False refuses the approved folder itself (use it for delete/rename).
    """
    try:
        problem = _raw_problem(path)
        if problem:
            return False, "", problem
        if roots is None:
            roots = approved_roots(protected)
        if not roots:
            return False, "", NO_FOLDERS

        resolved = os.path.realpath(path.strip())
        key = _key(resolved)

        for blocked in (_protected() if protected is None else protected):
            if _inside(key, _key(_safe_real(blocked))):
                return False, resolved, "That location is protected and can't be touched."

        for root in roots:
            root_key = _key(_safe_real(root))
            if _inside(key, root_key):
                if key == root_key and not allow_root:
                    return False, resolved, "That is an approved folder itself, not something inside it."
                return True, resolved, "inside an approved folder"
        return False, resolved, "That path is outside the folders you approved."
    except Exception as error:
        return False, "", f"I couldn't check that path safely ({type(error).__name__})."


def is_allowed(path, **kwargs):
    return check(path, **kwargs)[0]


def add_folder(path, protected=None):
    """Approve a folder. Returns (ok, message)."""
    ok, resolved, reason = _root_problem(path, protected)
    if not ok:
        return False, reason
    current = [c for c in (settings.get("approved_folders", []) or []) if isinstance(c, str)]
    if any(_key(_safe_real(c)) == _key(resolved) for c in current):
        return True, f"'{resolved}' was already approved."
    settings.set_value("approved_folders", current + [resolved])
    return True, f"Approved: {resolved}"


def remove_folder(path):
    """Stop approving a folder. Returns (ok, message)."""
    if not isinstance(path, str) or not path.strip():
        return False, "No path was given."
    target = _key(_safe_real(path.strip()))
    current = [c for c in (settings.get("approved_folders", []) or []) if isinstance(c, str)]
    kept = [c for c in current if _key(_safe_real(c)) != target]
    if len(kept) == len(current):
        return False, "That folder wasn't in the approved list."
    settings.set_value("approved_folders", kept)
    return True, f"No longer approved: {path.strip()}"


# ---------------------------------------------------------------- command line
def _show_lists():
    entries = settings.get("approved_folders", []) or []
    valid = approved_roots()
    print("Approved folders:")
    if not entries:
        print("  (none yet)")
    for entry in entries:
        usable = isinstance(entry, str) and _safe_real(entry) in valid
        print(f"  {'ok     ' if usable else 'IGNORED'} {entry}")
    print("\nProtected (never touched, even inside an approved folder):")
    for place in _protected():
        print(f"  {place}")


def _main(args):
    if not args:
        _self_test()
    elif args[0] == "--list":
        _show_lists()
    elif args[0] in ("--add", "--remove", "--check") and len(args) >= 2:
        target = " ".join(args[1:]).strip().strip('"')
        if args[0] == "--add":
            print(add_folder(target)[1])
        elif args[0] == "--remove":
            print(remove_folder(target)[1])
        else:
            allowed, resolved, reason = check(target)
            print(f"{'ALLOWED' if allowed else 'REFUSED'}: {reason}")
            if resolved:
                print(f"Resolved to: {resolved}")
    else:
        print(__doc__)


# ---------------------------------------------------------------- self-test
def _self_test():
    import subprocess
    import tempfile

    results = []

    def expect(name, condition):
        results.append(bool(condition))
        print(("  PASS" if condition else "  FAIL"), "-", name)

    def skip(name, why):
        print(f"  SKIP - {name} ({why})")

    real_get, real_set = settings.get, settings.set_value
    settings_file = settings.SETTINGS_FILE
    before = os.path.getmtime(settings_file) if os.path.exists(settings_file) else None
    table = {}
    settings.get = lambda path, default=None: table.get(path, default)
    settings.set_value = lambda path, value: table.__setitem__(path, value)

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

    links = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.realpath(tmp)
            A = os.path.join(base, "approved")
            B = os.path.join(base, "approved_private")   # shares A's name as a prefix
            OUT = os.path.join(base, "outside")
            for folder in (A, os.path.join(A, "sub"), os.path.join(A, "secret"), B, OUT):
                os.makedirs(folder)
            note = os.path.join(A, "sub", "notes.txt")
            for name in (note, os.path.join(OUT, "other.txt"), os.path.join(B, "private.txt")):
                with open(name, "w") as f:
                    f.write("x")

            def verdict(path, **kwargs):
                kwargs.setdefault("roots", [A])
                kwargs.setdefault("protected", [])
                return check(path, **kwargs)

            print("PART 1: inside and outside")
            expect("a file inside an approved folder is allowed", verdict(note)[0])
            expect("a new file in an existing subfolder is allowed",
                   verdict(os.path.join(A, "sub", "new.txt"))[0])
            expect("a new file in a new subfolder is allowed",
                   verdict(os.path.join(A, "newdir", "x.txt"))[0])
            expect("the approved folder itself is allowed", verdict(A)[0])
            expect("the approved folder itself is refused when allow_root=False",
                   not verdict(A, allow_root=False)[0])
            expect("a file inside is still allowed when allow_root=False",
                   verdict(note, allow_root=False)[0])
            expect("a folder sharing the same name start is refused (approved_private)",
                   not verdict(os.path.join(B, "private.txt"))[0])
            expect("the parent of an approved folder is refused", not verdict(base)[0])
            expect("a file outside is refused", not verdict(os.path.join(OUT, "other.txt"))[0])
            expect("the resolved path is returned for the tool to use",
                   verdict(note)[1] == os.path.realpath(note))
            if WINDOWS:
                expect("different capital letters still match",
                       verdict(note.upper())[0] and verdict(note.lower())[0])
                expect("forward slashes work",
                       verdict(note.replace("\\", "/"))[0])
            else:
                skip("capital letters and forward slashes", "Windows only")

            print("\nPART 2: tricky and broken input (all must be refused, none may crash)")
            tricks = [
                ("'..' that escapes", os.path.join(A, "sub", "..", "..", "outside", "other.txt")),
                ("'..' that stays inside", os.path.join(A, "sub", "..", "sub", "notes.txt")),
                ("relative path", "notes.txt"),
                ("relative path with '..'", os.path.join("..", "outside", "other.txt")),
                ("empty text", ""),
                ("only spaces", "   "),
                ("None", None),
                ("a number", 123),
                ("a list", [A]),
                ("a null byte", os.path.join(A, "x\x00.txt")),
                ("a newline", os.path.join(A, "x\ny.txt")),
                ("5,000 characters", os.path.join(A, "a" * 5000)),
            ]
            for label, value in tricks:
                try:
                    allowed, _, reason = verdict(value)
                    expect(f"{label} -> refused", allowed is False and bool(reason))
                except Exception as error:
                    expect(f"{label} -> refused (crashed: {error})", False)

            if WINDOWS:
                drive = os.path.splitdrive(A)[0]
                windows_tricks = [
                    ("network path", "\\\\server\\share\\file.txt"),
                    ("network path with forward slashes", "//server/share/file.txt"),
                    ("device path", "\\\\?\\" + A),
                    ("rooted path with no drive", "\\Windows\\System32"),
                    ("drive-relative path", drive + "notes.txt"),
                    ("alternate data stream", note + ":hidden"),
                    ("reserved name CON", os.path.join(A, "CON")),
                    ("reserved name with extension", os.path.join(A, "nul.txt")),
                    ("reserved name COM1", os.path.join(A, "sub", "com1")),
                    ("folder ending in a dot", os.path.join(A, "sub.", "notes.txt")),
                    ("folder ending in a space", os.path.join(A, "sub ", "notes.txt")),
                    ("wildcard *", os.path.join(A, "*.txt")),
                    ("question mark", os.path.join(A, "sub", "n?tes.txt")),
                    ("quote character", os.path.join(A, '"x".txt')),
                ]
                for label, value in windows_tricks:
                    try:
                        expect(f"{label} -> refused", verdict(value)[0] is False)
                    except Exception as error:
                        expect(f"{label} -> refused (crashed: {error})", False)
            else:
                skip("14 Windows-only tricks (network, device, stream, reserved names...)",
                     "Windows only")

            print("\nPART 3: links that point somewhere else")
            leave = os.path.join(A, "link_out")
            stay = os.path.join(A, "link_in")
            if make_link(leave, OUT):
                links.append(leave)
                expect("a file reached through a link that leaves the folder is refused",
                       not verdict(os.path.join(leave, "other.txt"))[0])
                expect("the link itself is refused", not verdict(leave)[0])
                expect("a NEW file through that link is refused",
                       not verdict(os.path.join(leave, "new.txt"))[0])
                expect("the resolved path shows where the link really goes",
                       _key(verdict(os.path.join(leave, "other.txt"))[1])
                       == _key(os.path.join(OUT, "other.txt")))
            else:
                skip("links that leave the approved folder", "couldn't create a link here")
            if make_link(stay, os.path.join(A, "sub")):
                links.append(stay)
                expect("a link that stays inside the approved folder is allowed",
                       verdict(os.path.join(stay, "notes.txt"))[0])
            else:
                skip("links that stay inside", "couldn't create a link here")

            print("\nPART 4: protected places")
            secret = os.path.join(A, "secret")
            guarded = dict(protected=[secret])
            expect("a file in a protected folder is refused",
                   not verdict(os.path.join(secret, "key.txt"), **guarded)[0])
            expect("the protected folder itself is refused", not verdict(secret, **guarded)[0])
            expect("a neighbouring folder is still allowed", verdict(note, **guarded)[0])
            expect("a protected folder is refused even if it is the approved folder",
                   not check(os.path.join(secret, "k.txt"), roots=[secret], protected=[secret])[0])
            to_secret = os.path.join(A, "sub", "to_secret")
            if make_link(to_secret, secret):
                links.append(to_secret)
                expect("a link into a protected folder is refused",
                       not verdict(os.path.join(to_secret, "key.txt"), **guarded)[0])
            else:
                skip("a link into a protected folder", "couldn't create a link here")
            if WINDOWS:
                expect("protection ignores capital letters",
                       not verdict(os.path.join(secret.upper(), "k.txt"), **guarded)[0])
            else:
                skip("protection ignores capital letters", "Windows only")

            parent = os.path.dirname(settings.BASE_DIR)
            jarvis_file = os.path.join(settings.BASE_DIR, "data", "auth.json")
            allowed, _, why = check(jarvis_file, roots=[parent])
            expect("Jarvis's own folder is protected (auth.json, settings, logs)",
                   allowed is False and "protected" in why.lower())
            expect("Jarvis's own folder itself is protected",
                   not check(settings.BASE_DIR, roots=[parent])[0])
            expect("a neighbouring file next to the Jarvis folder is allowed",
                   check(os.path.join(parent, "neighbour.txt"), roots=[parent])[0])
            if WINDOWS:
                root_drive = os.path.splitdrive(A)[0] + "\\"
                system = os.environ.get("SystemRoot", "C:\\Windows")
                expect("the Windows folder is protected",
                       not check(os.path.join(system, "System32", "notepad.exe"),
                                 roots=[root_drive])[0])
                saved_env = os.environ.get("APPDATA")
                os.environ["APPDATA"] = secret
                try:
                    expect("the AppData folder is protected (read from the environment)",
                           not check(os.path.join(secret, "k.txt"), roots=[A])[0])
                finally:
                    if saved_env is None:
                        os.environ.pop("APPDATA", None)
                    else:
                        os.environ["APPDATA"] = saved_env
            else:
                skip("Windows folder and AppData protection", "Windows only")

            print("\nPART 5: the approved list")
            table.clear()
            allowed, _, why = check(note)
            expect("with no approved folders everything is refused and the reason says why",
                  allowed is False and "approved" in why.lower())
            allowed, _, why = check(note, roots=[])
            expect("an empty list of folders also refuses everything", allowed is False)

            missing = os.path.join(base, "does_not_exist")
            whole_drive = (os.path.splitdrive(A)[0] + "\\") if WINDOWS else os.sep
            table["approved_folders"] = [A, A, missing, note, 123, None, whole_drive,
                                         "relative/folder", "", secret]
            roots = approved_roots(protected=[secret])
            expect("bad entries are ignored (missing, file, number, drive, relative, protected)",
                   [_key(r) for r in roots] == [_key(A)])
            expect("a folder listed twice appears once", len(roots) == 1)
            expect("check() uses the approved list from settings",
                   check(note, protected=[secret])[0] and not check(os.path.join(OUT, "other.txt"),
                                                                    protected=[secret])[0])

            table.clear()
            ok, message = add_folder(A, protected=[])
            expect(f"adding a real folder works ({message})", ok and table.get("approved_folders") == [A])
            ok, message = add_folder(A, protected=[])
            expect("adding it again changes nothing", ok and "already" in message
                   and table["approved_folders"] == [A])
            for label, value, kwargs in (
                ("a missing folder", missing, {}),
                ("a file", note, {}),
                ("a whole drive", whole_drive, {}),
                ("a relative path", "folder", {}),
                ("a protected folder", secret, {"protected": [secret]}),
                ("an empty string", "", {}),
            ):
                ok, message = add_folder(value, **kwargs)
                expect(f"adding {label} is refused", ok is False and bool(message))
            if WINDOWS:
                ok, _ = add_folder(os.environ.get("SystemRoot", "C:\\Windows"))
                expect("adding the Windows folder is refused", ok is False)
            expect("refused additions left the list unchanged", table["approved_folders"] == [A])
            ok, _ = add_folder(os.path.join(A, "sub"), protected=[])
            expect("a subfolder can be added too", ok and len(table["approved_folders"]) == 2)
            ok, message = remove_folder(os.path.join(A, "sub"))
            expect(f"removing a folder works ({message})",
                   ok and table["approved_folders"] == [A])
            ok, _ = remove_folder(os.path.join(base, "never_added"))
            expect("removing a folder that wasn't there says so", ok is False)
            ok, _ = remove_folder(None)
            expect("removing nothing doesn't crash", ok is False)
    finally:
        for link in links:
            remove_link(link)
        settings.get, settings.set_value = real_get, real_set

    print("\nPART 6: housekeeping")
    after = os.path.getmtime(settings_file) if os.path.exists(settings_file) else None
    expect("settings were restored", settings.get is real_get and settings.set_value is real_set)
    expect("your settings.json was not touched by these tests", before == after)

    print(f"\n{sum(results)} of {len(results)} checks passed")


if __name__ == "__main__":
    _main(sys.argv[1:])