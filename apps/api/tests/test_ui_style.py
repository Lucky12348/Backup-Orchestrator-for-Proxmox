"""UI_STYLE (Phase 9.1): "bay" on a new install, "classic" on one already in use."""

import pytest

from app.models import AppSetting
from app.services import settings_service, setup_wizard

ADMIN = {"username": "admin", "password": "correct horse battery"}


def _in_use(db) -> None:
    from datetime import datetime, timezone

    setup_wizard.save_progress(db, step="done")
    db.get(setup_wizard.SetupProgress, 1).completed_at = datetime.now(timezone.utc)
    db.commit()


def test_a_new_install_opens_with_console_and_keeps_it_once_in_use(db):
    settings_service.ensure_ui_style(db)
    assert settings_service.effective_settings(db).ui_style == "console"
    _in_use(db)
    settings_service.ensure_ui_style(db)  # the next start
    assert settings_service.effective_settings(db).ui_style == "console"


def test_an_install_in_use_keeps_classic_until_the_operator_changes_it(db):
    _in_use(db)
    settings_service.ensure_ui_style(db)
    assert settings_service.effective_settings(db).ui_style == "classic"
    settings_service.update_settings(db, {"UI_STYLE": "bay"})
    settings_service.ensure_ui_style(db)
    assert settings_service.effective_settings(db).ui_style == "bay"


def test_an_unknown_value_reads_as_console_and_is_left_alone(db):
    """Stored by a later version, then PBO was put back."""
    db.add(AppSetting(key="UI_STYLE", value="hologram"))
    db.commit()
    settings_service.ensure_ui_style(db)
    assert db.get(AppSetting, "UI_STYLE").value == "hologram"
    assert settings_service.effective_settings(db).ui_style == "console"
    shown = {item["key"]: item["value"] for item in settings_service.settings_view(db, ["appearance"])}
    assert shown["UI_STYLE"] == "console"


def test_the_style_is_known_before_any_account(client, session_factory):
    with session_factory() as db:
        settings_service.ensure_ui_style(db)
    assert client.get("/api/v1/setup/status").json()["ui_style"] == "console"


@pytest.mark.parametrize(("value", "status"), [("console", 200), ("bay", 200), ("matrix", 200), ("phrase", 200), ("hologram", 422), ("", 422)])
def test_only_the_styles_that_exist_are_accepted(client, value, status):
    assert client.post("/api/v1/setup/admin", json=ADMIN).status_code == 201
    accent = client.patch("/api/v1/settings", json={"values": {"UI_ACCENT": "teal"}})
    assert accent.status_code == 200
    assert client.patch("/api/v1/settings", json={"values": {"UI_STYLE": value}}).status_code == status
    items = {item["key"]: item["value"] for item in client.get("/api/v1/settings").json()}
    # The accent only shows in "classic": another style does not forget it.
    assert items["UI_ACCENT"] == "teal" and items["UI_STYLE"] == (value if status == 200 else "console")
