import csv
import ctypes
import io
import re
import subprocess
import time
from collections import defaultdict

import requests

from core.providers.base import ProviderError
from core.providers.ollama import OllamaProvider

SHORT_PROMPT = "Explain in about 80 words why the sky is blue."
FILLER = (
    "The town council met on Tuesday to discuss the new library budget. "
    "Several residents spoke about longer opening hours and more children's books. "
    "The treasurer explained that costs for electricity and repairs had risen this year. "
    "After a long debate the council agreed to review the numbers again next month. "
)
LONG_PROMPT = "Summarize the following in one sentence.\n\n" + FILLER * 16


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
        ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
        ("page_total", ctypes.c_ulonglong), ("page_free", ctypes.c_ulonglong),
        ("virtual_total", ctypes.c_ulonglong), ("virtual_free", ctypes.c_ulonglong),
        ("extended_free", ctypes.c_ulonglong),
    ]


def ram_gb():
    """(total, available, percent in use)"""
    status = MemoryStatus()
    status.length = ctypes.sizeof(MemoryStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.total / 1024 ** 3, status.free / 1024 ** 3, status.load


def top_processes(count=10):
    output = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, errors="replace",
    ).stdout
    totals = defaultdict(lambda: [0, 0])  # program name -> [KB, process count]
    for row in csv.reader(io.StringIO(output)):
        if len(row) < 5:
            continue
        digits = re.sub(r"\D", "", row[4])
        if digits:
            totals[row[0]][0] += int(digits)
            totals[row[0]][1] += 1
    ranked = sorted(totals.items(), key=lambda item: item[1][0], reverse=True)
    return ranked[:count]


def unload_all(models):
    for name in models:
        OllamaProvider(model=name).unload()
    time.sleep(2)


def loaded_mb(provider, model):
    try:
        for m in requests.get(provider.url + "/api/ps", timeout=5).json().get("models", []):
            if m["name"] == model:
                return m["size"] / 1024 ** 2
    except requests.exceptions.RequestException:
        pass
    return None


def timed_stream(provider, prompt):
    """Return (seconds until first piece, total seconds, number of pieces)."""
    start = time.time()
    first = None
    pieces = 0
    for _ in provider.stream([{"role": "user", "content": prompt}]):
        if first is None:
            first = time.time() - start
        pieces += 1
    total = time.time() - start
    return (first if first is not None else total), total, pieces


def test_model(model, installed):
    provider = OllamaProvider(model=model)
    row = {"model": model, "error": None}
    unload_all(installed)
    row["free_before"] = ram_gb()[1]
    print(f"\n--- {model} ---")
    try:
        print("  Cold start (loading the model into RAM)...")
        row["cold"], _, _ = timed_stream(provider, "Say hi.")

        print("  Short answer speed...")
        first, total, pieces = timed_stream(provider, SHORT_PROMPT)
        row["speed"] = pieces / (total - first) if pieces > 1 and total > first else None

        print("  Reading a long input (like research sources)...")
        row["long_first"], row["long_total"], _ = timed_stream(provider, LONG_PROMPT)
    except ProviderError as error:
        row["error"] = str(error)
        print("  Failed:", error)
        return row

    row["free_after"] = ram_gb()[1]
    row["size_mb"] = loaded_mb(provider, model)
    print(f"  Done. Cold start {row['cold']:.1f}s, "
          f"first word of long input after {row['long_first']:.1f}s")
    return row


def fmt(value, template):
    return template.format(value) if value is not None else "n/a"


def main():
    provider = OllamaProvider()
    if not provider.is_available():
        print("Ollama isn't running. Start it and try again.")
        return
    installed = provider.list_models()

    print("\n=== 1. RAM RIGHT NOW (nothing loaded) ===")
    unload_all(installed)
    total, free, load = ram_gb()
    print(f"  {total:.1f} GB total, {free:.2f} GB available, {load}% in use")
    print("  Biggest memory users, grouped by program:")
    for name, (kb, count) in top_processes():
        label = f"{count} process" + ("es" if count > 1 else "")
        print(f"    {name:<30} {kb / 1024:>7.0f} MB  ({label})")
    print("  (Browsers share memory between processes, so their totals look larger than reality.)")

    print("\n=== 2. MODEL TESTS (about 3-6 minutes, don't touch the PC) ===")
    rows = [test_model(model, installed) for model in installed]
    unload_all(installed)

    print("\n=== 3. SUMMARY ===")
    print(f"  {'model':<24}{'cold start':>11}{'speed':>11}{'long input':>12}{'model RAM':>11}{'free after':>12}")
    for r in rows:
        if r["error"]:
            print(f"  {r['model']:<24}FAILED: {r['error']}")
            continue
        print(
            f"  {r['model']:<24}"
            f"{fmt(r.get('cold'), '{:.1f}s'):>11}"
            f"{fmt(r.get('speed'), '{:.1f} t/s'):>11}"
            f"{fmt(r.get('long_first'), '{:.1f}s'):>12}"
            f"{fmt(r.get('size_mb'), '{:.0f} MB'):>11}"
            f"{fmt(r.get('free_after'), '{:.2f} GB'):>12}"
        )
    print("\n  speed = approximate tokens per second while writing")
    print("  long input = time until the first word, after reading ~1,300 tokens")
    print("  free after = RAM still available while the model is loaded")


if __name__ == "__main__":
    main()