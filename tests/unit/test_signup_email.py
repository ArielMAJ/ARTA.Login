"""What the email about a new account says."""

import pytest

from src.languages import LANGUAGES
from src.utils.visitors import device_of

ANDROID = (
    "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0 Mobile Safari/537.36"
)


@pytest.mark.parametrize("language", ["pt-BR", "es"])
def test_every_language_says_the_same_things(language):
    def shape(words):
        return {
            key: shape(value) if isinstance(value, dict) else bool(value)
            for key, value in words.items()
        }

    assert shape(LANGUAGES[language]) == shape(LANGUAGES["en"])


@pytest.mark.parametrize(
    ("agent", "device"),
    [
        (ANDROID, "Chrome, Android"),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 26 like Mac OS X) Safari/604",
            "Safari, iPhone",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0) Chrome/140 Safari/537 Edg/140",
            "Edge, Windows",
        ),
        ("curl/8.9", "curl/8.9"),
        ("", None),
    ],
)
def test_devices(agent, device):
    assert device_of(agent) == device
