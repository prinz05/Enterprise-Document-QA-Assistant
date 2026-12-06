"""Reject passwords that are easy to guess.

A length rule alone accepts ``password`` and ``12345678``. These checks run entirely offline (nothing about a
password leaves the server) and apply only where a password is *set*: sign-up, reset, change and admin reset. Signing
in is never blocked by them, so accounts created earlier keep working until their owner next changes the password.
"""

# The most common passwords seen in public breach corpora that are at least 8 characters long (shorter ones are
# already refused by the length rule). Compared in lower case with spaces and punctuation at the ends removed.
COMMON_PASSWORDS = frozenset(
    """
    password password1 password12 password123 password1234 passw0rd p@ssw0rd p@ssword pass1234 passpass
    12345678 123456789 1234567890 12345678910 11111111 00000000 87654321 123123123 123456123456
    qwertyui qwerty123 qwertyuiop qwerty1234 qwerty12345 1q2w3e4r 1q2w3e4r5t 1qaz2wsx 1qaz2wsx3edc zaq12wsx
    asdfghjk asdfghjkl zxcvbnm123 abcd1234 abcdefgh abcdefg1 abc12345 abc123456
    iloveyou iloveyou1 iloveyou2 ilovegod ilovemyself princess1 sunshine1 football1 baseball1 basketball
    letmein1 letmein123 welcome1 welcome12 welcome123 admin123 admin1234 administrator changeme changeme123
    monkey123 dragon123 master123 superman1 trustno1 starwars1 whatever1 freedom1 shadow123 michael123
    login123 test1234 testtest testing123 default1 secret123 secretpassword mypassword mypassword1 computer1
    internet1 samsung1 google123 football baseball princess sunshine superman starwars whatever
    """.split()
)

MIN_DISTINCT_CHARACTERS = 4
_KEYBOARD_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890")


def _is_a_run(text: str) -> bool:
    """True for ``abcdefgh``, ``87654321`` or ``qwertyui``: every step moves one place along a known sequence."""
    for sequence in (*_KEYBOARD_ROWS, "abcdefghijklmnopqrstuvwxyz"):
        for candidate in (sequence, sequence[::-1]):
            if text in candidate:
                return True
    return False


def weakness(password: str, email: str | None = None) -> str | None:
    """Why this password should be refused, in words for the user, or ``None`` when it is acceptable."""
    lowered = password.strip().lower()
    if lowered in COMMON_PASSWORDS:
        return "This password is too common. Choose something that is harder to guess."
    if len(set(lowered)) < MIN_DISTINCT_CHARACTERS:
        return f"Use at least {MIN_DISTINCT_CHARACTERS} different characters."
    if lowered.isalpha() or lowered.isdigit():
        if _is_a_run(lowered):
            return "Avoid keyboard runs and sequences such as abcdefgh or 12345678."
    if email:
        local = email.split("@", 1)[0].lower()
        if len(local) >= 4 and (local in lowered or lowered in email.lower()):
            return "The password should not contain your email address."
    return None
