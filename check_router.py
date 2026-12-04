import json
import time

import router
from core.providers.base import ProviderError

results = []


def check(name, ok):
    results.append(ok)
    print(("  PASS" if ok else "  FAIL"), "-", name)


def fake_model(tool, args):
    def respond(messages, as_json=False, **kwargs):
        return json.dumps({"tool": tool, "args": args, "plan": {}})
    return respond


def main():
    print("PART 1: fast path (no model)")
    cases = [
        ("open word", ("open_app", "word")),
        ("Open Notepad please", ("open_app", "notepad")),
        ("launch microsoft word", ("open_app", "word")),
        ("could you open the calculator?", ("open_app", "calculator")),
        ("open calc", ("open_app", "calculator")),
        ("go to youtube.com", ("open_url", "youtube.com")),
        ("visit https://github.com/anthropics", ("open_url", "https://github.com/anthropics")),
        ("hello", ("chat", None)),
        ("hey, how's it going?", ("chat", None)),
        ("thanks!", ("chat", None)),
        ("open resume.docx", None),
        ("open notes.txt", None),
        ("open word and write a letter", None),
        ("open youtube", None),
        ("write a short note thanking my neighbour", None),
        ("what is the capital of Kenya?", None),
    ]
    start = time.time()
    outcomes = [router.quick_route(text) for text, _ in cases]
    elapsed = time.time() - start
    for (text, expected), got in zip(cases, outcomes):
        if expected is None:
            check(f"{text!r} -> sent to the model", got is None)
            continue
        tool, arg = expected
        ok = got is not None and got["tool"] == tool
        if ok and arg is not None:
            ok = got["args"].get("name", got["args"].get("url")) == arg
        check(f"{text!r} -> {tool} {arg or ''}".strip(), ok)
    print(f"  INFO: all {len(cases)} fast-path decisions took {elapsed * 1000:.1f} ms in total")

    print("\nPART 2: guard against a model that invents an app (fake model)")
    real_chat = router.llm.chat
    guard_cases = [
        ("write a short note thanking my neighbour", "notepad", "chat"),
        ("I need a better word for happy", "word", "chat"),
        ("tell me about notepad history", "notepad", "chat"),
        ("start excel for me", "excel", "open_app"),
        ("fire up calc", "calculator", "open_app"),
        ("open spotify", "spotify", "open_app"),
    ]
    try:
        for text, app, expected in guard_cases:
            router.llm.chat = fake_model("open_app", {"name": app})
            got = router.route(text)["tool"]
            check(f"{text!r}: model said {app} -> {got} (want {expected})", got == expected)
    finally:
        router.llm.chat = real_chat

    print("\nPART 3: real model (takes about a minute; the first call also loads the router)")
    live = [
        ("write a short note thanking my neighbour", "chat"),
        ("I need a better word for happy", "chat"),
        ("what is the capital of Kenya?", "chat"),
        ("start excel for me", "open_app"),
        ("open youtube", "open_url"),
        ("open spotify", "open_app"),
        ("draft an email to my landlord asking for a repair", "chat"),
    ]
    try:
        for text, expected in live:
            start = time.time()
            decision = router.route(text)
            took = time.time() - start
            print(f"  {took:5.1f}s  {text!r} -> {decision['tool']} {decision['args']}")
            check(f"routed as {expected}", decision["tool"] == expected)
    except ProviderError as error:
        print("  Could not run the live part:", error)

    print(f"\n{sum(results)} of {len(results)} checks passed")


if __name__ == "__main__":
    main()