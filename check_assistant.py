import time

import assistant
import llm
import web_research
from core.conversation import estimate_tokens
from core.providers.base import (
    ModelNotFound,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from core.providers.ollama import OllamaProvider

results = []
CHAT = {"tool": "chat", "args": {}, "plan": {}}


def check(name, ok):
    results.append(ok)
    print(("  PASS" if ok else "  FAIL"), "-", name)


class Patch:
    """Temporarily replace things, and always put them back."""

    def __init__(self, *changes):
        self.changes = changes  # each is (object, attribute, replacement)

    def __enter__(self):
        self.saved = [(o, a, getattr(o, a)) for o, a, _ in self.changes]
        for o, a, new in self.changes:
            setattr(o, a, new)

    def __exit__(self, *exc):
        for o, a, old in self.saved:
            setattr(o, a, old)


def raiser(error):
    def fail(*args, **kwargs):
        raise error
    return fail


def main():
    print("PART 1: failures become messages, never tracebacks")
    errors = [
        ("Ollama off", ProviderUnavailable("Ollama isn't running. Start the Ollama app and try again."),
         "Ollama isn't running"),
        ("model missing", ModelNotFound("Model 'x' isn't installed. Run: ollama pull x"), "ollama pull x"),
        ("timeout", ProviderTimeout("The model didn't answer within 300 seconds."), "300 seconds"),
        ("engine error", ProviderError("boom"), "boom"),
        ("unexpected bug", ValueError("bad value"), "did not finish"),
    ]
    for label, error, expected in errors:
        assistant.reset()
        crashed = False
        reply = ""
        with Patch((assistant, "route", lambda text: CHAT), (llm, "chat", raiser(error))):
            try:
                reply = assistant.handle("tell me a joke")
            except Exception:
                crashed = True
        check(f"{label}: no crash and the message mentions {expected!r}",
              not crashed and expected in reply)
        check(f"{label}: the failed question is not kept in history",
              assistant.conversation.messages == [])

    print("\nPART 2: conversation memory")
    seen = []

    def echo(messages, **kwargs):
        seen.append([dict(m) for m in messages])
        return f"reply {len(seen)}"

    assistant.reset()
    with Patch((assistant, "route", lambda text: CHAT), (llm, "chat", echo)):
        assistant.handle("my favourite colour is green")
        assistant.handle("what did I just say?")
    check("both turns are stored", len(assistant.conversation.messages) == 4)
    check("2nd call sees the 1st exchange",
          len(seen[1]) == 3 and "green" in seen[1][0]["content"])
    check("no system message is passed (llm.py adds its own)",
          all(m["role"] != "system" for m in seen[1]))
    check("newest message is last", seen[1][-1]["content"] == "what did I just say?")

    assistant.reset()
    seen.clear()
    big = "word " * 80  # roughly 100 tokens per message
    with Patch((assistant, "route", lambda text: CHAT), (llm, "chat", echo)):
        for i in range(12):
            assistant.handle(f"question {i} {big}")
    sent = seen[-1]
    tokens = sum(estimate_tokens(m["content"]) for m in sent)
    check(f"history sent to the model is trimmed ({len(sent)} of 23 messages, ~{tokens} tokens)",
          len(sent) < 23 and tokens <= assistant.HISTORY_TOKENS)
    check("the whole history is still stored", len(assistant.conversation.messages) == 24)
    check("trimmed history starts with the user", sent[0]["role"] == "user")
    check("newest question is last", sent[-1]["content"].startswith("question 11"))
    assistant.reset()
    check("reset() empties the conversation", assistant.conversation.messages == [])

    print("\nPART 3: research and actions")
    needs_facts = {"tool": "chat", "args": {}, "plan": {"needs_facts": True}}

    def good_research(question, status=print, plan=None):
        return "Nairobi is the capital [1].\n\nSources:\n[1] https://example.org"

    def failed_research(question, status=print, plan=None):
        return "Search failed: network down"

    assistant.reset()
    with Patch((assistant, "route", lambda text: needs_facts),
               (web_research, "research", good_research)):
        reply = assistant.handle("what is the capital of Kenya?")
    check("you still see the source links", "https://example.org" in reply)
    check("history keeps the answer without the links",
          assistant.conversation.messages[-1]["content"] == "Nairobi is the capital [1].")

    assistant.reset()
    with Patch((assistant, "route", lambda text: needs_facts),
               (web_research, "research", failed_research)):
        reply = assistant.handle("latest news about electric cars")
    check("a search failure is shown to you", reply.startswith("Search failed"))
    check("a search failure is not saved in history", assistant.conversation.messages == [])

    opened = []
    open_decision = {"tool": "open_app", "args": {"name": "word"}, "plan": {}}
    assistant.reset()
    with Patch(
        (assistant, "route", lambda text: open_decision),
        (assistant, "open_app", lambda name: opened.append(name) or f"Opening {name}..."),
        (llm, "chat", raiser(AssertionError("the model should not be called"))),
    ):
        reply = assistant.handle("open word")
    check("an app action runs and is reported without the model",
          opened == ["word"] and reply == "Opening word...")

    print("\nPART 4: Ollama really unreachable (real router and writer code)")
    real_provider = llm._provider
    llm._provider = OllamaProvider(url="http://localhost:9")
    opened.clear()
    try:
        assistant.reset()
        with Patch((assistant, "open_app", lambda name: opened.append(name) or f"Opening {name}...")):
            assistant.handle("open notepad")
            check("'open notepad' still works with no AI engine", opened == ["notepad"])
            start = time.time()
            reply = assistant.handle("what is the capital of Kenya?")
            took = time.time() - start
        print(f"   {took:.1f}s: {reply}")
        check("a request that needs the model gives the clear message",
              "Ollama isn't running" in reply)
        check("and it answers quickly instead of hanging", took < 10)
    finally:
        llm._provider = real_provider

    print("\nPART 5: real model (about a minute; read these yourself)")
    assistant.reset()
    for text in ("hey, what should I cook tonight?", "something vegetarian though"):
        start = time.time()
        reply = assistant.handle(text)
        print(f"  {time.time() - start:5.1f}s  You: {text}\n         Jarvis: {reply}")
    check("both live turns were stored", len(assistant.conversation.messages) == 4)

    print(f"\n{sum(results)} of {len(results)} checks passed")


if __name__ == "__main__":
    main()