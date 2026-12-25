import pytest
from pydantic import ValidationError

from src.schemas.user import PasswordRules


@pytest.mark.parametrize("symbol", "@$!%*?&#-_.,;:/\\~€(")
def test_any_symbol_is_fine(symbol):
    assert PasswordRules(password=f"Lantern123{symbol}").password.endswith(symbol)


@pytest.mark.parametrize(
    "password", ["Secret12345", "Secret 12345", "12345678!", "a!1"]
)
def test_what_is_missing_is_refused(password):
    with pytest.raises(ValidationError):
        PasswordRules(password=password)


@pytest.mark.parametrize(
    "password",
    "Password1! P@ssw0rd P@$$w0rd123 Senha@2026 $enha123! Qwerty123! 123456789a! "
    "a!11111111 Admin#2026 iloveyou1! Welcome1! Brasil@123".split(),
)
def test_what_everyone_tries_is_refused(password):
    with pytest.raises(ValidationError, match="too common"):
        PasswordRules(password=password)


@pytest.mark.parametrize(
    "password",
    ["Str0ng#word", "blue-Lamp-42", "Only-for-tests-1!", "x9!passenger", "k7#Kz2$qPm"],
)
def test_the_others_are_fine(password):
    assert PasswordRules(password=password).password == password
