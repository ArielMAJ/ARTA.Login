import pytest
from pydantic import ValidationError

from src.schemas.user import PasswordRules


@pytest.mark.parametrize("symbol", "@$!%*?&#-_.,;:/\\~€(")
def test_any_symbol_is_fine(symbol):
    assert PasswordRules(password=f"Secret123{symbol}").password.endswith(symbol)


@pytest.mark.parametrize(
    "password", ["Secret12345", "Secret 12345", "12345678!", "a!1"]
)
def test_what_is_missing_is_refused(password):
    with pytest.raises(ValidationError):
        PasswordRules(password=password)
