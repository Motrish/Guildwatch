"""Non-secret migration warnings; canonical nonempty settings take precedence."""
import os
import warnings

def setting(name, default="", environ=None):
    if not name.startswith("GUILDWATCH_"):
        raise ValueError("Expected canonical Guildwatch setting")
    values = os.environ if environ is None else environ
    legacy = "GUILDSYNC_" + name[len("GUILDWATCH_"):]
    new, old = values.get(name), values.get(legacy)
    if new and old and new != old:
        warnings.warn(f"Conflicting {name} and {legacy}; using {name}", RuntimeWarning, stacklevel=2)
    return new or old or default
