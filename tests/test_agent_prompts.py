import json
from pathlib import Path

from harness.agent_prompts import PROMPTS, HomePrompts


def test_saved_divider_survives_default_updates_and_runs_hold_their_words(tmp_path):
    """P2 / SD-178: an upgrade must never erase the owner's reviewed divider wording."""
    store = HomePrompts(tmp_path)
    divider = PROMPTS["remember.divide"]
    before = store.read()
    store.save(divider, "Keep the schedule together.", divider.digest)
    during = store.read()
    assert divider.render(before) == divider.template
    assert "Keep the schedule together." in divider.render(during)
    store.save(divider, None, divider.digest)
    assert "Keep the schedule together." in divider.render(during)
    assert divider.render(store.read()) == divider.template


def test_every_shipped_prompt_matches_its_pre_editor_literal():
    """P2 / SD-178: every shipped prompt must survive the move into Settings byte for byte."""
    import hashlib

    baseline = json.loads(Path(__file__).with_name("prompt_default_hashes.json").read_text())
    assert {
        p.id: hashlib.sha256(p.render({}).encode()).hexdigest() for p in PROMPTS.values()
    } == baseline
    for prompt in PROMPTS.values():
        assert prompt.describe({})["template"] == prompt.render({})


def test_running_turn_keeps_the_divider_when_settings_change(tmp_path):
    """SD-177 / P2: a divider retry must use the same instructions as its first request."""
    from harness.prompt_run import prompt_snapshot, wording

    store = HomePrompts(tmp_path)
    prompt = PROMPTS["remember.divide"]
    with prompt_snapshot(tmp_path):
        store.save(prompt, "Keep the dates together.", prompt.digest)
        with prompt_snapshot(tmp_path):
            assert wording(prompt.id) == prompt.template
    with prompt_snapshot(tmp_path):
        assert "Keep the dates together." in wording(prompt.id)


def test_upgrading_preserves_manual_compaction_and_retires_the_old_shipped_copy(monkeypatch):
    """SD-178 / P2: old journals copied the default even for untouched thread instructions."""
    from harness import pydantic_harness_adapter as adapter

    old_default = adapter.COMPACTION_SUMMARY_PROMPT
    monkeypatch.setattr(adapter, "COMPACTION_SUMMARY_PROMPT", "Today's summary: {messages}")
    assert not adapter.CompactionPolicy(instructions=old_default).manual_instructions
    assert adapter.CompactionPolicy(instructions="Keep all dates: {messages}").manual_instructions
    assert adapter.CompactionPolicy(
        instructions=old_default, manual_instructions=True
    ).manual_instructions
