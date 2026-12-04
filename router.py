import json
import re
from urllib.parse import urlparse

import llm
from apps import APPS
from core.providers.base import ProviderError
from core.response_quality import normalize_plan

SYSTEM_PROMPT = """You are the router for a desktop assistant.
Read the user's message and reply with ONLY one JSON object. Do not include reasoning.
Every object must include tool, args, and a short plan:
{"tool":"chat","args":{},"plan":{"intent":"write_email","constraints":{"max_sentences":2,"tone":"professional"},"needs_facts":false,"risky":false,"complex":false}}
Use explicit constraints when present. needs_facts is true when an answer needs verified or current facts, including questions about current office-holders, prices, scores, dates, weather, or statistics. Factual questions, including population estimates and technical explanations, use tool "chat" with needs_facts true; never open a website to answer a question. Words like "latest" alone do not make a request factual (for example, "what's the latest I can submit this?"). risky is true for high-stakes advice. complex is true for requests that need careful multi-step work.

Tools:
1. open_app - open a desktop application. Known apps: APP_LIST
   Format: {"tool": "open_app", "args": {"name": "<app name>"}}
2. open_url - ONLY when the user explicitly names a website to open or visit.
   Format: {"tool": "open_url", "args": {"url": "<website>"}}
3. chat - EVERYTHING else: questions, facts, conversation, writing help.
   Questions are NEVER open_url. Never invent a website.
   Include a plan with the chat result.

Examples:
"open word" -> {"tool":"open_app","args":{"name":"word"},"plan":{"intent":"open_app","constraints":{},"needs_facts":false,"risky":false,"complex":false}}
"go to youtube.com" -> {"tool":"open_url","args":{"url":"youtube.com"},"plan":{"intent":"open_url","constraints":{},"needs_facts":false,"risky":false,"complex":false}}
"Write a professional two-sentence email asking for Friday off." -> {"tool":"chat","args":{},"plan":{"intent":"write_email","constraints":{"exact_sentences":2,"tone":"professional"},"needs_facts":false,"risky":false,"complex":false}}
"What is the latest news about electric cars?" -> {"tool":"chat","args":{},"plan":{"intent":"explain","constraints":{},"needs_facts":true,"risky":false,"complex":false}}
"What is the current population estimate of Tokyo?" -> {"tool":"chat","args":{},"plan":{"intent":"explain","constraints":{},"needs_facts":true,"risky":false,"complex":false}}
"""

SYSTEM_PROMPT = SYSTEM_PROMPT.replace("APP_LIST", ", ".join(APPS))
VALID_TOOLS = {"open_app", "open_url", "chat"}
CHAT = {"tool": "chat", "args": {}, "plan": {}}
POLITE = r"(?:(?:please|can you|could you|kindly)\s+)*"
APP_PATTERN = re.compile(
    rf"^\s*{POLITE}(?:open|launch|start|run)\s+(?:up\s+)?(?:the\s+)?(?:microsoft\s+|ms\s+)?"
    rf"(.+?)(?:\s+(?:app|application))?(?:\s+please)?\s*[.!?]*\s*$",
    re.IGNORECASE,
)
URL_PATTERN = re.compile(
    rf"^\s*{POLITE}(?:open|go to|visit|browse to|take me to)\s+"
    r"((?:https?://)?[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9\-]+)+(?:/\S*)?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
OPEN_VERB = re.compile(
    r"\b(?:open|launch|start|run|fire up|bring up|load)\b",
    re.IGNORECASE,
)
APP_ALIASES = {"calc": "calculator", "explorer": "file explorer"}
FILE_EXTENSIONS = {
    "txt", "doc", "docx", "pdf", "py", "md", "xls", "xlsx", "ppt", "pptx", "csv",
    "json", "exe", "zip", "png", "jpg", "jpeg", "gif", "mp3", "mp4", "js", "html",
}
SMALL_TALK = {
    "hi", "hello", "hey", "yo", "thanks", "thank you", "thx", "ok", "okay", "cool",
    "nice", "good morning", "good afternoon", "good evening", "good night",
    "how are you", "how's it going", "hows it going", "how is it going",
    "what's up", "whats up",
}


def url_is_trustworthy(url, user_text):
    """Only trust a URL if the site's name appears in what the user typed."""
    url = str(url).strip()
    if not url or " " in url:
        return False
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower()
    if "." not in host:
        return False
    if host.rsplit(".", 1)[-1] in FILE_EXTENSIONS:
        return False
    site_name = host.replace("www.", "").split(".")[0]
    return site_name in user_text.lower()


def app_is_trustworthy(name, user_text):
    """Trust an app only if the user used an opening word and named the app."""
    name = str(name).lower().strip()
    if not name or not OPEN_VERB.search(user_text):
        return False
    terms = {name} | {alias for alias, target in APP_ALIASES.items() if target == name}
    text = user_text.lower()
    return any(re.search(rf"\b{re.escape(term)}\b", text) for term in terms)


def _is_small_talk(user_text):
    text = user_text.lower().replace("\u2019", "'").replace("jarvis", " ")
    text = " ".join(re.sub(r"[^a-z' ]", " ", text).split())
    if text in SMALL_TALK:
        return True
    first, _, rest = text.partition(" ")
    return first in {"hi", "hello", "hey", "yo"} and rest in SMALL_TALK


def quick_route(user_text):
    """Decide obvious requests with plain rules and no model call. None asks the model."""
    text = str(user_text)

    match = APP_PATTERN.match(text)
    if match:
        name = match.group(1).strip().lower()
        name = APP_ALIASES.get(name, name)
        if name in APPS:
            return {"tool": "open_app", "args": {"name": name}, "plan": {}}

    match = URL_PATTERN.match(text)
    if match:
        url = match.group(1)
        host = urlparse(url if "://" in url else "https://" + url).netloc.lower()
        if host.rsplit(".", 1)[-1] not in FILE_EXTENSIONS:
            return {"tool": "open_url", "args": {"url": url}, "plan": {}}

    if _is_small_talk(text):
        return _chat_fallback(text)
    return None


def route(user_text):
    quick = quick_route(user_text)
    if quick:
        return quick
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_text},
    ]
    try:
        data = json.loads(llm.chat(messages, as_json=True))
        tool = data.get("tool")
        args = data.get("args")
        args = args if isinstance(args, dict) else {}
        if tool not in VALID_TOOLS:
            return _chat_fallback(user_text, data.get("plan"))
        if tool == "open_url" and not url_is_trustworthy(args.get("url", ""), user_text):
            return _chat_fallback(user_text, data.get("plan"))
        if tool == "open_app" and not app_is_trustworthy(args.get("name", ""), user_text):
            return _chat_fallback(user_text)
        plan = normalize_plan(data.get("plan"), user_text) if tool == "chat" else {}
        return {"tool": tool, "args": args, "plan": plan}
    except ProviderError:
        raise  # let the caller show the clear message instead of retrying blindly
    except Exception:
        return _chat_fallback(user_text)

def _chat_fallback(user_text, plan=None):
    return {
        "tool": "chat",
        "args": {},
        "plan": normalize_plan(plan, user_text),
    }


if __name__ == "__main__":
    tests = [
        "open word",
        "go to youtube.com",
        "open youtube",
        "what is the capital of Kenya?",
        "what is its population?",
        "who is the president of Kenya?",
        "write me a short poem",
    ]
    for text in tests:
        print(f"{text!r}  ->  {route(text)}")