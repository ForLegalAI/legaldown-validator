"""Which files a document names, and what can be known of them (§2.3, §17.2)."""
from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ..files import (
    LoadFile,
    containment,
    file_loader,
    is_absolute_reference,
    loader_identity,
    names_below,
    relative_path,
)

LEGALDOWN_SUFFIXES = (".lgd", ".legaldown", ".legal.md")


def is_legaldown(path: str) -> bool:
    """True if *path* names a LegalDown file by its extension (§2.1)."""
    return path.endswith(LEGALDOWN_SUFFIXES)


@dataclass(slots=True)
class Access:
    """Reads the files a document names. A *name* is a path from the folder of the
    document, normalized (``join``), and may lead out of it (``../x.lgd``)."""

    load: LoadFile | None
    rooted: bool
    #: How many names the document is below the root, None when it is not within it.
    depth: int | None
    _texts: dict[str, str | None] = field(default_factory=dict)

    @classmethod
    def of(
        cls, path: Path | None, resolve: LoadFile | None, root: str | os.PathLike[str] | None
    ) -> Access:
        depth = None
        if root is not None:
            depth = 0 if path is None else names_below(path.parent, root)
        if resolve is None and path is not None:
            resolve = file_loader(path.parent, root=root)
        return cls(resolve, root is not None, depth)

    @staticmethod
    def join(folder_of: str, path: str) -> str:
        """*path*, as the file named *folder_of* writes it, as a name."""
        return posixpath.normpath(posixpath.join(posixpath.dirname(folder_of), path))

    def problem(self, name: str, written: str, *, source: str | None = None) -> str:
        """The rule that the path *written* breaks by its text alone (§2.3), or ``""``.
        *source*: an image path as it stands in the source."""
        if is_absolute_reference(written) or "\\" in (written if source is None else written + source):
            return "path-not-relative"
        return "path-outside-root" if containment(name, rooted=self.rooted, depth=self.depth) else ""

    def look(self, name: str) -> Literal["there", "missing", "outside", "unread"]:
        """Whether the file *name* exists: ``outside`` when a symbolic link takes it out of
        the root, ``unread`` when it cannot be known, because nothing here may look for it."""
        within_reach = relative_path(name, depth=self.depth if self.rooted else None)
        if self.load is None:
            return "unread"
        if within_reach is None:
            leads_out = name.startswith("../") and not self.rooted
            return "unread" if leads_out else "missing"
        find: Any = getattr(self.load, "find", None)
        if callable(find):
            found = find(name)
            if found in ("there", "missing", "outside"):
                return "unread" if found == "outside" and not self.rooted else found
        if self.read(name) is not None:
            return "there"
        return "missing" if is_legaldown(name) else "unread"

    def read(self, name: str) -> str | None:
        """The text of the file *name*, or None when it is not read."""
        if self.load is None or relative_path(name, depth=self.depth if self.rooted else None) is None:
            return None
        if name not in self._texts:
            self._texts[name] = self.load(name)
        return self._texts[name]

    def identity(self, name: str) -> str:
        """What is the same for two names of one file, symbolic links followed."""
        if self.load is None or relative_path(name, depth=self.depth if self.rooted else None) is None:
            return name
        return loader_identity(self.load, name) or name
