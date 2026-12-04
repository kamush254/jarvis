import json
import time
from typing import Iterator

import requests

from config import settings
from core.providers.base import (
    ModelNotFound,
    ModelProvider,
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)


class OllamaProvider(ModelProvider):
    name = "ollama"

    def __init__(self, model=None, url=None):
        # Overrides exist for testing. Normally everything comes from settings.
        self._model_override = model
        self._url_override = url

    @property
    def model(self):
        return self._model_override or settings.get("model.name")

    @property
    def url(self):
        return (self._url_override or settings.get("model.url")).rstrip("/")

    # ----- internals -----
    def _payload(self, messages, stream, json_mode, temperature,
                 model=None, options=None, context=None, keep_alive=None):
        merged = {"num_ctx": context or settings.get("model.context_tokens", 2048)}
        if temperature is not None:
            merged["temperature"] = temperature
        if options:
            merged.update(options)
        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": stream,
            "options": merged,
            "keep_alive": keep_alive or settings.get("model.keep_alive", "5m"),
        }
        if json_mode:
            payload["format"] = "json"
        return payload

    def _post(self, payload, stream):
        timeout = settings.get("model.timeout_seconds", 300)
        try:
            response = requests.post(
                self.url + "/api/chat", json=payload, stream=stream, timeout=timeout
            )
        except requests.exceptions.ConnectionError:
            raise ProviderUnavailable(
                "Ollama isn't running. Start the Ollama app and try again."
            ) from None
        except requests.exceptions.Timeout:
            raise ProviderTimeout(
                f"The model didn't answer within {timeout} seconds."
            ) from None

        if response.status_code == 404:
            missing = payload["model"]
            raise ModelNotFound(
                f"Model '{missing}' isn't installed. Run: ollama pull {missing}"
            )
        if response.status_code >= 400:
            raise ProviderError(
                f"Ollama returned an error ({response.status_code}): {response.text[:200]}"
            )
        return response

    # ----- the contract -----
    def is_available(self) -> bool:
        try:
            return requests.get(self.url + "/api/tags", timeout=3).ok
        except requests.exceptions.RequestException:
            return False

    def list_models(self) -> list[str]:
        try:
            response = requests.get(self.url + "/api/tags", timeout=5)
            response.raise_for_status()
        except requests.exceptions.ConnectionError:
            raise ProviderUnavailable(
                "Ollama isn't running. Start the Ollama app and try again."
            ) from None
        except requests.exceptions.RequestException as error:
            raise ProviderError(str(error)) from None
        return [m["name"] for m in response.json().get("models", [])]

    def chat(self, messages, json_mode=False, temperature=None, model=None,
             options=None, context=None, keep_alive=None) -> str:
        payload = self._payload(messages, False, json_mode, temperature,
                                model, options, context, keep_alive)
        return self._post(payload, False).json()["message"]["content"]

    def stream(self, messages, temperature=None, model=None, options=None,
               context=None, keep_alive=None) -> Iterator[str]:
        payload = self._payload(messages, True, False, temperature,
                                model, options, context, keep_alive)
        response = self._post(payload, True)
        try:
            for line in response.iter_lines():
                if not line:
                    continue
                data = json.loads(line)
                if "error" in data:
                    raise ProviderError(data["error"])
                piece = data.get("message", {}).get("content", "")
                if piece:
                    yield piece
                if data.get("done"):
                    break
        except requests.exceptions.Timeout:
            raise ProviderTimeout("The model stopped responding mid-answer.") from None
        except requests.exceptions.ConnectionError:
            raise ProviderUnavailable("Lost the connection to Ollama.") from None
        finally:
            response.close()

    def unload(self, model=None) -> None:
        """Free the model from RAM (useful before gaming)."""
        try:
            requests.post(
                self.url + "/api/generate",
                json={"model": model or self.model, "keep_alive": 0},
                timeout=10,
            )
        except requests.exceptions.RequestException:
            pass


if __name__ == "__main__":
    provider = OllamaProvider()
    print(f"Testing provider '{provider.name}' with model '{provider.model}'\n")

    print("1. Availability")
    print("  ", "PASS" if provider.is_available() else "FAIL", "- Ollama reachable")

    print("2. Installed models")
    models = provider.list_models()
    print("  ", models)
    print("  ", "PASS" if provider.model in models else "FAIL", "- configured model is installed")

    print("3. Normal chat")
    start = time.time()
    reply = provider.chat([{"role": "user", "content": "Say hello in one short sentence."}])
    print(f"   {reply.strip()}  ({time.time() - start:.1f}s)")

    print("4. JSON mode")
    raw = provider.chat(
        [{"role": "user", "content": 'Reply with ONLY this JSON: {"ok": true}'}],
        json_mode=True,
    )
    try:
        json.loads(raw)
        print("   PASS - valid JSON:", raw.strip())
    except json.JSONDecodeError:
        print("   FAIL - not valid JSON:", raw)

    print("5. Streaming (watch the words appear)")
    start = time.time()
    first = None
    chunks = 0
    text = ""
    print("   ", end="")
    for piece in provider.stream(
        [{"role": "user", "content": "Count from one to five in words."}]
    ):
        if first is None:
            first = time.time() - start
        chunks += 1
        text += piece
        print(piece, end="", flush=True)
    print(f"\n   {'PASS' if chunks > 1 else 'FAIL'} - {chunks} pieces, "
          f"first piece after {first:.1f}s, finished in {time.time() - start:.1f}s")

    print("6. Missing model gives a clear error")
    try:
        OllamaProvider(model="no-such-model:1b").chat([{"role": "user", "content": "hi"}])
        print("   FAIL - no error raised")
    except ModelNotFound as error:
        print("   PASS -", error)

    print("7. Unreachable engine gives a clear error")
    dead = OllamaProvider(url="http://localhost:9")
    print("   ", "PASS" if not dead.is_available() else "FAIL", "- is_available() is False")
    try:
        dead.chat([{"role": "user", "content": "hi"}])
        print("   FAIL - no error raised")
    except ProviderUnavailable as error:
        print("   PASS -", error)

    print("8. Unload from memory")
    provider.unload()
    time.sleep(1.5)
    loaded = requests.get(provider.url + "/api/ps", timeout=5).json().get("models", [])
    names = [m["name"] for m in loaded]
    print("   ", "PASS" if provider.model not in names else "FAIL",
          "- models still in RAM:", names)