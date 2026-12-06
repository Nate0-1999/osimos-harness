"""Installed-wheel or editable-checkout factory for the owner app."""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI

from harness.daemon import _build_web, create_dev_app
from harness.onboarding import check_profile_package, osimos_home, require_writable_working_folder
from harness.phone import PhoneService
from harness.private_link import protect_entry

BUNDLED_WEB_DIST = Path(__file__).with_name("_web")
_CANONICAL_WEB_ROOT = Path(__file__).resolve().parents[2] / "web"
_SOURCE_BUILD_REMEDY = (
    "Osimos's web app is missing. Install Node.js, then run `npm ci && npm run build` "
    "in the checkout's `web` directory and run `osimos up` again."
)
_SOURCE_BUILD_FAILED_REMEDY = (
    "Osimos could not build its web app. Run `npm ci && npm run build` in the checkout's "
    "`web` directory, then run `osimos up` again."
)
_WHEEL_REINSTALL_REMEDY = (
    "Osimos's web app files are missing. Reinstall `osimos-harness`, then run `osimos up` again."
)


@dataclass(frozen=True, slots=True)
class WebAssetReadiness:
    """Read-only description of the web assets the packaged factory will use."""

    path: Path
    ready: bool
    buildable: bool
    refusal: str | None


def inspect_runtime_web_assets() -> WebAssetReadiness:
    """Inspect wheel or editable assets without changing the checkout."""

    if (BUNDLED_WEB_DIST / "index.html").is_file():
        return WebAssetReadiness(BUNDLED_WEB_DIST, True, False, None)

    checkout_dist = _CANONICAL_WEB_ROOT / "dist"
    if (_CANONICAL_WEB_ROOT / "package.json").is_file():
        if (checkout_dist / "index.html").is_file():
            return WebAssetReadiness(checkout_dist, True, False, None)
        if shutil.which("npm") is not None:
            return WebAssetReadiness(checkout_dist, False, True, None)
        return WebAssetReadiness(checkout_dist, False, False, _SOURCE_BUILD_REMEDY)

    return WebAssetReadiness(BUNDLED_WEB_DIST, False, False, _WHEEL_REINSTALL_REMEDY)


def _runtime_web_assets() -> tuple[Path, str | None]:
    """Resolve the same web build from a wheel or the canonical editable checkout."""

    readiness = inspect_runtime_web_assets()
    if readiness.ready:
        return readiness.path, None
    if readiness.buildable:
        try:
            _build_web(_CANONICAL_WEB_ROOT)
        except SystemExit:
            return readiness.path, _SOURCE_BUILD_FAILED_REMEDY
        if (readiness.path / "index.html").is_file():
            return readiness.path, None
        return readiness.path, _SOURCE_BUILD_FAILED_REMEDY
    return readiness.path, readiness.refusal


def create_app() -> FastAPI:
    """Compose the owner app from installed or canonical source assets."""

    check_profile_package(osimos_home())
    require_writable_working_folder()
    web_dist, missing_web_message = _runtime_web_assets()
    app = create_dev_app(
        web_dist,
        missing_web_message=missing_web_message or _SOURCE_BUILD_REMEDY,
    )
    home = osimos_home()
    phone = PhoneService(
        home, int(os.environ.get("OSIMOS_PORT", "8765")), t3=getattr(app.state, "t3_front", None)
    )
    app.router.add_event_handler("startup", phone.start)
    app.router.add_event_handler("shutdown", phone.stop)
    return protect_entry(app, home)
