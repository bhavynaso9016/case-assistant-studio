import pytest

from app.checks import run_check


@pytest.mark.parametrize(
    "text,spec,expected",
    [
        ("**Online share nearly doubled to 31%**\n- alt", {"type": "headline_max_words", "value": 15}, True),
        ("**" + "word " * 20 + "**", {"type": "headline_max_words", "value": 15}, False),
        ("**Growth reached 31%**", {"type": "has_number"}, True),
        ("**Growth was strong**\n- 31%", {"type": "has_number"}, False),
        ("In conclusion, sales grew", {"type": "not_contains", "value": ["in conclusion"]}, False),
        ("Onboarding matters", {"type": "contains_any", "value": ["onboarding"]}, True),
        ('{"a": 1}', {"type": "json_keys", "value": ["a"]}, True),
        ("one two three", {"type": "max_words", "value": 2}, False),
    ],
)
def test_checks(text, spec, expected):
    assert run_check(text, spec)[0] is expected


def test_unknown_check_type():
    with pytest.raises(ValueError, match="Unknown check type"):
        run_check("x", {"type": "magic"})
