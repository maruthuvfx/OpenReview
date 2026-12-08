import io
import json
import os
import tempfile
import zipfile
from unittest.mock import patch, MagicMock
from openreview import __version__ as APP_VERSION
from openreview.core.preferences import UserPreferences
from openreview.packages.updater import (
    CURRENT_VERSION,
    GITHUB_RELEASES_URL,
    SoftwareUpdater,
    download_and_stage_update,
    parse_version_tuple,
    UpdateInfo,
)


def test_parse_version():
    assert parse_version_tuple("v1.2.3") == (1, 2, 3)
    assert parse_version_tuple("0.1.0") == (0, 1, 0)
    assert parse_version_tuple("2.10.4-beta") == (2, 10, 4)
    assert parse_version_tuple("invalid") == (0, 0, 0)


def test_updater_no_update():
    updater = SoftwareUpdater(current_version="1.0.0")
    mock_response = MagicMock()
    mock_response.__enter__.return_value = mock_response
    mock_response.read.return_value = json.dumps(
        {
            "tag_name": "v1.0.0",
            "name": "Version 1.0.0",
            "body": "No changes.",
            "html_url": "https://github.com/vfx/openreview/releases/tag/v1.0.0",
            "assets": [],
        }
    ).encode("utf-8")

    with patch("urllib.request.urlopen", return_value=mock_response):
        info = updater.check_for_updates()
        assert info.is_update_available is False
        assert info.latest_version == "1.0.0"


def test_updater_has_newer_release():
    updater = SoftwareUpdater(current_version="0.1.0")
    mock_response = MagicMock()
    mock_response.__enter__.return_value = mock_response
    mock_response.read.return_value = json.dumps(
        {
            "tag_name": "v0.1.5",
            "name": "OpenReview 0.1.5",
            "body": "Performance improvements and bug fixes.",
            "html_url": "https://github.com/vfx/openreview/releases/tag/v0.1.5",
            "assets": [
                {
                    "name": "OpenReview-0.1.5-Windows-x64.zip",
                    "browser_download_url": "https://github.com/downloads/OpenReview-0.1.5.zip"
                }
            ],
        }
    ).encode("utf-8")

    with patch("urllib.request.urlopen", return_value=mock_response):
        info = updater.check_for_updates()
        assert info.is_update_available is True
        assert info.latest_version == "0.1.5"
        assert info.download_url == "https://github.com/downloads/OpenReview-0.1.5.zip"
        assert "Performance improvements" in info.release_notes


def test_updater_defaults_match_repo_and_version():
    assert GITHUB_RELEASES_URL == "https://api.github.com/repos/maruthuvfx/OpenReview/releases/latest"
    assert CURRENT_VERSION == APP_VERSION


def test_update_preferences_defaults():
    prefs = UserPreferences()
    assert prefs.auto_check_updates is True
    assert prefs.auto_install_updates is False
    assert prefs.update_channel == "github"
    assert prefs.update_custom_url == ""


def test_download_and_stage_update_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("OpenReview/version.txt", "2.2.0")
    zip_bytes = buf.getvalue()

    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.headers = {"Content-Length": str(len(zip_bytes))}
    mock_resp.read.side_effect = [zip_bytes, b""]

    info = UpdateInfo(
        current_version="2.1.0",
        latest_version="2.2.0",
        is_update_available=True,
        download_url="https://github.com/maruthuvfx/OpenReview/releases/download/v2.2.0/OpenReview-2.2.0-win64.zip",
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("urllib.request.urlopen", return_value=mock_resp):
            ok, staged_path, is_frozen = download_and_stage_update(info, staging_dir=tmpdir)
        assert ok is True
        assert is_frozen is False
        assert os.path.exists(staged_path)


def test_mainwindow_update_notification_and_opt_out(qtbot):
    from openreview.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    assert window._update_notify_btn.isVisible() is False

    info = UpdateInfo(
        current_version="2.1.0",
        latest_version="2.2.0",
        is_update_available=True,
        release_title="OpenReview v2.2.0",
        download_url="https://github.com/maruthuvfx/OpenReview/releases/download/v2.2.0/OpenReview-2.2.0-win64.zip",
    )
    window._on_background_update_checked(info)
    assert window._update_notify_btn.isHidden() is False
    assert "2.2.0" in window._update_notify_btn.text()

    # Verify auto_check_updates=False skips background check
    window.pref_mgr.prefs.auto_check_updates = False
    with patch("threading.Thread") as mock_thread:
        window._start_background_update_check()
        assert mock_thread.called is False

