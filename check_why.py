import assistant
import llm

TEXTS = [
    "hey, what should I cook tonight?",
    "write a short note thanking my neighbour",
    "write a formal two-sentence email asking my manager for Friday off",
]


def main():
    if not llm._provider.is_available():
        print("Ollama isn't running. Start it and try again.")
        return

    calls = []
    original = llm._request

    def spy(messages, role, options, as_json=False):
        reply = original(messages, role, options, as_json)
        last_user = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        )
        calls.append((role, last_user, reply))
        return reply

    llm._request = spy
    try:
        print("Warming up both models (takes up to a minute, not shown)...")
        assistant.reset()
        assistant.handle("suggest a snack for me")

        for text in TEXTS:
            assistant.reset()
            calls.clear()
            reply = assistant.handle(text)
            print(f"\nYou: {text}")
            for number, (role, last_user, answer) in enumerate(calls, 1):
                limit = 300 if role == "router" else 160
                print(f"  call {number} [{role}]")
                print(f"    asked: {last_user.replace(chr(10), ' ')[:100]}")
                print(f"    got:   {answer.replace(chr(10), ' ')[:limit]}")
            writer_calls = sum(1 for role, _, _ in calls if role == "writer")
            print(f"  writer calls: {writer_calls}")
            print(f"  final reply: {reply[:200]}")
    finally:
        llm._request = original


if __name__ == "__main__":
    main()