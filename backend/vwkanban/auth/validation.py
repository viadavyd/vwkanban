import re

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
PASSWORD_MIN = 8
PASSWORD_MAX = 1024
# The placeholders this repo has published, and what every guessing list starts with.
_KNOWN_PASSWORDS = frozenset(
    "change-me change-me-too changeme password password1 password12 password123 passw0rd"
    " p@ssw0rd 12345678 123456789 1234567890 11111111 00000000 87654321 qwertyui qwerty123"
    " qwertyuiop 1q2w3e4r 1qaz2wsx abc12345 abcd1234 iloveyou letmein1 welcome1 admin123"
    " adminadmin administrator vwkanban kanban123".split()
)


def normalize_username(raw: str) -> str:
    """Lowercases and validates a username; raises ValueError if it is invalid."""
    name = raw.strip().lower()
    if not USERNAME_RE.fullmatch(name):
        raise ValueError("username must be 3-32 characters: a-z 0-9 _ . -")
    return name


def check_password(password: str, username: str = "") -> str:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise ValueError(f"password must be {PASSWORD_MIN}-{PASSWORD_MAX} characters")
    if password.lower() in _KNOWN_PASSWORDS or (username and password.lower() == username):
        raise ValueError("this password is too easy to guess, choose another")
    return password
