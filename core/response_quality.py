import re


NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
NUMBER = r"(?:\d{1,4}|one|two|three|four|five|six|seven|eight|nine|ten)"
FACTUAL_CUES = re.compile(
    r"\b(?:news|population|estimate|statistics|price of|cost of|weather|"
    r"forecast|rain|snow|"
    r"election results?|exchange rate|capital of|currency of|founder of|"
    r"version of|latest version|current version|score of|final score|"
    r"what(?:'s| is) (?:the )?score|who won|who beat|what date|date of|"
    r"when (?:did|was|were|is|are)|how much|how many|according to|"
    r"cite sources?|verify)\b"
    r"|\bwho(?:\s+is|['’]s)\s+(?:the\s+)?(?:current\s+)?"
    r"(?:ceo|chief executive officer|president|prime minister|mayor|"
    r"governor|chairperson|chairman|owner)\s+of\b"
    r"|\b(?:current\s+)?(?:ceo|chief executive officer|president|"
    r"prime minister|mayor|governor|chairperson|chairman|owner)\s+of\b"
    r"|\bwho(?:\s+is|['’]s)\s+(?:currently\s+)?(?:running|leading)\b"
    r"|\b(?:current|currently|latest|recent|today|yesterday|now)\b"
    r".{0,48}\b(?:news|population|weather|price|cost|score|election|"
    r"results|statistics|estimate|version|president|prime minister|ceo)\b",
    re.IGNORECASE,
)
EMAIL_SIGNOFF = re.compile(
    r"^\s*(?:sincerely|best regards|kind regards|regards|best|respectfully|"
    r"yours(?: sincerely| faithfully)?)\b",
    re.IGNORECASE | re.MULTILINE,
)
ALLOWED_TONES = {"casual", "friendly", "formal", "professional", "technical", "warm"}
TONE_ORDER = ("professional", "formal", "technical", "casual", "friendly", "warm")
ALLOWED_FORMATS = {"bullets", "numbered"}
ALLOWED_INTENTS = {
    "chat",
    "code",
    "explain",
    "other",
    "troubleshoot",
    "write_email",
    "write_text",
}


class NormalizedPlan(dict):
    pass


def _number(value):
    value = value.lower()
    return NUMBER_WORDS.get(value, int(value) if value.isdigit() else None)


def needs_factual_sources(text):
    """Detect common fact-seeking requests without treating 'latest' alone as factual."""
    lowered = text.strip().lower()
    if re.match(
        r"^(?:write|draft|compose|rewrite)\b.*\b(?:email|letter|message|text)\b",
        lowered,
    ):
        return False
    return bool(FACTUAL_CUES.search(lowered))


def extract_constraints(text):
    """Extract explicit, measurable constraints without asking a model."""
    constraints = {}
    lowered = text.lower()

    max_sentences = re.search(
        rf"\b(?:at most|no more than|up to|maximum of|max|under|fewer than|less than)"
        rf"\s+({NUMBER})\s+sentences?\b",
        lowered,
    )
    exact_sentences = re.search(
        rf"\bexactly\s+({NUMBER})\s+sentences?\b"
        rf"|\b(?:in|within|write|answer in|reply in|keep it to)\s+({NUMBER})\s+sentences?\b"
        rf"|\b({NUMBER})-sentences?\b",
        lowered,
    )
    if max_sentences:
        value = _number(max_sentences.group(1))
        if re.search(r"\b(?:under|fewer than|less than)\b", max_sentences.group(0)):
            value = max(1, value - 1)
        constraints["max_sentences"] = value
    if exact_sentences:
        value = next(group for group in exact_sentences.groups() if group)
        constraints["exact_sentences"] = _number(value)
    elif not max_sentences:
        standalone_sentences = re.search(rf"\b({NUMBER})\s+sentences?\b", lowered)
        if standalone_sentences:
            constraints["exact_sentences"] = _number(standalone_sentences.group(1))

    max_words = re.search(
        rf"\b(?:under|fewer than|less than)\s+({NUMBER})\s+words?\b",
        lowered,
    )
    bounded_words = re.search(
        rf"\b(?:at most|no more than|up to|maximum of|max)\s+({NUMBER})\s+words?\b",
        lowered,
    )
    exact_words = re.search(rf"\bexactly\s+({NUMBER})\s+words?\b", lowered)
    if max_words:
        constraints["max_words"] = max(1, _number(max_words.group(1)) - 1)
    elif bounded_words:
        constraints["max_words"] = _number(bounded_words.group(1))
    if exact_words:
        value = _number(exact_words.group(1))
        constraints["exact_words"] = value
        constraints["max_words"] = value

    if re.search(r"\b(bullet points?|bulleted lists?|bullet lists?|bullets)\b", lowered):
        constraints["format"] = "bullets"
    elif re.search(r"\b(numbered list|numbered points)\b", lowered):
        constraints["format"] = "numbered"

    for tone in TONE_ORDER:
        if re.search(rf"\b{tone}\b", lowered):
            constraints["tone"] = tone
            break
    if re.search(r"\bemail\b", lowered):
        constraints["email"] = True

    return constraints


