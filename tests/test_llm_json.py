import pytest

from backend.core import local_llm


def test_json_object_takes_the_object_between_the_first_and_last_brace():
    assert local_llm.json_object('x {"a": 1} y') == {"a": 1}


def test_json_object_without_braces_raises_value_error():
    with pytest.raises(ValueError):
        local_llm.json_object("none")
