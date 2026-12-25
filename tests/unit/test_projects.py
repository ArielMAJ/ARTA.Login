import json

import pytest

from src.configs.projects import find_project, hash_key, read_projects

KEY = hash_key("a-key")


def text(**changes) -> str:
    return json.dumps([{"id": "finances", "keys_sha256": [KEY], **changes}])


def test_only_the_key_says_which_project_it_is():
    projects = read_projects(text(idle_minutes=5, app_url="https://app/"))
    found = find_project(projects, "a-key")
    assert (found.id, found.idle_minutes, found.max_minutes) == ("finances", 5, 480)
    assert found.app_url == "https://app"
    assert find_project(projects, "other") is None
    assert find_project(projects, "") is None


def test_without_projects_there_is_only_one():
    assert find_project(read_projects(""), "").id == "default"


@pytest.mark.parametrize(
    "wrong",
    [
        text(keys_sha256=["the-real-key"]),
        text(keys_sha256=[]),
        text(id="With spaces"),
        text(idle_minutes=0),
        text(other=1),
        json.dumps(2 * json.loads(text())),
        "not json",
    ],
)
def test_wrong_settings_stop_it_without_showing_keys(wrong):
    with pytest.raises(ValueError) as error:
        read_projects(wrong)
    assert "the-real-key" not in str(error.value)
