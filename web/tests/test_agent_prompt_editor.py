"""Exercise Settings against packaged Stage assets and recorded prompt responses."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def test_agent_prompt_list_edit_refusal_save_compare_and_restore():
    """P2 / SD-178: the editor retains refused drafts and can restore a changed default."""
    dist = Path(__file__).resolve().parents[1] / "dist"
    current = "Keep the date."
    previous = "Keep the weekday."
    row = dict(
        id="curator.review",
        agent="Curator",
        name="Review a finding",
        editable=True,
        default=current,
        text=previous,
        template=current,
        base_hash="a" * 64,
        edited=True,
        newer_default=True,
        fixed_text="",
        required=[],
        diff=[["removed", previous], ["added", current]],
    )
    writes = []

    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/v1/agent-prompts/memory":
            return route.fulfill(json=[row])
        if path == "/v1/agent-prompts/harness":
            return route.fulfill(json=[])
        if path == "/v1/agent-prompts/memory/curator.review":
            body = route.request.post_data_json
            writes.append(body)
            if len(writes) == 1:
                return route.fulfill(
                    status=403,
                    json={"detail": "Only the Palace owner can configure agent prompts."},
                )
            text = body["text"]
            row.update(text=text or current, edited=text is not None, newer_default=False)
            return route.fulfill(json=row)
        file = dist / (path.lstrip("/") or "index.html")
        if file.is_file():
            return route.fulfill(path=file)
        return route.fulfill(status=404, json={})

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        page = browser.new_page(viewport={"width": 1267, "height": 928})
        page.route("**/*", serve)
        page.goto("http://rack.localhost")
        page.get_by_test_id("app-settings-toggle").click()
        panel = page.get_by_test_id("app-settings-panel")
        panel.get_by_role("button", name="Agents", exact=True).click()
        panel.get_by_role("button", name="Curator", exact=True).click()
        toggle = panel.get_by_role("button", name="Review a finding", exact=False)
        expect(toggle).to_contain_text("Newer default")
        toggle.click()
        panel.get_by_role("button", name="Compare with default").click()
        expect(panel.locator("del")).to_have_text(previous)
        expect(panel.locator("ins")).to_have_text(current)
        panel.get_by_role("button", name="Edit prompt").click()
        draft = "Check the date and time."
        panel.get_by_role("textbox").fill(draft)
        save = panel.get_by_role("button", name="Save prompt")
        save.click()
        expect(panel.get_by_role("status").filter(has_text="Only the Palace owner")).to_be_visible()
        expect(panel.get_by_role("textbox")).to_have_value(draft)
        save.click()
        expect(toggle).to_contain_text("Edited")
        expect(panel.locator(".prompt-copy")).to_have_text(draft)
        panel.get_by_role("button", name="Restore default").click()
        panel.get_by_role("button", name="Yes", exact=True).click()
        expect(panel.locator(".prompt-copy")).to_have_text(current)
        expect(toggle).to_contain_text("Default")
        assert writes == [
            {"text": value, "base_hash": row["base_hash"]} for value in [draft, draft, None]
        ]
        browser.close()
