import pytest

from app.assistants import ConfigError, load_assistant, load_skill
from app.export import setup_sheet
from app.prompts import build_system_prompt, parse_json_reply

BASE = "name: Thing\ndescription: A valid description\ninstructions: Do something useful for the team.\n"


def _write(tmp_path, name, text):
    path = tmp_path / f"{name}.yaml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "name,extra,error",
    [
        ("bad-json", "id: bad-json\noutput: {format: json}\n", "json_keys"),
        ("other", "id: something\n", "must match"),
        ("sk", "id: sk\nskills: [missing-skill]\n", "unknown skill"),
    ],
)
def test_assistant_config_errors(tmp_path, name, extra, error):
    with pytest.raises(ConfigError, match=error):
        load_assistant(_write(tmp_path, name, BASE + extra), tmp_path, skills={})


def test_skill_with_unknown_tool_is_rejected(tmp_path):
    path = _write(tmp_path, "s1", "id: s1\nname: Skill\ndescription: A valid description\ntools: [send_email]\n")
    with pytest.raises(ConfigError, match="unknown tool"):
        load_skill(path)


def test_system_prompt_and_setup_sheet_include_skills_and_tools(studio):
    config = studio.assistants["buero-assistenz"]
    skills = [studio.skills[s] for s in config.skills]
    prompt = build_system_prompt(config, [], skills=skills, tools=["list_followups"], masking=True)
    assert "No promise of cover" in prompt and "list_followups" in prompt and "[EMAIL_1]" in prompt
    assert "- search_guidelines" in setup_sheet(config, studio.skills)


@pytest.mark.parametrize("text,ok", [('```json\n{"a": 1, "b": 2}\n```', True), ('{"a": 1}', False), ("no", False)])
def test_parse_json_reply(text, ok):
    _, error = parse_json_reply(text, ["a", "b"])
    assert (error is None) is ok
