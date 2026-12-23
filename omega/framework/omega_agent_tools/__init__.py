"""Offline tools for auditable Agent Skills bundles."""
from .supply.release import current as _current

__version__ = _current()
__all__ = ["SkillError", "inspect", "resolve", "snapshot", "verify"]

def __getattr__(name):
    if name in __all__:
        from . import core
        return getattr(core,name)
    raise AttributeError(name)


def _legacy_environment():
    import os
    from pathlib import Path
    for key, value in list(os.environ.items()):
        if key.startswith("ZENITH_"):
            os.environ.setdefault("ZEYIN_" + key[7:], value)
    old = Path.home() / ".zenith"
    if old.is_dir() and not (Path.home() / ".zeyin").exists():
        os.environ.setdefault("ZEYIN_LEARN_HOME", str(old / "learning"))
        os.environ.setdefault("ZEYIN_MEM0_HOME", str(old / "mem0"))


_legacy_environment()
