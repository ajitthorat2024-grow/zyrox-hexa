"""The product display name is "MailDesk AI": API titles, OTP issuer, no logo files."""

import base64
import json
from pathlib import Path
from urllib.parse import quote

from apps.api.main import app
from zyrox.auth import totp

ROOT = Path(__file__).parents[2]
DASH = ROOT / "apps" / "dashboard"
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()  # the RFC 6238 test key


def test_the_api_title_is_maildesk_ai_api() -> None:
    assert app.openapi()["info"]["title"] == "MailDesk AI API"


def test_the_exported_openapi_file_matches_the_app_title() -> None:
    exported = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert exported["info"]["title"] == "MailDesk AI API"


def test_openapi_info_has_no_zyrox_display_name() -> None:
    for info in (
        app.openapi()["info"],
        json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))["info"],
    ):
        text = json.dumps(info)
        assert "MailDesk AI" in text
        for old in ("ZYROX", "Zyrox", "Hexa"):
            assert old not in text


def test_the_project_description_names_maildesk_ai_not_zyrox() -> None:
    head = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    description = next(line for line in head.splitlines() if line.startswith("description"))
    assert "MailDesk AI" in description
    assert "Zyrox" not in description and "ZYROX" not in description


def test_the_default_otp_issuer_is_maildesk_ai() -> None:
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP", "neha@acme-retail.example")
    assert uri.startswith("otpauth://totp/MailDesk%20AI%3Aneha%40acme-retail.example?secret=")
    assert uri.endswith("&issuer=MailDesk%20AI")
    assert "Zyrox" not in uri


def test_the_issuer_can_still_be_chosen_by_the_caller() -> None:
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP", "a@b.example", issuer="Other Co")
    assert uri.startswith(f"otpauth://totp/{quote('Other Co:a@b.example')}?")
    assert "issuer=Other%20Co" in uri


def test_the_issuer_does_not_change_the_codes() -> None:
    # RFC 6238 vector: at t=59 the code for the test key is 287082; the issuer is not an input.
    default_uri = totp.provisioning_uri(RFC_SECRET, "x@y.example")
    other_uri = totp.provisioning_uri(RFC_SECRET, "x@y.example", issuer="Zyrox Hexa")
    assert f"secret={RFC_SECRET}" in default_uri and f"secret={RFC_SECRET}" in other_uri
    assert totp.verify(RFC_SECRET, "287082", None, now=59) is not None
    assert totp.verify(RFC_SECRET, "287083", None, now=59) is None


def test_the_dashboard_has_no_logo_or_favicon_file() -> None:
    assert not (DASH / "public" / "logo.svg").exists()
    assert not list((DASH / "public").glob("favicon*")) if (DASH / "public").exists() else True


def test_the_layout_sets_the_title_and_no_icon() -> None:
    layout = (DASH / "src" / "app" / "layout.tsx").read_text(encoding="utf-8")
    assert 'title: "MailDesk AI"' in layout
    assert "logo.svg" not in layout
    assert "icons" not in layout


def test_the_logo_component_is_plain_text() -> None:
    logo = (DASH / "src" / "components" / "Logo.tsx").read_text(encoding="utf-8")
    assert "MailDesk AI" in logo
    for drawing in ("<svg", "<path", "<circle", "<img", "viewBox"):
        assert drawing not in logo


def test_the_mock_login_error_uses_the_new_name() -> None:
    handlers = (DASH / "src" / "mocks" / "handlers.ts").read_text(encoding="utf-8")
    assert "does not belong to any MailDesk AI workspace." in handlers
