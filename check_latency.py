import time

import llm
import router

MESSAGES = [
    "hey, how's it going?",
    "open notepad",
    "what is the capital of Kenya?",
    "write a short note thanking my neighbour",
]


def main():
    print("Warming up (loads the router, not timed)...")
    router.route("hello")

    print("\nRouter only, already loaded:")
    times = []
    for text in MESSAGES:
        start = time.time()
        decision = router.route(text)
        elapsed = time.time() - start
        times.append(elapsed)
        print(f"  {elapsed:5.1f}s  {text!r} -> {decision['tool']}")
    average = sum(times) / len(times)
    print(f"  average {average:.1f}s per routing call")

    print("\nWriter only, already loaded (short reply):")
    llm.chat([{"role": "user", "content": "hi"}])  # loads the writer, not timed
    start = time.time()
    reply = llm.chat([{"role": "user", "content": "hey, what should I cook tonight?"}])
    writer = time.time() - start
    print(f"  {writer:5.1f}s for {len(reply.split())} words")

    print(f"\nA normal chat message costs about {average + writer:.0f}s "
          f"(routing {average:.0f}s + writing {writer:.0f}s).")


if __name__ == "__main__":
    main()