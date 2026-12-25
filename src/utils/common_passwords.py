"""
The passwords that people try first. Lists of them are mostly the same few words, with a
number and a symbol to pass the rules, so this looks for the word.
"""

import re

WORDS = frozenset(
    """
    abc abcd abcde abcdef access admin administrator adminadmin amor amore angel asdf
    asdfgh asdfghjkl azerty babygirl baseball batman brasil brazil changeme charlie
    computer contrasena contraseña corinthians daniel default donald dragon edgesimpy
    flamengo football freedom futebol gabriel google guest hello hola iloveyou jesus
    jordan killer letmein liverpool login loveme lovely maria master michael michelle
    monkey mudar mustang naruto ninja palmeiras pass passwd password passwords pokemon
    princesa princess qazwsx qwe qwer qwert qwerty qwertyuiop root samsung santos secret
    segredo senha shadow summer sunshine superman teamo teste test testing trustno trustnoone
    user usuario vasco verao welcome whatever winter zxcvbn zxcvbnm
    """.split()
)
_LOOKALIKES = str.maketrans("@4031!57$", "aaoeiists")
_KEYS_IN_ORDER = "01234567890123456789 98765432109876543210"


def is_common(password: str) -> bool:
    text = password.casefold()
    # Without the numbers and symbols at the end, or at both ends
    without_end = re.sub(r"[\W\d_]+$", "", text)
    without_ends = re.sub(r"^[\W\d_]+", "", without_end)
    words = {word.translate(_LOOKALIKES) for word in (without_end, without_ends)}
    if words & WORDS:
        return True
    letters = sum(char.isalpha() for char in text)
    digits = "".join(char for char in text if char.isdigit())
    in_order = digits in _KEYS_IN_ORDER or len(set(digits)) == 1
    return letters <= 3 and len(digits) >= 4 and in_order
