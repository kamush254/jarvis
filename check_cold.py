import time

import assistant
import llm


def main():
    provider = llm._provider
    if not provider.is_available():
        print("Ollama isn't running. Start it and try again.")
        return

    print("Unloading both models so the first message starts cold...")
    for name in provider.list_models():
        provider.unload(name)
    time.sleep(3)

    calls = []
    original = llm._request

    def timed(messages, role, options, as_json=False):
        start = time.time()
        try:
            return original(messages, role, options, as_json)
        finally:
            calls.append((role, time.time() - start))

    llm._request = timed
    try:
        assistant.reset()
        steps = [
            ("1. cold start", "hey, what should I cook tonight?"),
            ("2. warm", "something vegetarian though"),
        ]
        for label, text in steps:
            calls.clear()
            start = time.time()
            reply = assistant.handle(text)
            total = time.time() - start
            print(f"\n{label}: {text!r} took {total:.1f}s")
            for number, (role, seconds) in enumerate(calls, 1):
                print(f"   model call {number}: {role:<6} {seconds:5.1f}s")
            writer_calls = sum(1 for role, _ in calls if role == "writer")
            print(f"   writer was called {writer_calls} time(s)")
            print(f"   Jarvis: {reply}")
    finally:
        llm._request = original
        for name in provider.list_models():
            provider.unload(name)


if __name__ == "__main__":
    main()