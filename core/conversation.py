from config import settings

REPLY_RESERVE = 512   # tokens kept free so the model has room to answer
MIN_BUDGET = 256


def estimate_tokens(text):
    """Rough estimate: about 4 characters per token in English."""
    return len(text) // 4 + 4


class Conversation:
    """Holds the whole chat, but hands the model only what fits."""

    def __init__(self, max_tokens=None):
        self.max_tokens = max_tokens   # None = read from settings
        self.messages = []
        self.trimmed = 0               # how many old messages were left out last time

    @property
    def budget(self):
        total = self.max_tokens or settings.get("model.context_tokens", 2048)
        return max(total - REPLY_RESERVE, MIN_BUDGET)

    def add(self, role, content):
        self.messages.append({"role": role, "content": content})

    def add_user(self, content):
        self.add("user", content)

    def add_assistant(self, content):
        self.add("assistant", content)

    def clear(self):
        self.messages = []
        self.trimmed = 0

    def build(self, system_prompt=""):
        """Return the message list to send to the model, trimmed to fit."""
        used = estimate_tokens(system_prompt) if system_prompt else 0

        kept = []
        for message in reversed(self.messages):   # newest first
            cost = estimate_tokens(message["content"])
            if kept and used + cost > self.budget:
                break
            kept.append(message)
            used += cost
        kept.reverse()

        # A conversation should begin with the user, not a half-cut reply.
        while kept and kept[0]["role"] != "user":
            kept.pop(0)

        self.trimmed = len(self.messages) - len(kept)

        result = [{"role": "system", "content": system_prompt}] if system_prompt else []
        return result + [dict(m) for m in kept]


if __name__ == "__main__":
    def check(name, condition):
        print(("PASS" if condition else "FAIL"), "-", name)

    # 1. Messages are stored in order
    c = Conversation(max_tokens=768)   # budget = 768 - 512 = 256 tokens
    c.add_user("hello")
    c.add_assistant("hi there")
    check("messages stored in order",
          [m["role"] for m in c.messages] == ["user", "assistant"])

    # 2. System prompt comes first
    built = c.build("You are Jarvis.")
    check("system prompt is first",
          built[0] == {"role": "system", "content": "You are Jarvis."})

    # 3. A short chat is not trimmed
    check("short chat is not trimmed", c.trimmed == 0 and len(built) == 3)

    # 4. A long chat is trimmed, oldest first
    c = Conversation(max_tokens=768)
    for i in range(5):
        c.add_user(f"question {i} " + "x" * 400)
        c.add_assistant(f"answer {i} " + "y" * 400)
    c.add_user("the newest question")
    built = c.build("You are Jarvis.")
    body = built[1:]
    check("long chat is trimmed", c.trimmed > 0 and len(body) < len(c.messages))
    check("newest message is kept", body[-1]["content"] == "the newest question")
    check("history starts with the user", body[0]["role"] == "user")
    total = sum(estimate_tokens(m["content"]) for m in built)
    check(f"fits the budget ({total} <= {c.budget + 5})", total <= c.budget + 5)
    check("trimming removed the OLDEST, not the newest",
          "question 0" not in "".join(m["content"] for m in body))

    # 5. Trimming never damages the stored history
    check("full history is still stored", len(c.messages) == 11)

    # 6. A huge newest message is still kept
    c = Conversation(max_tokens=768)
    c.add_user("z" * 3000)
    check("oversized newest message is kept", len(c.build("sys")) == 2)

    # 7. Clear works
    c.clear()
    check("clear empties the chat", c.messages == [] and c.trimmed == 0)

    # 8. Default budget comes from settings
    default = Conversation()
    expected = settings.get("model.context_tokens", 2048) - REPLY_RESERVE
    check(f"default budget read from settings ({default.budget})",
          default.budget == expected)