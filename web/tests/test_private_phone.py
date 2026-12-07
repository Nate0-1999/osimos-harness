"""Drive the packaged phone page with the catalog, socket and native frame on separate clocks."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(
    "arrival", ["no connection", "no snapshot", "late selection", "after pairing"]
)
def test_phone_opens_when_thread_selection_is_late(arrival):
    """P2.5 / SD-171: the owner's first phone visit must reach a paired composer."""
    dist = Path(__file__).resolve().parents[1] / "dist"
    thread = dict(
        thread_id="65006f9d-5070-4be3-9234-9753530fc361",
        title="Computer",
        created_at="2026-12-06T00:00:00.000Z",
        updated_at="2026-12-06T00:00:00.000Z",
    )
    calls = []
    native = "https://studio.example.test:8443"

    def serve(route):
        url = urlsplit(route.request.url)
        if url.port == 8443:
            headers = (
                {"set-cookie": "__Host-osimos-t3-pair=new; Secure; Path=/"}
                if arrival == "after pairing"
                else {}
            )
            return route.fulfill(content_type="text/html", body="<p>Pairing</p>", headers=headers)
        if url.path == "/":
            html = (
                (dist / "index.html")
                .read_text()
                .replace("<html ", '<html data-private-phone="on" ')
            )
            return route.fulfill(content_type="text/html", body=html)
        if url.path == "/v1/transcripts/catalog":
            if arrival == "no connection":
                return  # The socket opens only after the first catalog request settles.
            rows = [thread] if arrival == "no snapshot" or calls else []
            return route.fulfill(json={"threads": rows, "running": []})
        if url.path == "/v1/t3/front/frame":
            if route.request.method == "GET":
                return route.fulfill(json={"running": True, "prompt": None})
            query = parse_qs(url.query)
            calls.append(query)
            if arrival in {"no connection", "no snapshot"} and len(calls) == 1:
                return route.fulfill(status=502, json={"detail": "T3 is unavailable."})
            path = "/" + query.get("thread", [""])[0]
            token = "" if "paired" in query else f"#token=pair-{len(calls)}"
            return route.fulfill(
                json={
                    "url": native + path + token,
                    "bound": "thread" in query,
                    "generation": "fixture",
                    "prompt": None,
                }
            )
        file = dist / url.path.lstrip("/")
        return route.fulfill(path=file) if file.is_file() else route.fulfill(json={})

    def socket(ws):
        def receive(raw):
            message = json.loads(raw)
            if (
                arrival in {"late selection", "after pairing"}
                and message["type"] == "thread.snapshot"
            ):
                message["payload"] = dict(
                    request_id=message["id"],
                    messages=[],
                    project_key=None,
                    active_run=None,
                    open_gate=None,
                )
                ws.send(json.dumps(message))

        ws.on_message(receive)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.context.add_cookies(
            [
                {
                    "name": "__Host-osimos-t3-pair",
                    "value": "previous",
                    "url": "https://studio.example.test",
                    "secure": True,
                }
            ]
        )
        page.route("**/*", serve)
        page.route_web_socket("**/ws", socket)
        page.goto("https://studio.example.test", wait_until="domcontentloaded")
        frame = page.get_by_title("T3", exact=True)
        if arrival in {"late selection", "after pairing"}:
            expect(frame).to_have_attribute("src", native + "/#token=pair-1")
            token = "#token=pair-2" if arrival == "late selection" else ""
            expect(frame).to_have_attribute("src", native + "/" + thread["thread_id"] + token)
        else:
            retry = page.get_by_role("button", name="Retry")
            expect(retry).to_be_visible(timeout=10_000)
            retry.click()
            expect(frame).to_be_visible()
        browser.close()
