"""_parse: the JSON in a flood-watch reply, including the bare tile list a small local model sends."""
from backend.vision.flood_cam_service import _parse


def test_object_reply():
    assert _parse('{"level": "none", "confidence": 0.9}') == {"level": "none", "confidence": 0.9}


def test_object_in_code_fence():
    assert _parse('```json\n{"tiles": [{"tile": 1, "level": "none"}]}\n```') == {"tiles": [{"tile": 1, "level": "none"}]}


def test_bare_tile_list_becomes_tiles():
    text = '```json\n[\n  {"tile": 1, "level": "none", "confidence": 0.9},\n  {"tile": 2, "level": "puddle", "confidence": 0.6}\n]\n```'
    assert _parse(text) == {"tiles": [{"tile": 1, "level": "none", "confidence": 0.9},
                                      {"tile": 2, "level": "puddle", "confidence": 0.6}]}


def test_object_holding_a_list_stays_object():
    assert _parse('{"tiles": [{"tile": 1, "level": "none"}]}') == {"tiles": [{"tile": 1, "level": "none"}]}


def test_no_json():
    assert _parse("no answer") == {}


def test_two_objects_takes_the_first():
    assert _parse('{"tiles": [{"tile": 1}]} {"tiles": []}') == {"tiles": [{"tile": 1}]}


def test_text_with_a_brace_after_the_object():
    assert _parse('Answer: {"a": 1}\nnote: use {braces}') == {"a": 1}


def test_bare_list_followed_by_text_takes_the_first_list():
    assert _parse('[{"tile": 2}] then [x]') == {"tiles": [{"tile": 2}]}


def test_invalid_json_still_raises():
    import pytest
    with pytest.raises(ValueError):
        _parse('{"a": x}')
