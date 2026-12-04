import time
from datetime import datetime, timezone

import requests

from config import settings
from core.providers.base import ModelNotFound
from core.providers.ollama import OllamaProvider


def check(name, ok):
    print(("  PASS" if ok else "  FAIL"), "-", name)


def loaded(provider):
    models = requests.get(provider.url + "/api/ps", timeout=5).json().get("models", [])
    return {m["name"]: m for m in models}


def timed(provider, **kwargs):
    """Seconds until the first piece of a short streamed answer."""
    start = time.time()
    first = None
    for _ in provider.stream([{"role": "user", "content": "Name one fruit."}], **kwargs):
        if first is None:
            first = time.time() - start
    return first if first is not None else time.time() - start


def main():
    provider = OllamaProvider()
    if not provider.is_available():
        print("Ollama isn't running. Start it and try again.")
        return

    print("0. Step 13 settings")
    configured = settings.get("models.router.name")
    check(f"models.router.name is in settings ({configured})", configured is not None)
    if configured is None:
        print("   Add the 'models' block from Step 13 to DEFAULTS in config/settings.py.")
    model = configured or "qwen2.5:1.5b"
    if model not in provider.list_models():
        print(f"   {model} isn't installed. Installed: {provider.list_models()}")
        return
    provider.unload(model)
    time.sleep(2)

    print("1. Context size is honored")
    cold = timed(provider, model=model, context=1024)
    ctx_a = loaded(provider).get(model, {}).get("context_length")
    check(f"context=1024 -> Ollama reports {ctx_a}", ctx_a == 1024)
    changed = timed(provider, model=model, context=2048)
    ctx_b = loaded(provider).get(model, {}).get("context_length")
    check(f"context=2048 -> Ollama reports {ctx_b}", ctx_b == 2048)
    same = timed(provider, model=model, context=2048)
    print(f"   first word: {cold:.1f}s cold, {changed:.1f}s after a context change, "
          f"{same:.1f}s with the same context again")
    print("   INFO: if the middle number is much bigger than the last, changing the "
          "context reloads the model.")

    print("2. keep_alive is honored")
    timed(provider, model=model, context=2048, keep_alive="1m")
    raw = loaded(provider).get(model, {}).get("expires_at")
    print(f"   Ollama says it expires at: {raw}")
    try:
        minutes = (datetime.fromisoformat(raw) - datetime.now(timezone.utc)).total_seconds() / 60
        check(f"set to unload in about 1 minute ({minutes:.1f} min)", 0 < minutes <= 1.2)
    except Exception:
        print("   INFO: couldn't convert that to minutes. It should be about 1 minute from now.")

    print("3. Extra options reach Ollama (num_predict caps the answer length)")
    msgs = [{"role": "user", "content": "Name one fruit."}]
    long_msgs = [{"role": "user", "content": "Write a long paragraph about a river."}]
    short = provider.chat(long_msgs, model=model, options={"num_predict": 8})
    full = provider.chat(long_msgs, model=model, options={"num_predict": 120})
    check(
        f"num_predict=8 gives a short reply ({len(short.split())} words)",
        len(short.split()) <= 10,
    )
    check(
        f"num_predict=120 gives a longer reply ({len(full.split())} words)",
        len(full.split()) > 25,
    )

    print("4. Error names the model you asked for")
    try:
        provider.chat(msgs, model="no-such-model:1b")
        check("raises ModelNotFound", False)
    except ModelNotFound as error:
        check("message names no-such-model:1b", "no-such-model:1b" in str(error))
        print("   ", error)

    print("5. Old-style calls still work")
    reply = provider.chat(msgs)
    check("chat(messages) with no overrides gives an answer", bool(reply.strip()))
    ctx = loaded(provider).get(model, {}).get("context_length")
    wanted = settings.get("model.context_tokens", 2048)
    check(f"default context comes from settings ({ctx} vs {wanted})", ctx == wanted)

    print("6. unload(model) frees the named model")
    provider.unload(model)
    time.sleep(2)
    check("model is no longer in RAM", model not in loaded(provider))


if __name__ == "__main__":
    main()