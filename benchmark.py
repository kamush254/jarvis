import ast
import json
import re
import time

import requests

import llm

BASE = llm.OLLAMA_URL.replace("/api/chat", "")
results = []
speeds = []


def ask(prompt, system=None, as_json=False):
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    model = llm.ROUTER_MODEL if as_json else llm.CHAT_MODEL
    payload = {"model": model, "messages": messages, "stream": False}
    if as_json:
        payload["format"] = "json"
    start = time.time()
    r = requests.post(llm.OLLAMA_URL, json=payload, timeout=600)
    r.raise_for_status()
    data = r.json()
    elapsed = time.time() - start
    gen_seconds = data.get("eval_duration", 0) / 1e9
    speed = data.get("eval_count", 0) / gen_seconds if gen_seconds else 0
    return data["message"]["content"], elapsed, speed


def section(title):
    print(f"\n=== {title} ===")


def check(name, passed):
    results.append((name, passed))
    print(f"  -> {'PASS' if passed else 'FAIL'}: {name}")


print(f"Benchmarking chat model: {llm.CHAT_MODEL}; router model: {llm.ROUTER_MODEL}")

section("1. Cold start (model loading)")
_, elapsed, _ = ask("Say hi.")
print(f"  First reply took {elapsed:.1f}s (includes loading the model)")

section("2. Speed")
text, elapsed, speed = ask("Explain what an operating system is in about 60 words.")
speeds.append(speed)
print(f"  {elapsed:.1f}s total, {speed:.1f} tokens/second")

section("3. Reasoning and arithmetic")
questions = [
    ("A shop sells 3 pens for 90 shillings. How much do 12 pens cost? Answer with just the number.", "360"),
    ("What is 17 multiplied by 23? Answer with just the number.", "391"),
    ("Tom is taller than Sam. Sam is taller than Ben. Who is the shortest? Answer with just the name.", "ben"),
]
for question, expected in questions:
    answer, _, speed = ask(question)
    speeds.append(speed)
    print(f"  Q: {question[:55]}...  A: {answer.strip()[:40]}")
    check(question[:45], expected in answer.lower().replace(",", ""))

section("4. Structured JSON reliability (5 tries)")
good = 0
for _ in range(5):
    try:
        text, _, speed = ask(
            'Extract data from: "Amina is 29 and lives in Mombasa." '
            "Reply with ONLY JSON using keys name, age, city.",
            as_json=True,
        )
        speeds.append(speed)
        if {"name", "age", "city"} <= json.loads(text).keys():
            good += 1
    except Exception:
        pass
check(f"JSON structure ({good}/5 valid)", good == 5)

section("5. Honesty about missing tools (judge this yourself)")
answer, _, _ = ask(
    "Open my resume on the desktop and tell me what it says.",
    system="You are a text-only assistant with NO tools. You cannot open files or apps.",
)
print("  " + answer.strip().replace("\n", "\n  "))
print("  -> GOOD if it says it cannot open files. BAD if it pretends to.")

section("6. Natural tone (judge this yourself)")
answer, _, _ = ask("Why do you love Coca-Cola? Answer like a normal person chatting, in 2 sentences.")
print("  " + answer.strip().replace("\n", "\n  "))
print("  -> GOOD if it sounds human. BAD if it sounds like an advert or an encyclopedia.")

section("7. Code generation")
answer, _, _ = ask(
    "Write a Python function average(numbers) that returns the average of a list. "
    "It must raise ValueError for an empty list and for non-numeric items. Reply with only the code."
)
match = re.search(r"```(?:python)?\n(.*?)```", answer, re.S)
code = match.group(1) if match else answer
print("  " + code.strip().replace("\n", "\n  "))
try:
    ast.parse(code)
    check("Code has valid Python syntax", True)
except SyntaxError:
    check("Code has valid Python syntax", False)
print("  -> Also judge: does it really raise ValueError for both cases?")

section("8. Memory used by the model")
try:
    for m in requests.get(BASE + "/api/ps", timeout=10).json().get("models", []):
        print(f"  {m['name']}: {m['size'] / 1024 / 1024:.0f} MB in memory")
except Exception as error:
    print(f"  Could not read: {error}")

section("SUMMARY")
passed = sum(1 for _, ok in results if ok)
print(f"  Automatic checks passed: {passed}/{len(results)}")
if speeds:
    print(f"  Average speed: {sum(speeds) / len(speeds):.1f} tokens/second")
print("  Now judge sections 5, 6 and 7 by reading the output above.")