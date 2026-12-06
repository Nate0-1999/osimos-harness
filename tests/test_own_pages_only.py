"""The app's socket and routes answer only its own pages and this computer's own programs."""

import pytest
from fastapi.testclient import TestClient
from starlette.routing import Route
from starlette.websockets import WebSocketDisconnect

from harness import daemon, packaged
from harness.daemon import _RACK_FRAME_CSP

PORT = 19123
PAGE = f"http://127.0.0.1:{PORT}"
OTHER = "https://other.example"
NOT_THE_PAGE = (OTHER, "null", f"http://127.0.0.1:{PORT + 1}", f"http://rack.localhost:{PORT}")
FRAME = {
    "host": f"rack.localhost:{PORT}",
    "sec-fetch-site": "cross-site",
    "sec-fetch-mode": "navigate",
    "sec-fetch-dest": "iframe",
}


@pytest.fixture(params=["osimos up", "harness dev"])
def served(request, tmp_path, monkeypatch):
    """Each factory the product serves, with every part real except the built page files."""
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("stage")
    (web / "assets" / "module.js").write_text("module")
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OSIMOS_PALACE_MODE", "standalone")
    monkeypatch.setenv("MACHINE_ID", "fixture-machine")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(packaged, "_runtime_web_assets", lambda: (web, None))
    monkeypatch.setattr(daemon, "DEFAULT_WEB_DIST", web)
    app = packaged.create_app() if request.param == "osimos up" else daemon.serve_dev_app()
    return TestClient(app, base_url=PAGE, client=("127.0.0.1", 51001))


def _socket_opens(client, **headers) -> bool:
    try:
        # The test client names its own host on a socket unless it is told the page's.
        with client.websocket_connect("/ws", headers={"host": f"127.0.0.1:{PORT}", **headers}):
            return True
    except WebSocketDisconnect:
        return False


def test_this_computers_programs_and_the_apps_own_page_are_served(served):
    """ADR-015: the owner's command line, launcher and page keep commanding the app."""
    assert served.get("/").text == "stage"
    assert served.get("/v1/identity").status_code == 200
    assert _socket_opens(served)
    for host in (f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"[::1]:{PORT}"):
        own = {"host": host, "origin": f"http://{host}"}
        assert served.get("/v1/identity", headers=own).status_code == 200
        # The page's own write reaches its route, which answers for itself.
        assert served.put("/v1/spend-walls", headers=own).status_code == 422
        assert _socket_opens(served, **own, **{"sec-fetch-site": "same-origin"})


def test_only_the_apps_own_page_opens_the_live_socket(served):
    """ADR-015: the socket that starts runs and returns conversations opens for the app's page."""
    for origin in NOT_THE_PAGE:
        assert not _socket_opens(served, origin=origin)
    for site in ("cross-site", "same-site"):
        assert not _socket_opens(served, **{"sec-fetch-site": site})


def test_only_the_apps_own_page_reaches_a_route(served):
    """ADR-015: every route, with or without a body, answers the app's page and no other."""
    routes = [route for route in served.app.routes if isinstance(route, Route)]
    assert len(routes) > 50
    elsewhere = [{"origin": origin} for origin in NOT_THE_PAGE]
    # A request that carries no Origin still says where it came from.
    elsewhere += [{"sec-fetch-site": site} for site in ("cross-site", "same-site")]
    for headers in elsewhere:
        for route in routes:
            for method in route.methods:
                answer = served.request(method, route.path, headers=headers)
                assert (answer.status_code, answer.content) == (403, b""), (method, route.path)
        # The page's own files are mounted, not routed; they answer the same way.
        for path in ("/", "/assets/module.js"):
            assert served.get(path, headers=headers).status_code == 403
    twice = [("origin", PAGE), ("origin", OTHER)]
    assert served.get("/v1/identity", headers=twice).status_code == 403


