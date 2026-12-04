import getpass
import hashlib
import hmac
import json
import os
import secrets

AUTH_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auth.json")
MAX_ATTEMPTS = 3
MIN_LENGTH = 4
ITERATIONS = 200_000


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)


def password_is_set():
    return os.path.exists(AUTH_FILE)


def set_password():
    print("First-time setup: choose a password for Jarvis.")
    while True:
        first = getpass.getpass("New password: ")
        if len(first) < MIN_LENGTH:
            print(f"Too short. Use at least {MIN_LENGTH} characters.")
            continue
        second = getpass.getpass("Repeat password: ")
        if first != second:
            print("Passwords didn't match. Try again.")
            continue
        break

    salt = secrets.token_bytes(16)
    with open(AUTH_FILE, "w") as f:
        json.dump({"salt": salt.hex(), "hash": _hash(first, salt).hex()}, f)
    print("Password saved.\n")


def verify(password):
    try:
        with open(AUTH_FILE) as f:
            data = json.load(f)
        salt = bytes.fromhex(data["salt"])
        expected = bytes.fromhex(data["hash"])
    except Exception:
        return False
    return hmac.compare_digest(_hash(password, salt), expected)


def require_login():
    """Returns True if the user may continue, False if they are locked out."""
    if not password_is_set():
        set_password()
        return True

    for attempt in range(1, MAX_ATTEMPTS + 1):
        if verify(getpass.getpass("Password: ")):
            print("Access granted.\n")
            return True
        left = MAX_ATTEMPTS - attempt
        if left:
            print(f"Wrong password. {left} attempt(s) left.")
        else:
            print("Too many wrong attempts.")
    return False


if __name__ == "__main__":
    if require_login():
        print("You're in.")
    else:
        print("Locked out.")