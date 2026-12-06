from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from pydantic_ai import BinaryContent, RunContext, ToolReturn
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from harness.browser_toolset import BrowserToolset
from harness.commands import browser_open_web_command
from harness.pydantic_ai_adapter import screenshot
from harness.tools_memory import MemoryToolContext
from harness.toolset import AgentLocation, ToolExecutionResult, ToolsetError


def _location(tmp_path: Path) -> AgentLocation:
    return AgentLocation(
        agent_id="agent",
        machine_id="machine",
        session_id="session",
        workspace_root=tmp_path,
        cwd=tmp_path / "project",
        fence_reads=False,
    )


def test_browser_fence_defaults_to_loopback_and_current_location(tmp_path: Path) -> None:
    """SPEC C.7 keeps browser reads within the location and open-web consent wall."""
    project = tmp_path / "project"
    project.mkdir()
    toolset = BrowserToolset(location=lambda: _location(tmp_path))

    toolset._require_allowed_url("http://localhost:8765/page", "thread")
    toolset._require_allowed_url("https://127.0.0.1:9443/page", "thread")
    toolset._require_allowed_url((project / "index.html").as_uri(), "thread")

    with pytest.raises(ToolsetError, match="outside the current agent location"):
        toolset._require_allowed_url((tmp_path / "elsewhere.html").as_uri(), "thread")
    with pytest.raises(ToolsetError, match="open web is walled"):
        toolset._require_allowed_url("https://example.com", "thread")


def test_a_page_address_never_opens_a_key_file(tmp_path: Path, monkeypatch) -> None:
    """ADR-015: the shell's list binds the browser's file pages too; a page is one more way to
    read a key file (M8FC)."""
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OSIMOS_HOME", str(project / "osimos-home"))
    toolset = BrowserToolset(location=lambda: _location(tmp_path))

    for name in (".env", "keys/id_ed25519", "osimos-home/env"):
        with pytest.raises(ToolsetError, match="never reads"):
            toolset._require_allowed_url((project / name).as_uri(), "thread")
    toolset._require_allowed_url((project / "index.html").as_uri(), "thread")


def test_a_two_slash_file_url_is_refused_as_malformed_with_its_corrected_form(
    tmp_path: Path,
) -> None:
    """F201: file://Users/... is a malformed address, not a folder outside the location."""
    (tmp_path / "project").mkdir()
    toolset = BrowserToolset(location=lambda: _location(tmp_path))

    with pytest.raises(ToolsetError) as refused:
        toolset._require_allowed_url("file://Users/walk/project/app.html", "thread")

    assert str(refused.value) == (
        "malformed file URL: file://Users/walk/project/app.html names a host (Users); a file "
        "URL has three slashes. Use file:///Users/walk/project/app.html"
    )
    # M5HD replay on 0.1.70: after that refusal the agent tried file://./app.html.
    with pytest.raises(ToolsetError, match=r"three slashes\. Use \./app\.html$"):
        toolset._require_allowed_url("file://./app.html", "thread")


def test_open_web_consent_is_thread_scoped_and_restorable(tmp_path: Path) -> None:
    """SPEC C.7 consent survives reload but never grants another thread access."""
    (tmp_path / "project").mkdir()
    restored: list[str] = []
    toolset = BrowserToolset(
        location=lambda: _location(tmp_path),
        consent_check=lambda thread_id: (
            restored.append(thread_id) is None and thread_id == "restored"
        ),
    )

    toolset.grant_open_web("direct")
    toolset._require_allowed_url("https://example.com", "direct")
    toolset._require_allowed_url("https://example.com", "restored")
    toolset._require_allowed_url("https://example.com/again", "restored")

    with pytest.raises(ToolsetError, match="open web is walled"):
        toolset._require_allowed_url("https://example.com", "other")
    assert restored.count("restored") == 1


