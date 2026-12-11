"""Registered desktop actions, restricted to configured apps and web URLs."""

import os
import re
import shutil
import subprocess
import webbrowser
from urllib.parse import urlsplit

from config import settings
from core.executor import ToolError
from security.permissions import Risk
from tools.registry import REGISTRY


APPS = settings.get("apps", {}) or {}


def _resolve_command(command):
    executable = shutil.which(command)
    if executable:
        return executable
    if os.name != "nt":
        return command

    import winreg

    filename = os.path.basename(command.strip('"'))
    if not filename.lower().endswith(".exe"):
        filename += ".exe"
    key_path = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + filename
    views = [winreg.KEY_READ]
    for view in (getattr(winreg, "KEY_WOW64_64KEY", 0),
                 getattr(winreg, "KEY_WOW64_32KEY", 0)):
        access = winreg.KEY_READ | view
        if access not in views:
            views.append(access)

    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for access in views:
            try:
                with winreg.OpenKey(hive, key_path, 0, access) as key:
                    path, _ = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            path = os.path.expandvars(path.strip().strip('"'))
            if os.path.isfile(path):
                return path
    return command


def _launch(command):
    try:
        subprocess.Popen(_resolve_command(command))
    except FileNotFoundError as error:
        raise ToolError(f"Windows couldn't find '{command}'. Is the app installed?") from error


def _browse(url):
    return webbrowser.open(url)


def _open_app(args, context):
    name = args["name"].strip().lower()
    command = APPS.get(name)
    if not command:
        raise ToolError(f"I'm not allowed to open '{name}'.")
    _launch(command)
    return f"Opening {name}..."


def _normalize_url(value):
    value = value.strip()
    if not value or value.startswith("//") or any(char.isspace() for char in value):
        raise ToolError("That doesn't look like a website address I can open.")

    authority = value.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if ":" in authority and not authority.rsplit(":", 1)[1].isdigit():
        if not re.match(r"^https?://", value, re.IGNORECASE):
            raise ToolError("I can only open http or https websites.")

    candidate = value if re.match(r"^https?://", value, re.IGNORECASE) else "https://" + value
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        raise ToolError("That doesn't look like a website address I can open.") from None

    if (parsed.scheme.lower() not in ("http", "https") or not hostname
            or parsed.username is not None or parsed.password is not None
            or "." not in hostname or hostname.endswith(".")):
        raise ToolError("That doesn't look like a website address I can open.")

    try:
        ascii_host = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise ToolError("That doesn't look like a website address I can open.") from None
    labels = ascii_host.split(".")
    if any(not label or len(label) > 63
           or not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?", label)
           for label in labels):
        raise ToolError("That doesn't look like a website address I can open.")
    return candidate


def _open_url(args, context):
    url = _normalize_url(args["url"])
    if not _browse(url):
        raise ToolError("I couldn't start a browser to open that website.")
    return f"Opening {url}..."


_app_args = {"name": {"type": "string"}}
if APPS:
    _app_args["name"]["choices"] = list(APPS)

REGISTRY.register(
    "open_app",
    "Open an app from your configured apps list.",
    Risk.LOW,
    _open_app,
    _app_args,
)
REGISTRY.register(
    "open_url",
    "Open a valid http or https website.",
    Risk.LOW,
    _open_url,
    {"url": {"type": "string"}},
)