def normalize_plan(plan, user_text):
    """Keep safe planner fields; accept length limits only when the user states them."""
    if isinstance(plan, NormalizedPlan):
        return plan

    plan = plan if isinstance(plan, dict) else {}
    raw_constraints = plan.get("constraints")
    raw_constraints = raw_constraints if isinstance(raw_constraints, dict) else {}
    constraints = {}

    explicit = extract_constraints(user_text)
    tone = raw_constraints.get("tone")
    if isinstance(tone, str) and tone.lower() in ALLOWED_TONES:
        constraints["tone"] = tone.lower()
    output_format = raw_constraints.get("format")
    if isinstance(output_format, str) and output_format.lower() in ALLOWED_FORMATS:
        constraints["format"] = output_format.lower()
    if raw_constraints.get("email") is True:
        constraints["email"] = True

    constraints.update(explicit)
    intent = plan.get("intent", "")
    if not isinstance(intent, str) or not re.fullmatch(r"[a-z_]{1,32}", intent.lower()):
        intent = ""
    intent = intent.lower()
    if intent not in ALLOWED_INTENTS:
        intent = ""
    if intent == "write_email":
        constraints["email"] = True
    if constraints.get("email"):
        intent = "write_email"
    elif not intent:
        lowered = user_text.lower()
        if re.search(r"\b(?:python|javascript|function|script|code|program)\b", lowered):
            intent = "code"
        elif re.search(r"\b(?:error|not working|broken|crash|won't|doesn't work)\b", lowered):
            intent = "troubleshoot"
        elif re.search(r"\b(?:write|draft|compose|create)\b", lowered):
            intent = "write_text"
        elif re.search(r"\b(?:explain|what is|what are|how does|compare|difference between)\b", lowered):
            intent = "explain"
        else:
            intent = "chat"

    return NormalizedPlan({
        "intent": intent,
        "constraints": constraints,
        "needs_facts": plan.get("needs_facts") is True or needs_factual_sources(user_text),
        "risky": plan.get("risky") is True,
        "complex": plan.get("complex") is True,
    })


def plan_instructions(plan):
    plan = plan if isinstance(plan, dict) else {}
    constraints = plan.get("constraints", {})
    instructions = []
    intent = plan.get("intent")
    if intent and intent != "other":
        instructions.append(f"Task: {intent.replace('_', ' ')}.")

    exact_sentences = constraints.get("exact_sentences")
    max_sentences = constraints.get("max_sentences")
    sentence_scope = " in the email body" if constraints.get("email") else ""
    if exact_sentences:
        instructions.append(f"Use exactly {exact_sentences} sentences{sentence_scope}.")
    elif max_sentences:
        instructions.append(
            f"Use no more than {max_sentences} sentences{sentence_scope}."
        )
    exact_words = constraints.get("exact_words")
    max_words = constraints.get("max_words")
    if exact_words:
        instructions.append(f"Use exactly {exact_words} words.")
    elif max_words is not None:
        instructions.append(f"Use no more than {max_words} words.")
    if constraints.get("tone"):
        instructions.append(f"Tone: {constraints['tone']}.")
    if constraints.get("format") == "bullets":
        instructions.append("Use bullet points.")
    elif constraints.get("format") == "numbered":
        instructions.append("Use a numbered list.")
    if plan.get("needs_facts"):
        instructions.append(
            "Use only the supplied sources; say when they do not support an answer."
        )
    if plan.get("risky"):
        instructions.append("Be cautious and explicit about uncertainty; do not guess.")
    if plan.get("complex"):
        instructions.append("Address each requested part in a clear order.")
    if constraints.get("email"):
        instructions.append("Include a greeting and one sign-off.")
    return " ".join(instructions)


def _email_body(reply):
    body = []
    for line in reply.splitlines():
        value = line.strip()
        if not value or re.match(r"^(?:subject:|dear\b|hello\b|hi\b)", value, re.I):
            continue
        if EMAIL_SIGNOFF.match(value):
            continue
        if re.fullmatch(r"\[[^\]]+\]", value):
            continue
        body.append(value)
    return " ".join(body)


