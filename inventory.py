import ast
import ctypes
import json
import os
import re
import time
from collections import defaultdict

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "node_modules", ".idea", ".vscode"}
MODEL_PATTERN = re.compile(r"\b(qwen|llama|phi|gemma|mistral|deepseek)[\w.\-]*:\d[\w.\-]*", re.I)
MODEL_VAR = re.compile(r"^\s*([A-Z_]*MODEL[A-Z_]*)\s*=")
TEXT_EXT = {".py", ".md", ".json", ".txt", ".bat"}

warnings = []


def section(title):
    print(f"\n=== {title} ===")


def files():
    found = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            full = os.path.join(folder, name)
            found.append((os.path.relpath(full, ROOT), full))
    return sorted(found)


def line_count(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


all_files = files()
py_files = [(r, f) for r, f in all_files if r.endswith(".py")]

# ---------------------------------------------------------------- 1
section("1. FILES")
for rel, full in all_files:
    size = os.path.getsize(full)
    modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(full)))
    ext = os.path.splitext(rel)[1].lower()
    lines = f"{line_count(full):>5} lines" if ext in TEXT_EXT else "            "
    print(f"  {rel:<42} {size / 1024:>7.1f} KB {lines}  {modified}")
print(f"\n  {len(all_files)} files, {len(py_files)} Python files")

# ---------------------------------------------------------------- 2
section("2. PROBLEM CHECKS")

for rel, full in py_files:
    name = os.path.basename(rel)
    stem = name[:-3]
    if "-" in stem or " " in stem:
        warnings.append(f"{rel}: name has a hyphen or space, so other files cannot import it")
    if stem != stem.lower() and stem != "__init__":
        warnings.append(f"{rel}: name has capital letters (the Settings.py problem again)")
    try:
        with open(full, encoding="utf-8") as f:
            ast.parse(f.read())
    except SyntaxError as error:
        warnings.append(f"{rel}: SYNTAX ERROR on line {error.lineno}")
    except (OSError, UnicodeDecodeError) as error:
        warnings.append(f"{rel}: could not read ({error})")

by_name = defaultdict(list)
for rel, _ in py_files:
    if not rel.endswith("__init__.py"):
        by_name[os.path.basename(rel)].append(rel)
for name, places in by_name.items():
    if len(places) > 1:
        warnings.append(f"duplicate file name {name}: {', '.join(places)}")

for folder in ("core", "config", "core/providers", "tools", "security", "ui"):
    path = os.path.join(ROOT, *folder.split("/"))
    if os.path.isdir(path) and not os.path.exists(os.path.join(path, "__init__.py")):
        warnings.append(f"{folder}/ has no __init__.py")

print("  Hardcoded model names in code (should live in settings.json):")
hardcoded = 0
for rel, full in py_files:
    if rel.replace("\\", "/") in ("config/settings.py", "inventory.py"):
        continue
    try:
        with open(full, encoding="utf-8", errors="ignore") as f:
            for number, line in enumerate(f, 1):
                if line.lstrip().startswith("#"):
                    continue
                if MODEL_VAR.match(line) or MODEL_PATTERN.search(line):
                    print(f"    {rel}:{number}: {line.strip()[:90]}")
                    hardcoded += 1
    except OSError:
        pass
if not hardcoded:
    print("    none")

print("\n  Key project files:")
checks = {
    "PROJECT_PROGRESS.md": ["PROJECT_PROGRESS.md", "docs/PROJECT_PROGRESS.md"],
    "tests": [r for r, _ in py_files if os.path.basename(r).startswith("test_")],
    "password lock (auth.py)": [r for r, _ in py_files if os.path.basename(r) == "auth.py"],
    "profile file (not opened)": ["profile.json", "data/profile.json"],
}
for label, options in checks.items():
    present = [o for o in options if os.path.exists(os.path.join(ROOT, *o.replace("\\", "/").split("/")))]
    print(f"    {'found  ' if present else 'MISSING'} {label}: {', '.join(present) if present else '-'}")

# ---------------------------------------------------------------- 3
section("3. SETTINGS (data/settings.json, model section only)")
url = "http://localhost:11434"
path = os.path.join(ROOT, "data", "settings.json")
try:
    with open(path, encoding="utf-8") as f:
        model_settings = json.load(f).get("model", {})
    for key, value in model_settings.items():
        print(f"  {key}: {value}")
    url = model_settings.get("url", url).rstrip("/")
    if "router" not in " ".join(model_settings).lower():
        warnings.append("settings.json has no router/chat model entries, so the 2-model split is not configurable there")
except (OSError, json.JSONDecodeError) as error:
    print(f"  could not read settings.json: {error}")

# ---------------------------------------------------------------- 4
section("4. OLLAMA AND MEMORY")
try:
    tags = requests.get(url + "/api/tags", timeout=5).json().get("models", [])
    print("  Installed models:")
    for m in tags:
        print(f"    {m['name']:<28} {m['size'] / 1024 ** 3:.2f} GB on disk")
    loaded = requests.get(url + "/api/ps", timeout=5).json().get("models", [])
    print("  Loaded in RAM right now:")
    if loaded:
        for m in loaded:
            print(f"    {m['name']:<28} {m['size'] / 1024 ** 2:.0f} MB")
    else:
        print("    nothing (normal if you haven't chatted in the last few minutes)")
except requests.exceptions.RequestException as error:
    print(f"  Ollama not reachable: {error}")

try:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
            ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
            ("page_total", ctypes.c_ulonglong), ("page_free", ctypes.c_ulonglong),
            ("virtual_total", ctypes.c_ulonglong), ("virtual_free", ctypes.c_ulonglong),
            ("extended_free", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(MemoryStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    print(f"  RAM: {status.total / 1024 ** 3:.1f} GB total, "
          f"{status.free / 1024 ** 3:.1f} GB free ({status.load}% in use)")
except Exception:
    print("  RAM: could not read")

# ---------------------------------------------------------------- 5
section("5. SUMMARY")
if warnings:
    print(f"  {len(warnings)} thing(s) to look at:")
    for item in warnings:
        print(f"   - {item}")
else:
    print("  No problems found.")