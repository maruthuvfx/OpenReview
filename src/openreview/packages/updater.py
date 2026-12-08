"""
Software Update Checker for OpenReview.
Supports querying GitHub Releases API and internal studio manifest URLs.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import urllib.request
import urllib.error
import zipfile
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

try:
    from openreview import __version__ as CURRENT_VERSION
except Exception:
    CURRENT_VERSION = "2.1.0"

GITHUB_RELEASES_URL = "https://api.github.com/repos/maruthuvfx/OpenReview/releases/latest"


@dataclass
class UpdateInfo:
    """Status details regarding software version and updates."""
    current_version: str
    latest_version: str
    is_update_available: bool
    release_title: str = ""
    release_notes: str = ""
    download_url: str = ""
    published_at: str = ""
    error_message: str = ""


def parse_version_tuple(v_str: str) -> Tuple[int, ...]:
    """Extract numeric components from a semantic version string (e.g. 'v0.2.1-beta' -> (0, 2, 1))."""
    nums = re.findall(r"\d+", v_str)
    return tuple(int(x) for x in nums) if nums else (0, 0, 0)


def _select_platform_asset_url(assets: list, fallback_url: str) -> str:
    """Select the release asset matching the current OS, falling back to the first asset."""
    if sys.platform == "win32":
        tokens = ("win", ".exe", ".msi", ".zip")
    elif sys.platform == "darwin":
        tokens = ("mac", "darwin", "osx", ".dmg")
    else:
        tokens = ("linux", ".appimage", ".tar.gz", ".deb")

    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name", "")).lower()
        if any(tok in name for tok in tokens):
            url = asset.get("browser_download_url", "")
            if url:
                return url

    first = assets[0] if isinstance(assets[0], dict) else {}
    return first.get("browser_download_url", fallback_url) or fallback_url


class SoftwareUpdater:
    """Checks for software updates across GitHub or Studio channels."""

    def __init__(self, current_version: str = CURRENT_VERSION):
        self.current_version = current_version

    def check_for_updates(
        self,
        channel: str = "github",
        custom_url: Optional[str] = None,
        timeout: float = 5.0,
    ) -> UpdateInfo:
        """
        Query the update endpoint and return UpdateInfo.
        If custom_url is provided, it takes precedence.
        """
        url = custom_url if custom_url else GITHUB_RELEASES_URL

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"OpenReview-Updater/{self.current_version} (Python/urllib)",
                "Accept": "application/json",
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as e:
            return UpdateInfo(
                current_version=self.current_version,
                latest_version=self.current_version,
                is_update_available=False,
                error_message=f"Network error checking for updates: {e}",
            )
        except Exception as e:
            return UpdateInfo(
                current_version=self.current_version,
                latest_version=self.current_version,
                is_update_available=False,
                error_message=f"Failed to parse update manifest: {e}",
            )

        # Parse release payload (GitHub API format or Studio manifest format)
        tag = data.get("tag_name", data.get("version", self.current_version))
        latest_ver = tag.lstrip("v")
        title = data.get("name", f"OpenReview {tag}")
        notes = data.get("body", data.get("description", "No release notes provided."))
        download_url = data.get("html_url", data.get("download_url", ""))

        # Check if assets contain an OS-matching installer or direct link
        assets = data.get("assets", [])
        if assets and isinstance(assets, list):
            download_url = _select_platform_asset_url(assets, download_url)

        curr_tuple = parse_version_tuple(self.current_version)
        latest_tuple = parse_version_tuple(latest_ver)
        has_update = latest_tuple > curr_tuple

        return UpdateInfo(
            current_version=self.current_version,
            latest_version=latest_ver,
            is_update_available=has_update,
            release_title=title,
            release_notes=notes,
            download_url=download_url,
            published_at=data.get("published_at", ""),
        )


def download_and_stage_update(
    update_info: UpdateInfo,
    staging_dir: Optional[str] = None,
    timeout: float = 30.0,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> Tuple[bool, str, bool]:
    """
    Download the release asset in the background, verify integrity, and stage installation.
    Returns (success, path_or_error, is_frozen_script):
      - For frozen builds (PyInstaller), writes an apply_update script to run on exit and sets is_frozen_script=True.
      - For non-frozen/source installs, returns the verified downloaded file path and is_frozen_script=False.
    """
    url = update_info.download_url
    if not url:
        return False, "No download URL available for this release.", False

    base_dir = staging_dir or os.path.join(tempfile.gettempdir(), f"openreview_update_{update_info.latest_version}")
    os.makedirs(base_dir, exist_ok=True)
    filename = os.path.basename(url.split("?")[0]) or f"OpenReview-{update_info.latest_version}.zip"
    dest_path = os.path.join(base_dir, filename)

    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"OpenReview-Updater/{update_info.current_version}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            with open(dest_path, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)
    except Exception as e:
        return False, f"Failed to download update: {e}", False

    if not os.path.exists(dest_path) or os.path.getsize(dest_path) == 0:
        return False, "Downloaded update file is empty.", False

    if dest_path.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(dest_path, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    return False, f"Corrupted zip archive entry: {bad}", False
        except Exception as e:
            return False, f"Invalid update archive: {e}", False

    if getattr(sys, "frozen", False):
        app_dir = os.path.dirname(sys.executable)
        pid = os.getpid()
        if sys.platform == "win32":
            script_path = os.path.join(base_dir, "apply_update.bat")
            with open(script_path, "w", encoding="utf-8") as sf:
                sf.write(
                    f"@echo off\r\n"
                    f":waitloop\r\n"
                    f"tasklist /FI \"PID eq {pid}\" | find \"{pid}\" >nul\r\n"
                    f"if not errorlevel 1 (\r\n"
                    f"  timeout /t 1 /nobreak >nul\r\n"
                    f"  goto waitloop\r\n"
                    f")\r\n"
                    f"powershell -NoProfile -Command \"Expand-Archive -LiteralPath '{dest_path}' -DestinationPath '{app_dir}' -Force\"\r\n"
                    f"start \"\" \"{sys.executable}\"\r\n"
                )
            return True, script_path, True
        else:
            script_path = os.path.join(base_dir, "apply_update.sh")
            with open(script_path, "w", encoding="utf-8") as sf:
                sf.write(
                    f"#!/bin/sh\n"
                    f"while kill -0 {pid} 2>/dev/null; do sleep 1; done\n"
                    f"unzip -o '{dest_path}' -d '{app_dir}'\n"
                    f"'{sys.executable}' &\n"
                )
            os.chmod(script_path, 0o755)
            return True, script_path, True

    return True, dest_path, False