def _sentences(text):
    text = re.sub(r"(?m)^\s*(?:[-*]|\d+[.)])\s+", "", text.strip())
    return [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+|[\r\n]+", text)
        if part.strip()
    ]


def _word_count(text):
    return len(re.findall(r"\b[\w'-]+\b", text))


def validate_reply(reply, plan):
    """Return measurable response defects for a single targeted retry."""
    constraints = plan.get("constraints", {})
    email = plan.get("intent") == "write_email" or constraints.get("email") is True
    body = _email_body(reply) if email else reply
    sentences = _sentences(body)
    words = _word_count(reply)
    issues = []

    exact_sentences = constraints.get("exact_sentences")
    max_sentences = constraints.get("max_sentences")
    if exact_sentences and len(sentences) != exact_sentences:
        issues.append("sentence_count")
    elif max_sentences and len(sentences) > max_sentences:
        issues.append("too_many_sentences")

    exact_words = constraints.get("exact_words")
    max_words = constraints.get("max_words")
    if exact_words and words != exact_words:
        issues.append("word_count")
    elif max_words is not None and words > max_words:
        issues.append("too_many_words")

    if constraints.get("format") in ALLOWED_FORMATS:
        marker = r"^\s*(?:[-*]\s+|\d+[.)]\s+)"
        if len(re.findall(marker, reply, re.MULTILINE)) < 2:
            issues.append("list_format")

    if email:
        if not re.search(r"(?im)^\s*(?:dear|hello|hi)\b", reply):
            issues.append("email_greeting")
        if not EMAIL_SIGNOFF.search(reply):
            issues.append("email_signoff")

    normalized_sentences = []
    for item in sentences:
        normalized = re.sub(r"\W+", " ", item.lower()).strip()
        if normalized:
            normalized_sentences.append(normalized)
    if len(normalized_sentences) != len(set(normalized_sentences)):
        issues.append("repetition")
    if re.search(r"\b(?:I remember|last time we|as I said before)\b", reply, re.I):
        issues.append("invented_memory")
    if re.search(
        r"\b(?:I|I've|I have)\s+(?:opened|read|saved|checked|browsed|changed|"
        r"sent|downloaded|updated|created)\b",
        reply,
        re.I,
    ):
        issues.append("unsupported_action")
    if re.match(r"^\s*as an ai(?: language model)?\b", reply, re.I):
        issues.append("ai_disclaimer")
    if plan.get("needs_facts") and not re.search(r"\[\d+\]", reply):
        issues.append("missing_citations")
    return issues


def correction_instruction(issues, plan):
    constraints = plan.get("constraints", {})
    fixes = []
    if "sentence_count" in issues:
        scope = " in the email body" if constraints.get("email") else ""
        fixes.append(f"Use exactly {constraints['exact_sentences']} sentences{scope}.")
    if "too_many_sentences" in issues:
        scope = " in the email body" if constraints.get("email") else ""
        fixes.append(f"Use no more than {constraints['max_sentences']} sentences{scope}.")
    if "word_count" in issues:
        fixes.append(f"Use exactly {constraints['exact_words']} words.")
    if "too_many_words" in issues:
        fixes.append(f"Use no more than {constraints['max_words']} words.")
    if "list_format" in issues:
        fixes.append("Format the answer as the requested list.")
    if "email_greeting" in issues or "email_signoff" in issues:
        fixes.append("Include a suitable email greeting and sign-off.")
    if "repetition" in issues:
        fixes.append("Remove repeated sentences and ideas.")
    if "invented_memory" in issues:
        fixes.append("Remove any personal memory or history you cannot verify.")
    if "unsupported_action" in issues:
        fixes.append("Remove any claim that you performed an action or accessed a file.")
    if "ai_disclaimer" in issues:
        fixes.append("Answer directly without an AI disclaimer.")
    if "missing_citations" in issues:
        fixes.append("Cite the supplied sources using their [number] labels.")
    return "Rewrite the draft to fix only these issues: " + " ".join(fixes)


def remove_repeated_sentences(reply):
    seen_lines = set()
    lines = []
    for line in reply.splitlines():
        normalized = re.sub(r"\W+", " ", line.lower()).strip()
        if normalized and normalized in seen_lines:
            continue
        if normalized:
            seen_lines.add(normalized)
        lines.append(line)
    reply = "\n".join(lines)

    parts = re.split(r"(?<=[.!?])(\s+)", reply.strip())
    output = []
    seen = set()
    for index in range(0, len(parts), 2):
        sentence = parts[index]
        normalized = re.sub(r"\W+", " ", sentence.lower()).strip()
        if not normalized or normalized in seen:
            continue
        if output:
            output.append(parts[index - 1] if index else " ")
        output.append(sentence)
        seen.add(normalized)
    return "".join(output)


