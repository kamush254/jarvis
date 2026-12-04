from abc import ABC, abstractmethod
from typing import Iterator


class ProviderError(Exception):
    """Base class for every model-provider problem."""


class ProviderUnavailable(ProviderError):
    """The AI engine can't be reached (for example Ollama isn't running)."""


class ModelNotFound(ProviderError):
    """The engine is running but the requested model isn't installed."""


class ProviderTimeout(ProviderError):
    """The model took too long to answer."""


class ModelProvider(ABC):
    """What every AI engine must offer. The rest of Jarvis only uses this."""

    name = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """True if the engine is reachable right now."""

    @abstractmethod
    def list_models(self) -> list[str]:
        """Names of the models installed on this engine."""

    @abstractmethod
    def chat(self, messages, json_mode=False, temperature=None) -> str:
        """Send messages, wait, return the full reply text."""

    @abstractmethod
    def stream(self, messages, temperature=None) -> Iterator[str]:
        """Send messages, yield the reply in small pieces as it is written."""

    def unload(self) -> None:
        """Free the model from memory. Optional; engines that can't do it ignore it."""


if __name__ == "__main__":
    # 1. The abstract class itself must not be usable
    try:
        ModelProvider()
        print("FAIL: abstract class was created")
    except TypeError:
        print("PASS: ModelProvider cannot be used directly")

    # 2. A provider missing required methods must be rejected
    class Incomplete(ModelProvider):
        def is_available(self):
            return True

    try:
        Incomplete()
        print("FAIL: incomplete provider was accepted")
    except TypeError:
        print("PASS: incomplete provider is rejected")

    # 3. A complete provider must work
    class Fake(ModelProvider):
        name = "fake"

        def is_available(self):
            return True

        def list_models(self):
            return ["fake-model"]

        def chat(self, messages, json_mode=False, temperature=None):
            return "hello from fake"

        def stream(self, messages, temperature=None):
            yield from ["hello ", "from ", "fake"]

    fake = Fake()
    print("PASS: complete provider works ->", fake.chat([]), "|", "".join(fake.stream([])))
    fake.unload()
    print("PASS: optional unload() does nothing safely")

    # 4. Errors form a family
    print("PASS: error hierarchy ->", issubclass(ModelNotFound, ProviderError))