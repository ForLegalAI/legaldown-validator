"""Reading a document with its files: the main file, the files it includes, and its
LegalDown attachment files (§12)."""
from __future__ import annotations

from ..frontmatter import begins_with_frontmatter
from ..inline import IN_COMMENT, IN_DIRECTIVE
from ..parser import parse
from ..source import Node, SourceFile
from .access import is_legaldown
from .conditions import Questions
from .content import ContentCheck, holds_condition, path_message
from .metadata import MetadataCheck, is_newer
from .parts import Check, Include, Part


def read_document(check: Check, main: Part, *, template: bool | None = None) -> MetadataCheck:
    """Read *main* and the files it is made of into *check*, and check each of them on its own.
    *template*: whether it is a template, None for what its content says."""
    check.parts.append(main)
    metadata = main.file.document.metadata
    front = main.file.frontmatter
    readable = front is not None and front.error is None
    if readable and isinstance(metadata.questions, dict):
        check.questions = Questions(metadata.questions)
    declared = front.root.get("legaldown") if readable and front is not None else None
    if declared is not None and declared.kind == "text":
        check.newer_version = is_newer(declared.text)
    frontmatter = MetadataCheck(check, main)
    if main.role == "main":
        frontmatter.run()
        used = _find_includes(check, main)
        _read_attachments(check, main, frontmatter, used)
    elif front is not None:
        check.report("fragment-has-frontmatter", main, 1, _HAS_FRONTMATTER)
        frontmatter.root = None
    if template is not None:
        check.is_template = template
    if not check.is_template and template is None:
        check.is_template = (
            readable and main.role == "main" and "questions" in (front.root.entries if front is not None else {})
            or any(entry.presence for entry in frontmatter.attachments)
            or any("when" in entry.value.entries and not entry.value.entries["when"].value.empty for entry in frontmatter.attachments)
            or any(holds_condition(part) for part in check.parts)
        )
    ContentCheck(check, main).run()
    nodes = {id(include.part): include.node for include in main.includes.values()}
    for part in check.parts[1:]:
        if part.role == "include":
            part.presence = main.presence_of(nodes[id(part)])
        ContentCheck(check, part).run()
    check.parts.sort(key=lambda part: part.order)
    check.uses.sort(key=lambda use: check.position(use.part, use.line))
    check.definitions.sort(key=lambda each: check.position(each.part, each.line))
    return frontmatter


_HAS_FRONTMATTER = "an included file or attachment file is body text without frontmatter; its first line is '---'"


def _find_includes(check: Check, main: Part) -> dict[str, str]:
    """Read the files that *main* includes. Gives the files used so far, for fragment-repeated."""
    used: dict[str, str] = {}
    for node in main.file.top_level():
        if node.kind != "paragraph" or "{{include:" not in node.texts[0].text:
            continue
        found = node.texts[0].scan
        directives = [each for each in found.directives if each.name == "include" and not each.malformed]
        if len(found.directives) != 1 or not directives or not _stands_alone(node):
            continue
        directive = directives[0]
        include = Include(node, directive, node.texts[0].line(directive.start))
        main.includes[id(node)] = include
        _read_include(check, main, include, used)
    return used


def _stands_alone(node: Node) -> bool:
    text = node.texts[0]
    view = text.scan.view
    marker = text.markers.marker
    if marker is not None and not marker.identifier:
        view = view[:text.markers.span[0]] + view[text.markers.span[1]:]
    return not view.replace(IN_DIRECTIVE, " ").replace(IN_COMMENT, " ").strip(" \t\n")


def _read_include(check: Check, main: Part, include: Include, used: dict[str, str]) -> None:
    path, line = include.directive.positional or "", include.line
    if not path:
        check.report("include-file-missing", main, line, "'{{include:}}' names no file")
        return
    include.name = check.access.join(main.path, path)
    if not is_legaldown(path) and not check.access.problem(include.name, path):
        check.report("include-not-legaldown", main, line, f"'{path}' is no LegalDown file (.lgd, .legaldown, .legal.md)")
        check.skip(include.name, "fragment", main, line, mentioned=False)
        return
    not_read = len(check.unread)
    include.part = _fragment(check, main, path, include.name, line, "include", used)
    include.unread = len(check.unread) > not_read  # (a file that is used twice is read, at its first place)
    if include.part is None:
        return
    section = include.node.section
    include.part.above = section.level if section is not None else 0
    include.part.in_preamble = section is None
    include.part.order = (1, line)


def _fragment(
    check: Check, main: Part, path: str, name: str, line: int, role: str, used: dict[str, str]
) -> Part | None:
    """The included file or attachment file *path*, None when it is not read or not used."""
    access = check.access
    if problem := access.problem(name, path):
        check.report(problem, main, line, path_message(problem, path))
        check.skip(name, "fragment", main, line, mentioned=False)
        return None
    found = access.look(name)
    if found == "outside":
        check.report("path-outside-root", main, line, path_message("path-outside-root", path))
        check.skip(name, "fragment", main, line, mentioned=False)
        return None
    identity = access.identity(name)
    if identity in used:
        check.report("fragment-repeated", main, line, f"the document already uses the file '{path}', and a file is used once")
        return None
    used[identity] = name
    text = access.read(name) if found == "there" else None
    if text is None:
        if found == "missing":
            rule = "include-file-missing" if role == "include" else "attachment-file-missing"
            check.report(rule, main, line, access.absent(name, path))
        check.skip(name, "fragment", main, line)
        return None
    document = parse(text, filename=name, on_frontmatter_error="keep")
    part = Part(SourceFile("", name, document=document), "include" if role == "include" else "attachment", name=name, path=name)
    check.parts.append(part)
    if begins_with_frontmatter(part.file.source):
        check.report("fragment-has-frontmatter", part, 1, _HAS_FRONTMATTER)
    return part


def _read_attachments(check: Check, main: Part, metadata: MetadataCheck, used: dict[str, str]) -> None:
    for entry in metadata.attachments:
        path = entry.texts.get("file")
        if path is None:
            continue
        line = entry.lines["file"]
        name = check.access.join(main.path, path)
        if is_legaldown(path):
            part = _fragment(check, main, path, name, line, "attachment", used)
            if part is not None:
                part.above = 1
                part.order = (2, entry.index)
                part.attachment = entry.index
                part.presence = entry.presence
            continue
        if problem := check.access.problem(name, path):
            check.report(problem, main, line, path_message(problem, path))
            continue
        found = check.access.look(name)
        if found == "missing":
            check.report("attachment-file-missing", main, line, f"the file '{path}' does not exist")
            check.skip(name, "existence", main, line, mentioned=False)
        elif found == "outside":
            check.report("path-outside-root", main, line, path_message("path-outside-root", path))
        elif found == "unread":
            check.skip(name, "existence", main, line)

