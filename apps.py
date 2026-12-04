import subprocess
import webbrowser

# "name you say": "Windows command". Anything not listed here is refused.
APPS = {
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "chrome": "chrome",
    "edge": "msedge",
    "notepad": "notepad",
    "calculator": "calc",
    "file explorer": "explorer",
    "paint": "mspaint",
}


def open_app(name):
    name = name.lower().strip()
    command = APPS.get(name)
    if not command:
        return f"I'm not allowed to open '{name}'."
    subprocess.Popen(f'start "" {command}', shell=True)
    return f"Opening {name}..."


def open_url(url):
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opening {url}..."


if __name__ == "__main__":
    print(open_app("notepad"))
    print(open_app("word"))
    print(open_app("spotify"))
    print(open_url("youtube.com"))