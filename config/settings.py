import copy
import json
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

DEFAULTS = {
    "model": {
        "name": "qwen2.5:1.5b",
        "url": "http://localhost:11434",
        "context_tokens": 2048,
        "timeout_seconds": 300,
        "keep_alive": "5m",
    },
    "models": {
        "router": {"name": "qwen2.5:1.5b", "keep_alive": "10m","context_tokens": 2048},
        "writer": {"name": "qwen2.5:3b-instruct", "keep_alive": "2m","context_tokens": 4096},
    },
    "writing_style": "natural",
    "research": {
        "enabled": True,
        "max_results": 5,
        "pages_to_read": 3,
        "page_char_limit": 2000,
    },
    "approved_folders": [],
    "apps": {
        "word": "winword",
        "excel": "excel",
        "powerpoint": "powerpnt",
        "chrome": "chrome",
        "edge": "msedge",
        "notepad": "notepad",
        "calculator": "calc",
        "file explorer": "explorer",
        "paint": "mspaint",
    },
    "permissions": {
        "low": "allow",
        "medium": "confirm",
        "high": "confirm",
    },
    "memory": {
        "enabled": True,
    },
    "ui": {
        "always_on_top": True,
        "opacity": 0.95,
        "geometry": "420x520+40+40",
    },
    "hotkey": "ctrl+alt+j",
}

_settings = None


def _merge(defaults, saved):
    """Keep every default key; overlay anything the user saved."""
    result = copy.deepcopy(defaults)
    for key, value in saved.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def load():
    """Read settings from disk. Missing or corrupt file -> safe defaults."""
    global _settings
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(SETTINGS_FILE):
        _settings = copy.deepcopy(DEFAULTS)
        save()
        return _settings
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            _settings = _merge(DEFAULTS, json.load(f))
    except (json.JSONDecodeError, OSError):
        backup = SETTINGS_FILE + ".corrupt"
        os.replace(SETTINGS_FILE, backup)
        print(f"Settings file was damaged. Saved a copy as {backup} and reset to defaults.")
        _settings = copy.deepcopy(DEFAULTS)
        save()
    return _settings


def save():
    os.makedirs(DATA_DIR, exist_ok=True)
    temp = SETTINGS_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(_settings, f, indent=2)
    os.replace(temp, SETTINGS_FILE)  # replace in one step so a crash can't half-write it


def get(path, default=None):
    """get('model.name') -> 'qwen2.5:1.5b'"""
    if _settings is None:
        load()
    value = _settings
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value


def set_value(path, value):
    """set_value('model.name', 'qwen2.5:3b') and save immediately."""
    if _settings is None:
        load()
    parts = path.split(".")
    target = _settings
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = value
    save()


if __name__ == "__main__":
    load()
    print("Settings file:", SETTINGS_FILE)
    print("Model:", get("model.name"))
    print("Apps known:", len(get("apps")))

    set_value("writing_style", "formal")
    load()  # reload from disk to prove it was really saved
    print("Style after save + reload:", get("writing_style"))

    set_value("writing_style", "natural")
    print("Style restored to:", get("writing_style"))
    print("Missing key falls back to:", get("nothing.here", "default-value"))
    