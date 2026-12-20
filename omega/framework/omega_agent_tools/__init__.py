"""Offline tools for auditable Agent Skills bundles."""
__version__ = "0.15.0"
__all__ = ["SkillError", "inspect", "resolve", "snapshot", "verify"]

def __getattr__(name):
    if name in __all__:
        from . import core
        return getattr(core,name)
    raise AttributeError(name)
