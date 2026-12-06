import pytest

from app.assistants import ConfigError, load_all, load_assistant
from app.export import setup_sheet
from app.knowledge import KnowledgeBase, split_markdown
from app.prompts import build_system_prompt, parse_json_reply

from .conftest import ROOT


def test_all_example_assistants_load():
    configs = load_all(ROOT / "assistants", ROOT / "knowledge")
    assert set(configs) == {"interview-synthesizer", "slide-headline-writer", "meeting-to-actions"}


def test_json_output_requires_keys(tmp_path):
    path = tmp_path / "bad-json.yaml"
    path.write_text(
        "id: bad-json\nname: Bad\ndescription: Missing json keys here\n"
        "instructions: Return something useful please.\noutput: {format: json}\n"
    )
    with pytest.raises(ConfigError, match="json_keys"):
        load_assistant(path)


def test_id_must_match_file_name(tmp_path):
    path = tmp_path / "other.yaml"
    path.write_text(
        "id: something\nname: Thing\ndescription: A valid description\n"
        "instructions: Do something useful for the team.\n"
    )
    with pytest.raises(ConfigError, match="must match"):
        load_assistant(path)


def test_missing_knowledge_file_is_reported(tmp_path):
    path = tmp_path / "kb.yaml"
    path.write_text(
        "id: kb\nname: KB test\ndescription: A valid description\n"
        "instructions: Do something useful for the team.\nknowledge: [nope.md]\n"
    )
    with pytest.raises(ConfigError, match="nope.md"):
        load_assistant(path, tmp_path)


def test_split_markdown_by_headings():
    chunks = split_markdown("g.md", "# A\nfirst\n\n# B\nsecond line\n")
    assert [(c.heading, c.text) for c in chunks] == [("A", "first"), ("B", "second line")]


def test_search_ranks_matching_chunk_first():
    kb = KnowledgeBase(ROOT / "knowledge")
    hits = kb.search(["slide-style-guide.md"], "how should I round numbers")
    assert hits[0].heading == "Numbers"


def test_search_falls_back_to_first_chunk():
    kb = KnowledgeBase(ROOT / "knowledge")
    hits = kb.search(["slide-style-guide.md"], "zzz qqq")
    assert len(hits) == 1 and hits[0].heading == "Headline rules"


def test_system_prompt_contains_format_and_knowledge(studio):
    config = studio.assistants["interview-synthesizer"]
    chunks = studio.knowledge.chunks_for(config.knowledge)[:1]
    prompt = build_system_prompt(config, chunks)
    assert config.instructions in prompt
    assert '"key_insights"' in prompt and "interview-synthesis-guide.md" in prompt


@pytest.mark.parametrize(
    "text,ok",
    [
        ('{"a": 1, "b": 2}', True),
        ('```json\n{"a": 1, "b": 2}\n```', True),
        ('{"a": 1}', False),
        ("not json", False),
    ],
)
def test_parse_json_reply(text, ok):
    _, error = parse_json_reply(text, ["a", "b"])
    assert (error is None) is ok


def test_setup_sheet_has_custom_gpt_fields(studio):
    sheet = setup_sheet(studio.assistants["slide-headline-writer"])
    for section in ("## Name", "## Instructions", "## Conversation starters", "knowledge/slide-style-guide.md"):
        assert section in sheet