def test_browser_tool_surface_stays_small() -> None:
    """SPEC C.7 adopts browser hands without replacing the ordinary shell tools."""
    assert all(
        BrowserToolset.owns(name)
        for name in ("navigate", "click", "type", "read_page", "screenshot")
    )
    assert not BrowserToolset.owns("bash")


@pytest.mark.asyncio
async def test_a_page_file_opens_by_its_path_and_a_missed_field_names_the_real_ones(
    tmp_path: Path,
) -> None:
    """M3W6B-16: asked to open page.html "in your browser", the agent read the file instead.
    M3W6A: asked to fill a form, it guessed input[name='Marker'] three runs in three, because
    read_page showed the field only as "Marker". A path opens as the folder's file URL;
    read_page and a missed selector list the page's fields and buttons. [SPEC C.7]"""
    from harness.browser_toolset import _ThreadBrowser

    project = tmp_path / "project"
    project.mkdir()
    controls = ['- text field "Marker": #marker', '- button "Reveal": button >> nth=0']

    class Missing:
        async def fill(self, _value: str) -> None:
            raise TimeoutError("Locator.fill: Timeout 10000ms exceeded.")

    class Page:
        url = "about:blank"

        async def goto(self, url: str, wait_until: str):
            self.url = url
            return type("Response", (), {"status": 200})()

        def locator(self, selector: str):
            return Missing() if selector == "input[name='Marker']" else self

        async def title(self) -> str:
            return "Disposable browser verification"

        async def inner_text(self) -> str:
            return "Browser walk\nMarker Reveal"

        async def evaluate(self, _script: str) -> list[str]:
            return controls

    toolset = BrowserToolset(location=lambda: _location(tmp_path))
    toolset._threads["thread"] = _ThreadBrowser(context=None, page=Page())  # type: ignore[arg-type]
    opened = await toolset.execute("navigate", {"_thread_id": "thread", "url": "page.html"})
    read = await toolset.execute("read_page", {"_thread_id": "thread"})
    missed = await toolset.execute(
        "type", {"_thread_id": "thread", "selector": "input[name='Marker']", "text": "CEDAR"}
    )

    assert opened.success and opened.content == f"Opened {(project / 'page.html').as_uri()} (200)"
    assert read.content.endswith("selectors for type and click):\n" + "\n".join(controls))
    assert not missed.success and "Timeout" in missed.content
    assert missed.content.endswith("\n".join(controls))


@pytest.mark.asyncio
async def test_screenshot_becomes_native_model_image_content() -> None:
    """SPEC C.7 delivers the browser's actual image through the model's image channel."""

    class ScreenshotToolset:
        async def execute(self, tool_name: str, arguments: dict[str, object]):
            assert tool_name == "screenshot"
            assert arguments["_thread_id"] == "22222222-2222-4222-8222-222222222222"
            return ToolExecutionResult(
                "screenshot",
                "Screenshot of file:///page.html",
                True,
                image=b"\x89PNG\r\n\x1a\nimage",
                media_type="image/png",
            )

    context = MemoryToolContext(
        spine=object(),  # type: ignore[arg-type]
        principal_id="owner",
        machine_id="machine",
        agent_id="agent",
        thread_id=UUID("22222222-2222-4222-8222-222222222222"),
        toolset=ScreenshotToolset(),  # type: ignore[arg-type]
    )
    result = await screenshot(RunContext(deps=context, model=TestModel(), usage=RunUsage()))

    assert isinstance(result, ToolReturn)
    assert isinstance(result.content, list)
    assert isinstance(result.content[-1], BinaryContent)
    assert result.content[-1].media_type == "image/png"


@pytest.mark.parametrize(
    ("text", "matches"),
    [
        ("/browser allow-web", True),
        ("  /browser allow-web  ", True),
        ("/browser allow-web please", False),
        ("allow web", False),
    ],
)
def test_browser_consent_command_is_exact(text: str, matches: bool) -> None:
    """SPEC C.7 requires an explicit command before granting open-web access."""
    assert browser_open_web_command(text) is matches
