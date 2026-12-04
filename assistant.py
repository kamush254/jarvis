import re

import llm
from apps import open_app, open_url
from config import settings
from core.conversation import REPLY_RESERVE, Conversation
from core.personality import local_file_access_reply
from core.providers.base import (
    ModelNotFound,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from router import route

# How much past conversation is sent to the model. Smaller = faster replies.
HISTORY_TOKENS = settings.get("conversation.history_tokens", 500)
SOURCES_MARKER = "\n\nSources:\n"

conversation = Conversation(max_tokens=HISTORY_TOKENS + REPLY_RESERVE)
RESEARCH_FAILURE_PREFIXES = (
    "Search failed:",
    "I couldn't find a reliable answer",
    "The retrieved sources disagree, so I can't give a single reliable answer.",
)


def _local_identity_reply(user_text):
    text = user_text.lower().replace("\u2019", "'")
    if re.search(r"\b(?:what(?:'s| is) your name|who are you)\b", text):
        return "I'm Jarvis, your local assistant."
    if re.search(
        r"\bwhat\s+(?:are|is)\s+(?:your|you)\s+limitations?\b"
        r"|\bwhat\s+(?:are|is)\s+your\s+limits\b"
        r"|\bwhat\s+can't\s+you\s+do\b",
        text,
    ):
        return (
            "I'm Jarvis, running on local Ollama models. I can chat, help with code "
            "and writing, open supported apps or websites, and look up facts when web "
            "search returns useful sources. I can't inspect files on your device unless "
            "you provide their contents, and I can be wrong or unable to verify an "
            "answer when reliable sources aren't available."
        )
    return None


def _is_research_failure(reply):
    return reply.startswith(RESEARCH_FAILURE_PREFIXES)


def reset():
    """Forget the current conversation (short-term memory only)."""
    conversation.clear()


def _history_text(reply):
    """Source links are for the user, not the model, so keep them out of history."""
    return reply.split(SOURCES_MARKER, 1)[0]


def _friendly_error(error):
    if isinstance(error, ProviderTimeout):
        return f"{error} Try a shorter request, or ask again in a moment."
    if isinstance(error, (ProviderUnavailable, ModelNotFound)):
        return str(error)
    if isinstance(error, ProviderError):
        return f"The AI engine reported a problem: {error}"
    return (
        f"Something unexpected went wrong ({type(error).__name__}: {error}). "
        "The request did not finish."
    )


def _answer(user_text, status):
    reply = local_file_access_reply(user_text)
    if reply is not None:
        return reply
    reply = _local_identity_reply(user_text)
    if reply is not None:
        return reply

    decision = route(user_text)
    tool = decision["tool"]
    args = decision["args"]

    if tool == "open_app":
        return open_app(args.get("name", ""))
    if tool == "open_url":
        return open_url(args.get("url", ""))

    plan = decision.get("plan", {})
    if plan.get("needs_facts"):
        from web_research import research

        return research(user_text, status=status, plan=plan)

    return llm.chat(conversation.build(), plan=plan)


def handle(user_text, status=print):
    user_text = str(user_text).strip()
    if not user_text:
        return "Type a request and I'll get to it."

    conversation.add_user(user_text)
    try:
        reply = _answer(user_text, status)
    except Exception as error:  # every failure becomes a message, never a crash
        conversation.messages.pop()  # forget the unanswered question
        return _friendly_error(error)

    if _is_research_failure(reply):
        conversation.messages.pop()  # don't remember a failed lookup as an answer
        return reply

    conversation.add_assistant(_history_text(reply))
    return reply


if __name__ == "__main__":
    from auth import require_login

    if not require_login():
        raise SystemExit(1)

    print("Loading AI models before accepting requests...")
    try:
        llm.warmup_models()
    except ProviderError as error:
        print(f"Model warm-up failed: {error}")

    print("Jarvis ready. Type /new for a fresh conversation, 'quit' to exit.\n")
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text.lower() in ("quit", "exit"):
            break
        if text.lower() == "/new":
            reset()
            print("Jarvis: Fresh start.\n")
            continue
        if not text:
            continue
        print("Jarvis:", handle(text), "\n")