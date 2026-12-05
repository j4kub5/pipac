import os
import re
import configparser
from typing import List

def get_config_dir() -> str:
    """Get config directory."""
    config_home = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(config_home, "pipac")


def load_config() -> configparser.ConfigParser:
    """Load config file."""
    config = configparser.ConfigParser()
    config_file = os.path.join(get_config_dir(), "pipac.ini")
    if os.path.exists(config_file):
        config.read(config_file)
    return config


def get_lists(config: configparser.ConfigParser = None) -> List[str]:
    """Returns a list of strings pointing to package lists."""
    default_lists = []

    use_defaults = (
        config.getboolean("default", "use_default_lists", fallback=True)
        if config
        else True
    )

    if use_defaults:
        config_dir = get_config_dir()
        os.makedirs(config_dir, exist_ok=True)
        base_names = ["packages", os.uname().nodename]
        extensions = [".txt", ".org", ".md"]
        for name in base_names:
            for ext in extensions:
                path = os.path.join(config_dir, f"{name}{ext}")
                if os.path.exists(path):
                    default_lists.append(path)

    if config and config.has_section("lists"):
        default_lists.extend(
            os.path.expanduser(config.get("lists", option).strip())
            for option in config.options("lists")
            if config.get("lists", option).strip()
        )

    return default_lists



def flatpak_settings(config: configparser.ConfigParser) -> tuple[str, str]:
    scope = config.get("flatpak", "scope", fallback="system").strip()
    remote = config.get("flatpak", "remote", fallback="flathub").strip()
    if scope not in ("system", "user"):
        raise ValueError("Flatpak scope must be system or user")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", remote):
        raise ValueError("Invalid Flatpak remote name")
    return scope, remote