def test_a_name_that_is_not_this_computers_reaches_nothing(served):
    """ADR-015: only this computer's own names address the app, with or without an Origin."""
    for host in (f"other.example:{PORT}", "other.example", f"127.0.0.1.other.example:{PORT}", ""):
        for headers in ({"host": host}, {"host": host, "origin": f"http://{host}"}):
            assert served.get("/", headers=headers).status_code == 403
            assert served.get("/v1/identity", headers=headers).status_code == 403
            assert served.post("/v1/rack/scorers/retrain", headers=headers).status_code == 403
            assert not _socket_opens(served, **headers)
    # A relay in front of the app does not make its callers local.
    for name in ("forwarded", "x-forwarded-for", "x-forwarded-host"):
        assert served.get("/v1/identity", headers={name: "198.51.100.7"}).status_code == 403
    away = TestClient(served.app, base_url=PAGE, client=("198.51.100.7", 51001))
    assert away.get("/v1/identity").status_code == 403


def test_a_link_from_elsewhere_opens_the_page_and_nothing_more(served):
    """ADR-015: following a link shows the owner the page; it gives the linking site no route."""
    for site in ("cross-site", "same-site"):
        link = {"sec-fetch-site": site, "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}
        page = served.get("/", headers=link)
        assert (page.status_code, page.text) == (200, "stage")
        assert page.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert served.get("/v1/identity", headers=link).status_code == 403
        assert served.post("/", headers=link).status_code == 403
        # The page is never shown inside another site's frame.
        assert served.get("/", headers={**link, "sec-fetch-dest": "iframe"}).status_code == 403


def test_module_frames_load_under_their_content_policy(served):
    """ADR-018: a module's frame on its own local name loads its files and may call nobody."""
    frame = served.get("/?rack_module=conversation&theme=nocturne", headers=FRAME)
    assert (frame.status_code, frame.text) == (200, "stage")
    assert frame.headers["content-security-policy"] == _RACK_FRAME_CSP
    assert "connect-src 'none'" in _RACK_FRAME_CSP
    inside = {"host": FRAME["host"], "sec-fetch-site": "same-origin"}
    assert served.get("/assets/module.js", headers=inside).text == "module"
    # Only the frame's own document is handed across sites.
    assert served.get("/assets/module.js", headers=FRAME).status_code == 403
    assert served.post("/?rack_module=conversation", headers=FRAME).status_code == 403


def test_the_launcher_opens_the_t3_window(served, monkeypatch):
    """ADR-015: `osimos t3 open` sends no Origin and still reaches this home's own route."""
    import webbrowser

    from harness.t3_front import FrontServer

    opened = []

    async def browser_url(self):
        return "http://127.0.0.1:1/#token=fixture"

    monkeypatch.setattr(FrontServer, "browser_url", browser_url)
    monkeypatch.setattr(webbrowser, "open_new", lambda url: opened.append(url) or True)
    window = {"x-osimos-window": "fixture-machine"}
    assert served.post("/v1/t3/front/open", headers=window).json() == {"opened": True}
    assert opened == ["http://127.0.0.1:1/#token=fixture"]
    assert served.post("/v1/t3/front/open", headers={**window, "origin": OTHER}).status_code == 403
    assert opened == ["http://127.0.0.1:1/#token=fixture"]


@pytest.mark.parametrize("route", ["frame", "voice", "state"])
def test_front_accepts_the_daemons_localhost_page(served, monkeypatch, route):
    """ADR-015: the daemon's own localhost page needs access to its T3 conversation routes."""
    from unittest.mock import AsyncMock

    from harness.t3_front import FrontServer

    open_frame = AsyncMock(return_value={"bound": False})
    monkeypatch.setattr(FrontServer, "frame", open_frame)
    monkeypatch.setattr(FrontServer, "dictate", AsyncMock())
    host = f"localhost:{PORT}"
    body = {
        "thread": "00000000-0000-4000-8000-000000000001",
        "message_id": "00000000-0000-4000-8000-000000000002",
        "text": "Hello",
    }
    url = f"/v1/t3/front/{route}"
    if route == "state":
        url += "?thread=" + body["thread"]
    for origin in [PAGE.replace(str(PORT), str(PORT + 1)), OTHER, f"http://[::1]:{PORT}"]:
        assert (
            served.post(url, headers={"host": host, "origin": origin}, json=body).status_code == 403
        )
    response = served.post(url, headers={"host": host, "origin": f"http://{host}"}, json=body)
    assert response.status_code == 200
    if route == "frame":
        assert open_frame.await_args.args[0] == f"http://{host}"
