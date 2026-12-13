"""Single source of application and release version."""
import re
from pathlib import Path

def read_version(path=None):
    value = Path(path or Path(__file__).with_name("VERSION")).read_text(encoding="ascii").strip()
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-(?:dev|rc)\.(?:0|[1-9][0-9]*))?", value):
        raise ValueError("Invalid Guildwatch version")
    return value

VERSION = read_version()