def clean_email_reply(reply):
    lines = [line for line in reply.splitlines() if line.strip() not in {"---", "***"}]
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if re.match(r"^\s*(?:subject:|dear\b|hello\b|hi\b)", line, re.I)
        ),
        None,
    )
    if start is not None:
        lines = lines[start:]

    closing = next(
        (index for index, line in enumerate(lines) if EMAIL_SIGNOFF.match(line)),
        None,
    )
    if closing is not None:
        signature = []
        for line in lines[closing + 1:]:
            value = line.strip()
            if not value:
                continue
            if EMAIL_SIGNOFF.match(value):
                break
            signature.append(line)
            break
        lines = lines[:closing + 1] + signature
    return "\n".join(lines).strip()


def truncate_reply(reply, plan):
    """Apply deterministic sentence, word, and list constraints."""
    constraints = plan.get("constraints", {})
    email = plan.get("intent") == "write_email" or constraints.get("email") is True
    max_sentences = constraints.get("exact_sentences") or constraints.get("max_sentences")
    if max_sentences:
        if email:
            lines = reply.splitlines()
            prefix = []
            body_lines = []
            suffix = []
            body_started = False
            body_ended = False
            for line in lines:
                value = line.strip()
                is_header = not value or re.match(
                    r"^(?:subject:|dear\b|hello\b|hi\b)", value, re.I
                )
                is_signoff = EMAIL_SIGNOFF.match(value)
                if not body_started and is_header:
                    prefix.append(line)
                elif not body_ended and is_signoff:
                    body_ended = True
                    suffix.append(line)
                elif body_ended:
                    suffix.append(line)
                else:
                    body_started = True
                    body_lines.append(line)
            body_text = " ".join(line.strip() for line in body_lines if line.strip())
            body_sentences = _sentences(body_text)
            if len(body_sentences) > max_sentences:
                body_text = " ".join(body_sentences[:max_sentences])
                parts = [part for part in ("\n".join(prefix).strip(), body_text,
                                            "\n".join(suffix).strip()) if part]
                reply = "\n\n".join(parts)
        else:
            sentences = _sentences(reply)
            if len(sentences) > max_sentences:
                reply = " ".join(sentences[:max_sentences])

    max_words = constraints.get("exact_words") or constraints.get("max_words")
    if max_words is not None and _word_count(reply) > max_words:
        tokens = list(re.finditer(r"\S+", reply))
        reply = reply[:tokens[max_words - 1].end()].rstrip(" ,;:")
        if reply and reply[-1] not in ".!?":
            reply += "."

    output_format = constraints.get("format")
    marker = r"^\s*(?:[-*]\s+|\d+[.)]\s+)"
    if output_format in ALLOWED_FORMATS and len(
        re.findall(marker, reply, re.MULTILINE)
    ) < 2:
        lines = [line.strip() for line in reply.splitlines() if line.strip()]
        if len(lines) < 2:
            lines = [part for part in _sentences(reply) if part]
        prefix = "- " if output_format == "bullets" else "1. "
        reply = "\n".join(
            (prefix if output_format == "bullets" else f"{index}. ") + line
            for index, line in enumerate(lines, 1)
        )
    return reply


def repair_reply(reply, plan, issues):
    """Fix response defects deterministically when the draft contains enough content."""
    if "repetition" in issues and plan.get("intent") != "code":
        reply = remove_repeated_sentences(reply)

    if any(issue in issues for issue in (
        "sentence_count",
        "too_many_sentences",
        "word_count",
        "too_many_words",
        "list_format",
    )):
        reply = truncate_reply(reply, plan)

    if "email_greeting" in issues or "email_signoff" in issues:
        lines = reply.splitlines()
        if "email_greeting" in issues:
            greeting = "Dear [Recipient's Name],"
            subject_index = next(
                (index for index, line in enumerate(lines)
                 if re.match(r"^\s*subject:", line, re.I)),
                None,
            )
            if subject_index is None:
                while lines and not lines[0].strip():
                    lines.pop(0)
                lines = [greeting, ""] + lines
            else:
                insert_at = subject_index + 1
                while insert_at < len(lines) and not lines[insert_at].strip():
                    insert_at += 1
                lines[insert_at:insert_at] = ["", greeting, ""]

        if "email_signoff" in issues:
            while lines and not lines[-1].strip():
                lines.pop()
            lines.extend(["", "Best regards,", "[Your Name]"])

        reply = "\n".join(lines).strip()

    return reply


def score_reply(reply, plan):
    return len(validate_reply(reply, plan))
