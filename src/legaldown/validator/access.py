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
    normalized_path,
    relative_path,
)

LEGALDOWN_SUFFIXES = (".lgd", ".legaldown", ".legal.md")


def is_legaldown(path: str) -> bool:
    """True if *path* names a LegalDown file by its extension, in any letter case (§2.1)."""
    return path.lower().endswith(LEGALDOWN_SUFFIXES)


@dataclass(slots=True)
class Access:
    """Reads the files a document names. A *name* is a path from the folder of the
    document, normalized (``join``), and may lead out of it (``../x.lgd``)."""

    load: LoadFile | None
    rooted: bool
    #: How many names the document is below the root, None when it is not within it.
    depth: int | None
    #: The folder of the document as a path with ``/``, ``""`` when it is not known.
    folder: str = ""
    #: The files that were looked for: all those the document and its files name.
    named: set[str] = field(default_factory=set)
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
        folder = "" if path is None else Path(os.path.abspath(path.parent)).as_posix()
        return cls(resolve, root is not None, depth, folder)

    @staticmethod
    def join(folder_of: str, path: str) -> str:
        """*path*, as the file named *folder_of* writes it, as a name."""
        return normalized_path(posixpath.join(posixpath.dirname(folder_of), path))

    def problem(self, name: str, written: str, *, source: str | None = None) -> str:
        """The rule that the path *written* breaks by its text alone (§2.3), or ``""``.
        *source*: an image path as it stands in the source."""
        if is_absolute_reference(written) or "\\" in (written if source is None else written + source):
            return "path-not-relative"
        return "path-outside-root" if containment(name, rooted=self.rooted, depth=self.depth) else ""

    def look(self, name: str) -> Literal["there", "missing", "outside", "unread"]:
        """Whether the file *name* exists: ``outside`` when a symbolic link takes it out of
        the root, ``unread`` when it cannot be known, because nothing here may look for it."""
        self.named.add(name)
        within_reach = relative_path(name, depth=self.depth if self.rooted else None)
        if self.load is None:
            return "unread"
        if within_reach is None:
            leads_out = name.startswith("../") and not self.rooted
            return "unread" if leads_out else "missing"
        find: Any = getattr(self.load, "find", None)
        if callable(find):
            found = find(name)
            if found == "there" and is_legaldown(name) and self.read(name) is None:
                return "missing"  # it is not UTF-8: a file with another encoding counts as missing (§2.1)
            if found in ("there", "missing", "outside", "unread"):
                return "unread" if found == "outside" and not self.rooted else found
        if self.read(name) is not None:
            return "there"
        return "missing" if is_legaldown(name) else "unread"

    def absent(self, name: str, path: str) -> str:
        """The message for a file that is ``missing``, which the document names *path*."""
        find: Any = getattr(self.load, "find", None)
        if callable(find) and find(name) == "there":
            return f"the file '{path}' cannot be read as text in UTF-8"
        return f"the file '{path}' does not exist"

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
            return self._placed(name)
        return loader_identity(self.load, name) or self._placed(name)

    def _placed(self, name: str) -> str:
        """*name* from the root of the file system: ``../en/x.lgd`` is ``x.lgd`` for a document in ``en``."""
        return posixpath.normpath(posixpath.join(self.folder, name))
