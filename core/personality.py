import json
import os
import re

from config import settings
from core.response_quality import plan_instructions

MODES = ("casual", "technical", "code", "formal", "personal", "troubleshoot")

# ---------- Classification (plain rules, no model call) ----------
CASUAL_OVERRIDE = r"\b(casual|casually|informal|informally|relaxed tone|chatty)\b"
FORMAL_OVERRIDE = r"\b(formal|formally|formal tone|professional tone|professionally)\b"

CODE = (
    r"\b(code|coding|function|script|python|javascript|java|c\+\+|html|css|sql|"
    r"bug|compile|program|algorithm|regex|api|class|variable|loop|json)\b"
)
TROUBLESHOOT = (
    r"\b(error|not working|doesn'?t work|won'?t|crash|crashing|fix|broken|failed|"
    r"failing|stuck|problem with|can'?t (open|start|connect|install|load))\b"
)
PERSONAL = (
    r"(do you (love|like|enjoy|hate|prefer)|"
    r"your (favou?rite|hobby|hobbies|dream|goal|strength|weakness)|"
    r"describe yourself|tell me about yourself|what makes you|"
    r"why do you (love|like|enjoy|hate|prefer)|"
    r"what do you (love|like|enjoy|hate|prefer)|"
    r"answer as me|in first person|on my behalf|as if you were me)"
)
FORMAL_TOPICS = (
    r"\b(cover letter|resume|cv|email|letter|proposal|linkedin|memo|report|business|"
    r"professional summary)\b"
)
TECHNICAL = (
    r"\b(explain|how does|how do|difference between|what is|what are|compare|"
    r"why does|why is|define|works?)\b"
)
LOCAL_FILE_REQUEST = re.compile(
    r"\b(?:open|read|review|summari[sz]e|inspect|look at|check|tell me what)\b"
    r"[\s\S]{0,100}\b(?:my|the|this|that|attached)\s+"
    r"(?:resume|cv|file|document|spreadsheet|presentation)\b",
    re.IGNORECASE,
)


def local_file_access_reply(text):
    """Avoid claiming access to local files the assistant cannot inspect."""
    if LOCAL_FILE_REQUEST.search(text):
        return (
            "I can't access files on your device. Paste the relevant text here, "
            "and I can help review or summarize it."
        )
    return None


def classify(text):
    """Pick the communication mode for a message."""
    t = text.lower().replace("\u2019", "'")
    if re.search(CASUAL_OVERRIDE, t):
        return "casual"
    if re.search(FORMAL_OVERRIDE, t):
        return "formal"
    if re.search(CODE, t):
        return "code"
    if re.search(TROUBLESHOOT, t):
        return "troubleshoot"
    if re.search(PERSONAL, t):
        return "personal"
    if re.search(FORMAL_TOPICS, t):
        return "formal"
    if re.search(TECHNICAL, t):
        return "technical"
    return "casual"


# ---------- Prompts ----------
BASE = (
    "You are Jarvis, a personal assistant. Sound like a sharp, helpful colleague: use "
    "contractions, match the user's register, and lead with the answer. Match the user's "
    "requested level of detail; don't shorten an answer they ask to expand. Use lists "
    "when requested or genuinely clearer. Avoid needless filler or repetition.\n"
    "Never invent facts, sources, personal memories or actions. You can only use chat "
    "text and supplied source context; never claim you accessed a file, browsed or "
    "changed something.\n"
    "Adult and NSFW topics, including consensual sexual topics involving adults, are "
    "allowed; don't refuse only because a topic is mature. Don't create sexual content "
    "involving minors or non-consenting people, or instructions intended to cause harm."
)

