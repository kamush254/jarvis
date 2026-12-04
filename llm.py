
import re

from config import settings
from core.providers.ollama import OllamaProvider

from core.response_quality import (
    clean_email_reply,
    correction_instruction,
    normalize_plan,
    remove_repeated_sentences,
    repair_reply,
    score_reply,
    truncate_reply,
    validate_reply,
)

# Names now come from settings.json. These stay only so older scripts still import.
OLLAMA_URL = settings.get("model.url") + "/api/chat"
ROUTER_MODEL = settings.get("models.router.name")
CHAT_MODEL = settings.get("models.writer.name")

_provider = OllamaProvider()


def strip_filler_opening(reply):
    """Remove generic openers that add no meaning."""
    stripped = re.sub(
        r"^\s*(?:sure,\s*thing|sure thing|sure|certainly|of course|great question)"
        r"[,!.:]\s+(?=\S)",
        "",
        reply,
        count=1,
        flags=re.IGNORECASE,
    )
    stripped = re.sub(
        r"^\s*as an ai(?: language model)?[,!.:]?\s*",
        "",
        stripped,
        count=1,
        flags=re.IGNORECASE,
    )
    if stripped != reply and stripped[:1].islower():
        stripped = stripped[0].upper() + stripped[1:]
    return stripped


def prepare_chat(messages, as_json=False, plan=None):
    """Apply response style only to normal chat, not structured router requests."""
    if as_json:
        return messages, None, None

    from core.personality import build_system_prompt, classify, temperature_for

    latest_user = next(
        (str(message.get("content", "")) for message in reversed(messages)
         if message.get("role") == "user"),
        "",
    )
    plan = normalize_plan(plan, latest_user)
    mode = classify(latest_user)
    system_prompts = [
        str(message.get("content", ""))
        for message in messages
        if message.get("role") == "system" and message.get("content")
    ]
    system_prompt = "\n\n".join(
        [build_system_prompt(mode, plan, latest_user), *system_prompts]
    )
    chat_messages = [{"role": "system", "content": system_prompt}]
    chat_messages.extend(
        dict(message) for message in messages if message.get("role") != "system"
    )
    return chat_messages, temperature_for(mode), plan


def _request(messages, role, options, as_json=False):
    """role is 'router' or 'writer'. Model, context and keep-alive come from settings."""
    spec = settings.get(f"models.{role}", {}) or {}
    return _provider.chat(
        messages,
        json_mode=as_json,
        model=spec.get("name"),
        options=options,
        context=spec.get("context_tokens"),
        keep_alive=spec.get("keep_alive"),
    )


def warmup_models():
    """Load both models before the interactive assistant accepts its first request."""
    _request(
        [
            {"role": "system", "content": "Return a JSON object with ready set to true."},
            {"role": "user", "content": "Ready?"},
        ],
        "router",
        {"temperature": 0.0, "num_predict": 16},
        as_json=True,
    )
    _request(
        [{"role": "user", "content": "Reply with one word: ready."}],
        "writer",
        {"temperature": 0.0, "num_predict": 1},
    )


def _latest_user_text(messages):
    return next(
        (str(message.get("content", "")) for message in reversed(messages)
         if message.get("role") == "user"),
        "",
    )


def chat(messages, as_json=False, plan=None, temperature_override=None, seed=None):
    if as_json:
        return _request(
            messages,
            "router",
            {"temperature": 0.1, "repeat_penalty": 1.1},
            as_json=True,
        )

    user_text = _latest_user_text(messages)
    from core.personality import local_file_access_reply

    capability_reply = local_file_access_reply(user_text)
    if capability_reply:
        return capability_reply

    prepared, temperature, plan = prepare_chat(messages, plan=plan)
    options = {
        "temperature": temperature if temperature_override is None else temperature_override,
        "repeat_penalty": 1.1,
        "num_predict": -1,
    }
    if seed is not None:
        options["seed"] = seed

    def generate(prompt_messages):
        reply = strip_filler_opening(
            _request(prompt_messages, "writer", options)
        ).strip()
        if plan.get("intent") == "write_email":
            reply = clean_email_reply(reply)
        if plan.get("intent") != "code":
            reply = remove_repeated_sentences(reply)
        return reply

    draft = generate(prepared)
    if plan.get("risky") or plan.get("complex"):
        alternative = generate(
            prepared + [{
                "role": "user",
                "content": "Write one different, concise draft that follows the same request.",
            }]
        )
        if score_reply(alternative, plan) < score_reply(draft, plan):
            draft = alternative

    issues = validate_reply(draft, plan)
    if issues:
        if "unsupported_action" in issues:
            return "I can't confirm that I performed that action."
        draft = repair_reply(draft, plan, issues)
        issues = validate_reply(draft, plan)
    if issues:
        retry_messages = prepared + [
            {"role": "assistant", "content": draft},
            {"role": "user", "content": correction_instruction(issues, plan)},
        ]
        draft = generate(retry_messages)
        issues = validate_reply(draft, plan)
        if "unsupported_action" in issues:
            return "I can't confirm that I performed that action."
        draft = repair_reply(draft, plan, issues)
    return draft
if __name__ == "__main__":
    print(chat([{"role": "user", "content": "Say hello in one short sentence."}]))