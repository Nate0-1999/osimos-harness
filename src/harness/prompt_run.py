"""Keep a single snapshot of the home prompt edits through a turn and its retries."""

import fcntl
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path

_current = ContextVar("harness_prompt_edits", default=None)


class HomePrompts:
    def __init__(self, home: Path):
        self.path = Path(home) / "agent-prompts.json"

    def read(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def save(self, prompt, text, base_hash):
        prompt.validate(text)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            edits = self.read()
            if text is None:
                edits.pop(prompt.id, None)
            else:
                edits[prompt.id] = {"text": text, "base_hash": base_hash}
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(edits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            temporary.replace(self.path)
        return edits


@contextmanager
def prompt_snapshot(home):
    from harness.onboarding import osimos_home

    if _current.get() is not None:
        yield
        return
    token = _current.set(HomePrompts(home or osimos_home()).read())
    try:
        yield
    finally:
        _current.reset(token)


def with_home_prompts(home_for):
    def decorate(run):
        @wraps(run)
        async def wrapped(owner, *args, **kwargs):
            with prompt_snapshot(home_for(owner)):
                return await run(owner, *args, **kwargs)

        return wrapped

    return decorate


def wording(prompt_id, **values):
    from harness.agent_prompts import PROMPTS

    template = PROMPTS[prompt_id].render(_current.get() or {})
    if not values:
        return template
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), template)


def edited(prompt_id):
    return prompt_id in (_current.get() or {})


def prompt_agent(*ids):
    """Reuse a compiled agent until the static instructions it consumes change."""

    def decorate(build):
        @property
        @wraps(build)
        def agent(owner):
            with prompt_snapshot(owner.prompt_home):
                edits = _current.get()
                words = tuple(edits.get(key, {}).get("text") for key in ids)
                cached = owner._prompt_agents.get(build.__name__)
                if cached is None or cached[0] != words:
                    cached = words, build(owner)
                    owner._prompt_agents[build.__name__] = cached
                return cached[1]

        return agent

    return decorate


def edited_prompt_hint(*ids):
    from harness.agent_prompts import PROMPTS

    names = [PROMPTS[key].name for key in ids if edited(key)]
    return (
        (
            " Check "
            + ", ".join(names)
            + " in Settings → Agents. Edit the prompt or restore the default."
        )
        if names
        else ""
    )