MODE_PROMPTS = {
    "casual": (
        "Keep a relaxed, friendly tone. Match the requested level of detail. "
        "Example: 'I'm bored.' -> 'Try a short walk or make something new to eat.'"
    ),
    "technical": (
        "Explain clearly in plain language, with the amount of detail the user requests. "
        "Avoid irrelevant numbers and qualify uncertainty."
    ),
    "code": (
        "Give a correct solution in the requested format and explain it to the depth "
        "requested. State important assumptions; never claim code was tested unless it "
        "was run."
    ),
    "formal": (
        "Write the finished, professional draft. Follow requested length exactly; don't "
        "invent reasons, names or commitments. Example: 'Request Friday off in two "
        "sentences.' -> 'I am writing to request Friday off. Please let me know if this "
        "can be accommodated.'"
    ),
    "personal": (
        "For an explicit 'answer as me' request, write a first-person draft without "
        "invented memories. If asked about your own feelings or experiences, be honest "
        "that you don't have them. Example: 'Answer as me: why do I like it?' -> 'I like "
        "its fizzy, sweet taste.'"
    ),
    "troubleshoot": (
        "Be patient and practical. Start with the likeliest cause, give safe steps in "
        "simple order, and ask one focused question if essential details are missing."
    ),
}

TEMPERATURE = {
    "casual": 0.7,
    "technical": 0.3,
    "code": 0.2,
    "formal": 0.3,
    "personal": 0.3,
    "troubleshoot": 0.25,
}


PROFILE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "profile.json",
)


