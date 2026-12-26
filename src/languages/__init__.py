"""
The words of the emails to who takes care of the platform, in one file for each language.
"""

import json
from pathlib import Path
from typing import Any

DEFAULT = "en"
LANGUAGES: dict[str, dict[str, Any]] = {
    file.stem: json.loads(file.read_text(encoding="utf-8"))
    for file in sorted(Path(__file__).parent.glob("*.json"))
}
