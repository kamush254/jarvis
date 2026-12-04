import time

import requests

from core.providers.base import ProviderError
from core.providers.ollama import OllamaProvider
from speedtest import ram_gb, timed_stream, unload_all

# Throwaway test, so the names are written here. Edit if yours differ.
ROUTER = "qwen2.5:1.5b"
WRITER = "qwen2.5:3b-instruct"
PROMPT = "Reply with one short sentence about the weather."

STEPS = [
    (ROUTER, "1. router (nothing loaded yet)"),
    (WRITER, "2. writer (does it push the router out?)"),
    (ROUTER, "3. router again"),
    (WRITER, "4. writer again"),
    (ROUTER, "5. router again"),
]


def loaded_now(url):
    """List of (name, MB, context) for models currently in RAM."""
    try:
        models = requests.get(url + "/api/ps", timeout=5).json().get("models", [])
    except requests.exceptions.RequestException:
        return []
    return [(m["name"], m["size"] / 1024 ** 2, m.get("context_length")) for m in models]


def main():
    base = OllamaProvider()
    if not base.is_available():
        print("Ollama isn't running. Start it and try again.")
        return
    installed = base.list_models()
    for needed in (ROUTER, WRITER):
        if needed not in installed:
            print(f"Model {needed} isn't installed. Installed: {installed}")
            return

    print("Unloading everything first...")
    unload_all(installed)
    print(f"Start: {ram_gb()[1]:.2f} GB available, loaded: {loaded_now(base.url) or 'nothing'}\n")

    rows = []
    both_after_step_2 = None
    for number, (model, label) in enumerate(STEPS, 1):
        provider = OllamaProvider(model=model)
        print(f"Step {label}")
        try:
            first, total, _ = timed_stream(
                provider, PROMPT
            )
        except ProviderError as error:
            print("  Failed:", error)
            return
        state = loaded_now(base.url)
        free = ram_gb()[1]
        rows.append((label, model, first, total, [s[0] for s in state], free))
        print(f"  first word after {first:.1f}s, finished in {total:.1f}s")
        for name, mb, ctx in state:
            print(f"  in RAM: {name}  {mb:.0f} MB  context={ctx if ctx else 'not reported'}")
        if not state:
            print("  in RAM: nothing")
        print(f"  available RAM: {free:.2f} GB\n")
        if number == 2:
            names = {s[0] for s in state}
            both_after_step_2 = ROUTER in names and WRITER in names

    unload_all(installed)

    print("=== SUMMARY ===")
    print(f"  {'step':<44}{'first word':>11}{'RAM free':>10}   loaded after")
    for label, model, first, total, names, free in rows:
        print(f"  {label:<44}{first:>10.1f}s{free:>9.2f}G   {', '.join(names) or 'nothing'}")
    print()
    if both_after_step_2:
        print("  FACT: both models were in RAM together after step 2.")
    else:
        print("  FACT: after step 2 the two models were NOT both in RAM.")
    print("  Read the 'first word' column: a model that was already in RAM answers within")
    print("  a couple of seconds. A jump to 10+ seconds on steps 3-5 means it was reloaded.")


if __name__ == "__main__":
    main()