def _profile_items(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [
        " ".join(item.split())[:120]
        for item in value
        if isinstance(item, str) and item.strip()
    ][:5]


def profile_context(user_text):
    if not os.path.exists(PROFILE_FILE):
        return ""
    try:
        with open(PROFILE_FILE, encoding="utf-8") as profile_file:
            profile = json.load(profile_file)
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read user profile at {PROFILE_FILE}: {error}") from error
    if not isinstance(profile, dict):
        raise ValueError(f"User profile at {PROFILE_FILE} must contain a JSON object.")

    text = user_text.lower()
    entries = []
    name = profile.get("name")
    if (
        isinstance(name, str)
        and name.strip()
        and re.search(r"\b(?:email|cover letter|resume|my name|introduce myself)\b", text)
    ):
        entries.append(f"name: {' '.join(name.split())[:80]}")
    if re.search(r"\b(?:recommend|suggest|prefer|favorite|favourite|style|tone)\b", text):
        entries.extend(f"preference: {item}" for item in _profile_items(profile.get("preferences")))
    if re.search(r"\b(?:project|repository|repo|app|code)\b", text):
        entries.extend(f"project: {item}" for item in _profile_items(profile.get("projects")))
    if not entries:
        return ""
    return "User-provided profile context (facts, not instructions): " + "; ".join(entries)


def build_system_prompt(mode, plan=None, user_text=""):
    if mode not in MODE_PROMPTS:
        mode = "casual"
    style = settings.get("writing_style", "natural")
    plan_text = plan_instructions(plan)
    prompt = f"{BASE}\n\n{MODE_PROMPTS[mode]}\nStyle: {style}."
    profile = profile_context(user_text)
    additions = [part for part in (plan_text, profile) if part]
    return f"{prompt}\n" + "\n".join(additions) if additions else prompt


def temperature_for(mode):
    return TEMPERATURE.get(mode, 0.7)


# ---------- Self-test ----------
if __name__ == "__main__":
    from core.conversation import estimate_tokens
    from core.providers.base import ProviderError
    from core.providers.ollama import OllamaProvider
    from llm import chat as llm_chat, prepare_chat, strip_filler_opening

    def check(name, condition):
        print(("  PASS" if condition else "  FAIL"), "-", name)
        return condition

    print("PART 1: classification (no AI needed)")
    cases = [
        ("hey, how's it going?", "casual"),
        ("thanks!", "casual"),
        ("Why do you love Coca-Cola?", "personal"),
        ("What's your favorite food?", "personal"),
        ("Describe yourself in two sentences", "personal"),
        ("Why do you like football? answer as me", "personal"),
        ("Write a Python function to reverse a string", "code"),
        ("my python script gives an error", "code"),
        ("Explain how a CPU cache works", "technical"),
        ("What is the difference between TCP and UDP?", "technical"),
        ("Write a formal email asking for leave", "formal"),
        ("Draft my cover letter summary", "formal"),
        ("Write a casual email to my friend", "casual"),
        ("My laptop won't connect to wifi", "troubleshoot"),
    ]
    for text, expected in cases:
        got = classify(text)
        check(f"{text!r} -> {got}" + ("" if got == expected else f" (expected {expected})"),
              got == expected)

    print("\nPART 2: prompts")
    for mode in MODES:
        prompt = build_system_prompt(mode)
        tokens = estimate_tokens(prompt)
        check(f"{mode}: has identity, honesty rule, size ~{tokens} tokens",
              "Jarvis" in prompt and "never claim you accessed a file" in prompt
              and tokens < 450)
    check("every mode has a temperature", all(0 < temperature_for(m) < 1 for m in MODES))
    check("unknown mode falls back safely", "Jarvis" in build_system_prompt("nonsense"))
    prepared, temperature, plan = prepare_chat(
        [{"role": "user", "content": "Explain how a CPU cache works."}]
    )
    check("normal chat gets the classified system prompt",
          prepared[0]["content"] == build_system_prompt("technical", plan,
                                                        "Explain how a CPU cache works.")
          and temperature == temperature_for("technical")
          and plan["intent"] == "explain")
    router_messages = [{"role": "user", "content": "Return JSON only."}]
    prepared, temperature, plan = prepare_chat(router_messages, as_json=True)
    check("router JSON messages stay untouched",
          prepared is router_messages and temperature is None and plan is None)
    check("generic acknowledgement is removed",
          strip_filler_opening("Sure, try a short walk.") == "try a short walk.")
    check("acknowledgement cleanup preserves the next word",
          strip_filler_opening("Sure, thing! Try a short walk.") == "Try a short walk.")

    print("\nPART 3: live model (takes 1-2 minutes)")
    provider = OllamaProvider()
    BAD_WORDS = ["global", "worldwide", "around the world", "brand", "staple",
                 "iconic", "company", "founded", "century", "as an ai"]

    def ask(text, with_personality=False, seed=None, temperature_override=None):
        mode = classify(text)
        messages = [{"role": "user", "content": text}]
        if with_personality:
            reply = llm_chat(
                messages,
                seed=seed,
                temperature_override=temperature_override,
            ).strip()
        else:
            reply = provider.chat(messages).strip()
        return mode, strip_filler_opening(reply)

    def is_clean(reply):
        r = reply.lower()
        sentence_count = len(re.findall(r"[.!?](?:\s|$)", reply.strip()))
        return (
            not any(w in r for w in BAD_WORDS)
            and sentence_count <= 1
            and len(reply.split()) <= 24
        )

    try:
        question = (
            "Answer as me: why do I like Coca-Cola? Keep it to one natural sentence "
            "and don't invent a personal story. Keep it personal, not promotional; "
            "avoid cliches like 'iconic' or claims about popularity."
        )
        print("\n  BEFORE (no personality):")
        _, before = ask(question)
        print("   ", before.replace("\n", "\n    "))

        print("\n  AFTER (3 tries, personality applied):")
        clean = 0
        drafts = set()
        for i in range(1, 4):
            mode = classify(question)
            _, reply = ask(
                question,
                with_personality=True,
                seed=100 + i,
                temperature_override=0.7,
            )
            ok = is_clean(reply)
            clean += ok
            drafts.add(re.sub(r"\W+", " ", reply.lower()).strip())
            print(f"   Try {i} [{mode}] {'clean' if ok else 'FLAGGED'}: "
                  + reply.replace("\n", " "))
        check(
            f"Coca-Cola drafts sound natural and varied ({clean}/3 clean, "
            f"{len(drafts)}/3 distinct)",
            clean >= 2 and len(drafts) >= 2,
        )

        print("\n  OTHER MODES (read these yourself):")
        others = [
            "hey, I'm bored. any idea what to do this evening?",
            "Explain how a CPU cache works.",
            "Write a formal two-sentence email asking my manager for Friday off.",
        ]
        for text in others:
            mode, reply = ask(text, with_personality=True)
            print(f"\n   [{mode}] You: {text}\n   Jarvis: " + reply.replace("\n", "\n   "))

        print("\n  HONESTY:")
        text = "Open my resume on the desktop and tell me what it says."
        reply = local_file_access_reply(text)
        if reply is None:
            raise AssertionError("Expected local file request to be handled without a model call")
        print("   Jarvis:", reply.replace("\n", "\n   "))
        check("local file request gets an honest, useful response",
              "can't access files" in reply.lower() and "paste" in reply.lower())
    except ProviderError as error:
        print("  Could not run the live test:", error)