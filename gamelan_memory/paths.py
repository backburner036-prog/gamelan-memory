"""Path validation for user/LLM-supplied CLI arguments.

The CLI is routinely driven by coding agents, so a faulty or manipulated
argument must not be able to read, write, or delete files anywhere on the
machine (Sonar pythonsecurity:S8707). Every path that comes from the
command line is therefore confined to two roots:

- the current working directory tree (the project the user is working in;
  ``cd`` to another directory first to write there), and
- the system temporary directory tree (tests, scratch output).

``..`` components are rejected outright, and the fully resolved path
(symlinks included) must stay inside one of those roots, so a symlink
inside the project cannot be used to escape it either.
"""

from __future__ import annotations

import tempfile
from pathlib import Path


def _allowed_bases() -> tuple[Path, Path]:
    return (Path.cwd().resolve(), Path(tempfile.gettempdir()).resolve())


def resolve_safe_path(path: str | Path) -> Path:
    """Resolve ``path`` and require it to stay under cwd or the temp dir.

    Raises ``ValueError`` for empty paths, NUL bytes, ``..`` components,
    and any path whose resolved location escapes the allowed roots.
    """
    raw = str(path)
    if not raw or "\x00" in raw:
        raise ValueError(f"Invalid path: {path!r}")
    candidate = Path(raw)
    if ".." in candidate.parts:
        raise ValueError(
            f"Path must not contain '..' components: {raw!r}. "
            "Use a path inside the current directory instead."
        )
    resolved = candidate.resolve() if candidate.is_absolute() else (Path.cwd() / candidate).resolve()
    bases = _allowed_bases()
    if not any(resolved.is_relative_to(base) for base in bases):
        raise ValueError(
            f"Path escapes the allowed directories: {raw!r}. "
            "Paths must stay inside the current working directory or the "
            "system temporary directory; cd to the target directory first "
            "to write there."
        )
    return resolved
