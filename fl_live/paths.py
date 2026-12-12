"""Resolve the Wine prefix and FL user data shared by the installer and server."""

import getpass
import os
from pathlib import Path


def wine_prefix():
    return (
        Path(
            os.environ.get("FL_LIVE_WINEPREFIX")
            or os.environ.get("WINEPREFIX")
            or Path.home() / ".wine"
        )
        .expanduser()
        .resolve()
    )


def settings_directory():
    override = os.environ.get("FL_SETTINGS")
    if override:
        return Path(override).expanduser().resolve(strict=True)
    profiles = wine_prefix() / "drive_c/users"
    preferred = profiles / getpass.getuser() / "Documents/Image-Line/FL Studio/Settings"
    if preferred.is_dir():
        return preferred.resolve()
    candidates = {
        p.resolve()
        for p in profiles.glob("*/Documents/Image-Line/FL Studio/Settings")
        if p.is_dir()
    }
    if len(candidates) != 1:
        raise ValueError(
            "Set FL_SETTINGS to the FL Studio Settings directory for the intended Wine user."
        )
    return candidates.pop()
