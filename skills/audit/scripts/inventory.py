"""Read-only inventory and development rule discovery.

Scoped rule discovery and fence handling adapt Skill Builder v1.1.3
skills/skill-builder/scripts/instruction_audit.py (Alex Allen, MIT).
"""
from __future__ import annotations

from codecs import getincrementaldecoder
from collections import deque
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from urllib.parse import unquote


MAX_ENTRIES = 16_000
READ_CHUNK_BYTES = 256 * 1024

MARKETPLACES = (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json")
IDE_DIRS = {".github", ".cursor", ".claude", ".windsurf"}
VCS_METADATA = {".git", ".hg", ".svn"}
DEPENDENCIES = {
    ".venv", "venv", "node_modules", "__pycache__",
    ".next", ".nuxt", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
}
GENERATED = {"build", "dist", "target"}
PRIVATE_NAMES = {
    ".env", ".envrc", ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".ssh",
    ".aws", ".gnupg", "id_ed25519", "id_rsa", "secrets", "credentials",
    "credentials.json", "secrets.json", "secrets.yml", "secrets.yaml",
}
PRIVATE_SUFFIXES = {".p12", ".pfx", ".key", ".pem", ".keystore"}
AMBIGUOUS_PRIVATE_NAMES = {"secrets", "credentials"}
IMAGE_SIGNATURES = {".png": (b"\x89PNG\r\n\x1a\n",), ".gif": (b"GIF87a", b"GIF89a"),
                    ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",)}
LFS_POINTER = re.compile(
    r"version https://git-lfs.github.com/spec/v1\r?\n(?:ext-[^\r\n]+\r?\n)*"
    r"oid sha256:[0-9a-f]{64}\r?\nsize [0-9]+(?:\r?\n)?\Z"
)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
COMMENT_OR_CODE = re.compile(r"<!--.*?-->|(\x60+)[^\x60]*\1")
CLAUDE_IMPORT = re.compile(r"(?<![\w/@])@((?:\\ |[\w./~+\-])+)")
AGENT_HEADING = re.compile(
    r"(?i)^#{1,6}\s+(?:(?:coding|development) agents?\s+(?:rules|instructions|guidance)"
    r"|(?:rules|instructions|guidance) for (?:coding|development) agents?)(?:\s+#+)?\s*$"
)
DOCUMENT_LINK = re.compile(r"(?<![!\\])\[([^\]\n]{1,160})\]\(([^\s()]+)\)")
INSTRUCTION_LABEL = re.compile(r"\b(?:guidance|instructions?|polic(?:y|ies)|procedures?|rules)\b", re.I)
COMMIT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
FD_WALK = os.scandir in os.supports_fd and os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW")
PROJECT_REPORTS = Path(".local/ai-instructions")


def linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def normalized(path: Path) -> Path:
    result = Path(os.path.abspath(path.expanduser()))
    if sys.platform == "darwin" and len(result.parts) > 1 and result.parts[1] in {"etc", "tmp", "var"}:
        # macOS uses these system aliases for paths including temporary directories.
        alias = Path("/") / result.parts[1]
        redirected = Path("/private") / alias.name
        if alias.resolve() == redirected:
            return redirected / result.relative_to(alias)
    return result


def existing_directory(path: Path) -> Path:
    path = normalized(path)
    if any(linked(item.lstat()) for item in (path, *path.parents)) or not path.is_dir():
        raise ValueError("Audit targets and repository roots must be real directories.")
    return path.resolve(strict=True)


def relative_path(path: Path, root: Path) -> Path:
    absolute = normalized(path if path.is_absolute() else root / path)
    if not absolute.is_relative_to(root):
        raise ValueError("An extra path must remain inside the repository root.")
    return absolute.relative_to(root)


@contextmanager
def directory_handle(root: Path, relative: Path) -> Iterator[int | Path]:
    """Open each directory component without following a filesystem link."""
    if FD_WALK:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        descriptor = os.open(root, flags)
        try:
            for part in relative.parts:
                child = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            yield descriptor
        finally:
            os.close(descriptor)
        return

    member = root
    for part in relative.parts:
        member /= part
        info = member.lstat()
        if linked(info) or not stat.S_ISDIR(info.st_mode):
            raise OSError("Directory path traverses a link or non-directory.")
    yield member


def member_info(root: Path, relative: Path) -> os.stat_result:
    if relative == Path("."):
        return root.lstat()
    with directory_handle(root, relative.parent) as directory:
        if isinstance(directory, int):
            return os.stat(relative.name, dir_fd=directory, follow_symlinks=False)
        return (directory / relative.name).lstat()


def fingerprint(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def member_chunks(root: Path, relative: Path, *, limit: int | None = None) -> Iterator[bytes]:
    """Yield a regular file's bytes and verify stability when the iterator is exhausted."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with directory_handle(root, relative.parent) as directory:
        if isinstance(directory, int):
            expected = os.stat(relative.name, dir_fd=directory, follow_symlinks=False)
            name, parent_fd = relative.name, directory
        else:
            name, parent_fd = directory / relative.name, None
            expected = name.lstat()
        if linked(expected) or not stat.S_ISREG(expected.st_mode):
            raise OSError("Source must be a regular file.")
        if limit is not None and expected.st_size > limit:
            raise OverflowError("The file exceeds the active byte budget.")
        with os.fdopen(os.open(name, flags, dir_fd=parent_fd), "rb") as stream:
            before = os.fstat(stream.fileno())
            if fingerprint(before) != fingerprint(expected):
                raise RuntimeError("The file changed before it could be read.")
            remaining = before.st_size
            while remaining:
                chunk = stream.read(min(READ_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
            extra = stream.read(1)
            after = os.fstat(stream.fileno())
            if remaining or extra or fingerprint(before) != fingerprint(after):
                raise RuntimeError("The file changed while it was being read.")


def read_member(root: Path, relative: Path, limit: int) -> bytes:
    return b"".join(member_chunks(root, relative, limit=limit))


def hash_and_decode_member(root: Path, relative: Path) -> tuple[int, str, str | None, bytes]:
    digest = sha256()
    size = 0
    decoder = getincrementaldecoder("utf-8")()
    text_chunks: list[str] | None = []
    prefix = b""
    for chunk in member_chunks(root, relative):
        digest.update(chunk)
        size += len(chunk)
        if len(prefix) < 12:
            prefix += chunk[:12 - len(prefix)]
        if text_chunks is None:
            continue
        if b"\x00" in chunk:
            text_chunks = None
            continue
        try:
            text_chunks.append(decoder.decode(chunk))
        except UnicodeDecodeError:
            text_chunks = None

    text = None
    if text_chunks is not None:
        try:
            text_chunks.append(decoder.decode(b"", final=True))
        except UnicodeDecodeError:
            pass
        else:
            text = "".join(text_chunks).removeprefix("\ufeff")
    return size, digest.hexdigest(), text, prefix


def private_path(path: Path) -> bool:
    return any(name in PRIVATE_NAMES or name.startswith(".env.") or Path(name).suffix in PRIVATE_SUFFIXES
               for name in (part.lower() for part in path.parts))


def excluded(path: Path, *, allow_generated: bool) -> str | None:
    if not path.is_absolute() and path.is_relative_to(PROJECT_REPORTS):
        return "Local instruction audit and fix artifacts excluded."
    names = {part.lower() for part in path.parts}
    if names & VCS_METADATA:
        return "Version-control metadata excluded."
    if private_path(path):
        return "Sensitive path excluded."
    if not allow_generated and names & (GENERATED | DEPENDENCIES):
        return "Conventional output, dependency, or cache directory excluded. Select it explicitly to include project sources."
    return None


def known_instruction_path(path: Path) -> bool:
    name = path.name
    if name in {"AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md", "SKILL.md",
                ".cursorrules", ".windsurfrules"}:
        return True
    parts = path.parts
    convention = set(zip(parts, parts[1:]))
    if name.endswith((".md", ".mdc")) and convention & {
        (".claude", "rules"), (".cursor", "rules"), (".windsurf", "rules"),
        (".github", "prompts"), (".claude", "commands"), (".cursor", "commands"),
    }:
        return True
    return ((name.endswith(".instructions.md") and (".github", "instructions") in convention)
            or parts[-2:] == (".github", "copilot-instructions.md")
            or path.as_posix() in (*MARKETPLACES, ".codex-plugin/plugin.json", ".claude-plugin/plugin.json", "plugin.json"))


def locator(path: str, end: int, start: int = 1) -> dict:
    return {"path": path, "start_line": start, "end_line": end}


class Inventory:
    def __init__(self, root: Path, report_workspace: Path | None, gitlinks: set[str]):
        self.root = root
        self.report_workspace = report_workspace
        self.gitlinks = gitlinks
        self.files: dict[str, dict] = {}
        self.sources: dict[str, str] = {}
        self.gaps: list[dict] = []
        self.probed: set[Path] = set()
        self.seen_dirs: set[Path] = set()
        self.enumerated_dirs: set[Path] = set()
        self.area_roots: set[str] = set()
        self.bytes_hashed = 0
        self.entries = 0
        self.limit_reached = False
        self.checked_for_nested_git: dict[Path, bool] = {}
        self.descriptors: dict[str, dict] = {}

    def gap(self, relative: Path | str, reason: str, **details) -> None:
        path = relative.as_posix() if isinstance(relative, Path) else relative
        self.gaps.append({"path": path, "reason": reason, **details})

    def exclude(self, relative: Path, *, explicit: bool) -> tuple[str, dict] | None:
        if self.report_workspace is not None and relative.is_relative_to(self.report_workspace):
            return "This audit's report workspace excluded.", {"intentional": True, "scope_exclusion": True}
        reason = excluded(relative, allow_generated=explicit)
        if reason is None:
            return None
        names = {part.lower() for part in relative.parts}
        objective = (relative.is_relative_to(PROJECT_REPORTS) or bool(names & VCS_METADATA)
                     or (private_path(relative) and not names & AMBIGUOUS_PRIVATE_NAMES))
        return reason, {"intentional": True, "scope_exclusion": objective}

    def charge(self, relative: Path) -> bool:
        if self.entries >= MAX_ENTRIES:
            if not self.limit_reached:
                self.gap(relative, "Inventory entry budget reached. Remaining paths were not screened.", blocking=True)
            self.limit_reached = True
            return False
        self.entries += 1
        return True

    def file(self, relative: Path, *, required: bool = False) -> None:
        key = relative.as_posix()
        if relative in self.probed or not self.charge(relative):
            return
        self.probed.add(relative)
        if exclusion := self.exclude(relative, explicit=True):
            reason, details = exclusion
            self.record(relative, None, "excluded", reason, **details)
            return
        if key in self.gitlinks:
            self.gap(relative, "Git submodule excluded. Audit it as a separate target.",
                     intentional=True, scope_exclusion=True)
            return
        try:
            info = member_info(self.root, relative)
        except FileNotFoundError:
            if required:
                self.gap(relative, "The enumerated or explicitly requested file is missing.", blocking=True)
            return
        except OSError:
            self.record(relative, None, "unreadable", "The source could not be inspected within the repository.",
                        blocking=True)
            return
        if linked(info):
            self.record(relative, None, "excluded", "Symbolic link or reparse point excluded.",
                        blocking=known_instruction_path(relative))
            return
        if not stat.S_ISREG(info.st_mode):
            self.record(relative, None, "excluded", "Expected a regular file.", blocking=known_instruction_path(relative))
            return
        try:
            size, digest, text, prefix = hash_and_decode_member(self.root, relative)
        except RuntimeError:
            self.record(relative, info.st_size, "changed", "The file changed while being inspected.", blocking=True)
        except OSError:
            self.record(relative, info.st_size, "unreadable", "The file could not be read.", blocking=True)
        else:
            self.bytes_hashed += size
            record = {"path": key, "bytes": size, "sha256": digest, "status": "hashed"}
            if text is not None and LFS_POINTER.fullmatch(text):
                record["content_kind"] = "lfs_pointer"
                self.gap(relative, "Git LFS placeholder found. The working tree does not contain the underlying file.",
                         blocking=known_instruction_path(relative))
            elif text is not None:
                record["line_count"] = len(text.splitlines())
                self.sources[key] = text
            elif prefix.startswith(IMAGE_SIGNATURES.get(relative.suffix.lower(), ())) or (
                relative.suffix.lower() == ".webp" and prefix.startswith(b"RIFF") and prefix[8:] == b"WEBP"
            ):
                record["content_kind"] = "image"
            else:
                self.gap(relative, "File was inventoried as bytes. Establish its role or obtain readable text.",
                         blocking=known_instruction_path(relative))
            self.files[key] = record

    def record(self, relative: Path, size: int | None, status: str, reason: str, **details) -> None:
        key = relative.as_posix()
        self.files[key] = {"path": key, "bytes": size, "sha256": None, "status": status}
        self.gap(relative, reason, **details)

    def children(self, relative: Path) -> list[tuple[str, os.stat_result | None]]:
        children = []
        with directory_handle(self.root, relative) as directory, os.scandir(directory) as entries:
            capacity = MAX_ENTRIES - self.entries
            for entry in entries:
                child = relative / entry.name
                if child not in self.seen_dirs and child not in self.probed:
                    if capacity <= 0:
                        self.gap(relative, "Directory enumeration reached the inventory entry budget.", blocking=True)
                        self.limit_reached = True
                        break
                    capacity -= 1
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    info = None
                children.append((entry.name, info))
        return sorted(children)

    def walk(self, start: Path, *, explicit: bool = False) -> None:
        if start in self.seen_dirs or not self.charge(start):
            return
        pending = deque([start])
        self.seen_dirs.add(start)
        while pending:
            relative = pending.popleft()
            if relative.as_posix() in self.gitlinks:
                self.gap(relative, "Git submodule excluded. Audit it as a separate target.",
                         intentional=True, scope_exclusion=True)
                continue
            if exclusion := self.exclude(relative, explicit=explicit):
                reason, details = exclusion
                self.gap(relative, reason, **details)
                continue
            if self.in_nested_git(relative):
                self.gap(relative, "Nested Git checkout excluded. Audit it as a separate target.",
                         intentional=True, scope_exclusion=True)
                continue
            try:
                children = self.children(relative)
            except FileNotFoundError:
                self.gap(relative, "Directory disappeared while being inventoried.", blocking=True)
                continue
            except OSError:
                self.gap(relative, "Directory could not be inspected within the repository.", blocking=True)
                continue
            self.enumerated_dirs.add(relative)
            for name, info in children:
                child = relative / name
                if info is None:
                    if child in self.probed or child in self.seen_dirs:
                        self.gap(child, "The entry could not be inspected again after a previous check.", blocking=True)
                    elif self.charge(child):
                        self.record(child, None, "unreadable", "The entry disappeared or could not be inspected.",
                                    blocking=True)
                elif stat.S_ISDIR(info.st_mode) and not linked(info):
                    if relative == Path("."):
                        self.area_roots.add(name)
                    if child not in self.seen_dirs and child not in self.probed and self.charge(child):
                        self.seen_dirs.add(child)
                        pending.append(child)
                else:
                    self.file(child, required=True)

    def extra(self, relative: Path) -> None:
        if self.exclude(relative, explicit=True):
            self.file(relative, required=True)
            return
        if self.in_nested_git(relative):
            self.gap(relative, "Source is inside a nested Git checkout. Audit it as a separate target.",
                     intentional=True, scope_exclusion=True)
            return
        try:
            info = member_info(self.root, relative)
        except OSError:
            self.file(relative, required=True)
            return
        if stat.S_ISDIR(info.st_mode) and not linked(info):
            self.walk(relative, explicit=True)
        else:
            self.file(relative, required=True)

    def in_nested_git(self, relative: Path) -> bool:
        for directory in (relative, *relative.parents):
            if directory == Path("."):
                break
            if directory.as_posix() in self.gitlinks:
                return True
            if directory not in self.checked_for_nested_git:
                marker = directory / ".git"
                try:
                    info = member_info(self.root, marker)
                    if stat.S_ISDIR(info.st_mode) and not linked(info):
                        head = member_info(self.root, marker / "HEAD")
                        nested = stat.S_ISREG(head.st_mode) and not linked(head)
                    elif stat.S_ISREG(info.st_mode) and not linked(info):
                        nested = read_member(self.root, marker, 4096).startswith(b"gitdir: ")
                    else:
                        nested = False
                except (OSError, OverflowError, RuntimeError):
                    nested = False
                self.checked_for_nested_git[directory] = nested
            if self.checked_for_nested_git[directory]:
                return True
        return False

    def whole_source(self, path: str) -> dict:
        return locator(path, self.files[path]["line_count"])

    def descriptor(self, path: str) -> dict:
        if path not in self.descriptors:
            raw = self.sources.get(path)
            try:
                value = json.loads(raw) if raw else None
            except (ValueError, RecursionError):
                value = None
            self.descriptors[path] = value if isinstance(value, dict) else {}
        return self.descriptors[path]

    def areas(self) -> list[dict]:
        counts: dict[str, dict] = {}

        def area(path: str) -> dict:
            first, slash, _ = path.partition("/")
            name = first if slash or first in self.area_roots else "."
            return counts.setdefault(name, {
                "path": name, "files": 0, "utf8_files": 0, "bytes_hashed": 0, "gaps": 0, "intentional_gaps": 0,
            })

        for path in [".", *self.area_roots]:
            area(path)
        for path, record in self.files.items():
            row = area(path)
            row["files"] += 1
            if record["status"] == "hashed":
                row["bytes_hashed"] += record["bytes"]
            if path in self.sources:
                row["utf8_files"] += 1
        for gap in self.gaps:
            row = area(gap["path"])
            row["gaps"] += 1
            row["intentional_gaps"] += bool(gap.get("intentional"))
        return [counts[name] for name in sorted(counts)]


def git_root(directory: Path) -> Path | None:
    for item in (directory, *directory.parents):
        try:
            (item / ".git").lstat()
        except OSError:
            pass
        else:
            return item
    return None


def git_output(root: Path, *arguments: str, stdin: bytes | None = None) -> bytes | None:
    """Read local Git facts with index refresh and fsmonitor disabled."""
    command = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root)]
    redirects = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"}
    environment = {key: value for key, value in os.environ.items() if key not in redirects}
    try:
        if linked((root / ".git").lstat()):
            return None
        result = subprocess.run([*command, *arguments], env=environment, input=stdin, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def git_index_paths(root: Path) -> tuple[set[str], set[str]] | None:
    data = git_output(root, "ls-files", "--stage", "-z")
    if data is None:
        return None
    tracked = set()
    gitlinks = set()
    ordinary = set()
    for entry in filter(None, data.split(b"\0")):
        metadata, separator, path = entry.partition(b"\t")
        if not separator or not path:
            return None
        path = os.fsdecode(path)
        tracked.add(path)
        if metadata.startswith(b"160000 "):
            gitlinks.add(path)
        else:
            ordinary.add(path)
    return tracked, gitlinks - ordinary


def git_index_coverage(inventory: Inventory, tracked: set[str]) -> dict:
    indexed = tracked.intersection(inventory.files)
    missing = tracked.difference(indexed)
    for path in indexed:
        inventory.files[path]["tracked"] = True

    ordinary = tracked - inventory.gitlinks
    ordinary_paths = ordinary | {parent.as_posix() for path in ordinary for parent in Path(path).parents}
    affected_paths = ordinary_paths | inventory.gitlinks | {
        parent.as_posix() for path in inventory.gitlinks for parent in Path(path).parents
    }
    covered_gaps = set()
    possible_ignored_exclusions = []
    for gap in inventory.gaps:
        if gap["path"] in affected_paths:
            gap["tracked"] = True
            covered_gaps.add(gap["path"])
            if private_path(Path(gap["path"])):
                gap["scope_exclusion"] = False
            elif gap.get("scope_exclusion") and gap["path"] in ordinary_paths:
                gap["scope_exclusion"] = False
                gap["blocking"] = True
                gap["reason"] += " This exclusion would hide ordinary paths tracked by the parent checkout."
        elif (gap.get("intentional") and not gap.get("scope_exclusion")
              and {part.lower() for part in Path(gap["path"]).parts} & DEPENDENCIES):
            possible_ignored_exclusions.append(gap)
    if possible_ignored_exclusions:
        paths = b"\0".join(os.fsencode(gap["path"]) for gap in possible_ignored_exclusions) + b"\0"
        entries = git_output(inventory.root, "check-ignore", "--stdin", "-z", stdin=paths)
        ignored = {os.fsdecode(path) for path in (entries or b"").split(b"\0") if path}
        for gap in possible_ignored_exclusions:
            if gap["path"] in ignored:
                gap["scope_exclusion"] = True
    if not inventory.limit_reached:
        for path in sorted(missing):
            if path not in covered_gaps and all(parent.as_posix() not in covered_gaps for parent in Path(path).parents):
                if path in inventory.gitlinks:
                    inventory.gap(path, "Git submodule excluded. Audit it as a separate target.",
                                  intentional=True, scope_exclusion=True, tracked=True)
                else:
                    inventory.gap(path, "Git tracks this path, but the inventory did not find a working-tree file.",
                                  blocking=True, tracked=True)
        hard_paths = {gap["path"] for gap in inventory.gaps if gap.get("blocking")}
        for path in sorted(ordinary - inventory.sources.keys() - hard_paths):
            if known_instruction_path(Path(path)):
                inventory.gap(path, "Git tracks this instruction path without readable project text in the inventory. "
                              "Restore the source or select it explicitly with --extra-path.", blocking=True, tracked=True)

    return {"files": len(tracked), "hashed": sum(bool(inventory.files[path]["sha256"]) for path in indexed),
            "utf8_files": len(tracked.intersection(inventory.sources)), "missing": len(missing)}


def git_metadata(root: Path, nearest: Path | None) -> dict:
    """Record local HEAD when available without invoking target Git configuration."""
    if nearest != root:
        return {"status": "outside_audit_root" if nearest else "not_detected", "commit": None}
    try:
        head = read_member(root, Path(".git/HEAD"), 1024).decode("ascii").strip()
        if head.startswith("ref: refs/"):
            relative = Path(head.removeprefix("ref: "))
            if ".." not in relative.parts:
                try:
                    head = read_member(root, Path(".git") / relative, 1024).decode("ascii").strip()
                except FileNotFoundError:
                    packed = read_member(root, Path(".git/packed-refs"), 1024 * 1024).decode("utf-8")
                    head = next((line.split(" ", 1)[0] for line in packed.splitlines()
                                 if line.endswith(" " + relative.as_posix())), "")
        if COMMIT_ID.fullmatch(head):
            return {"status": "local_head", "commit": head}
    except (OSError, RuntimeError, OverflowError, UnicodeError):
        pass
    return {"status": "local_head_unavailable", "commit": None}


def frontmatter(text: str) -> dict[str, tuple[str, int, int]]:
    """Recognize common scalar and list forms of rule scope declarations."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        return {}
    try:
        end = lines.index("---", 1)
    except ValueError:
        return {}
    items = {}
    key = None
    for index in range(1, end):
        line = lines[index]
        if match := re.fullmatch(r"([A-Za-z][\w-]*):[ \t]*(.*?)\s*", line):
            key, value = match.groups()
            if value in {"|", ">", "|-", ">-"}:
                key = None
                continue
            items[key] = (value.strip("\"'"), index + 1, index + 1)
        elif key and (element := re.fullmatch(r"[ \t]+-[ \t]+(.+?)\s*", line)):
            value, start, _ = items[key]
            items[key] = (", ".join(filter(None, (value, element[1].strip("\"'")))), start, index + 1)
        else:
            key = None
    return items


def active_markdown(text: str) -> Iterator[tuple[int, str]]:
    fence = ""
    comment = False
    for number, line in enumerate(text.splitlines(), 1):
        if comment:
            if "-->" not in line:
                continue
            line = line.split("-->", 1)[1]
            comment = False
        if match := FENCE.fullmatch(line):
            delimiter, suffix = match.groups()
            if not fence:
                fence = delimiter
            elif delimiter.startswith(fence) and not suffix.strip():
                fence = ""
            continue
        if fence or line.startswith(("    ", "\t")):
            continue
        line = COMMENT_OR_CODE.sub("", line)
        if "<!--" in line:
            line = line.split("<!--", 1)[0]
            comment = True
        yield number, line


def skill_rule(relative: Path, inventory: Inventory) -> tuple[str, str, dict | None]:
    parts = relative.parts
    if len(parts) >= 4 and parts[:2] in {(".agents", "skills"), (".claude", "skills"), (".cursor", "skills")}:
        return "statically_bound", "The path follows a repository skill discovery convention. Invocation is task-specific.", None
    for manifest in (".codex-plugin/plugin.json", ".claude-plugin/plugin.json", "plugin.json"):
        value = inventory.descriptor(manifest)
        if not value:
            continue
        if manifest == "plugin.json":
            extensions = value.get("extensions")
            if not isinstance(extensions, dict) or not isinstance(extensions.get("com.openai"), dict):
                continue
        folder = value.get("skills", "./skills")
        if isinstance(folder, str) and folder and not Path(folder).is_absolute() and ".." not in Path(folder).parts:
            skill_root = Path(folder)
            if relative.is_relative_to(skill_root) and len(relative.relative_to(skill_root).parts) == 2:
                return (
                    "statically_bound",
                    "The plugin manifest identifies a directory containing the skill. Installation and routing require separate evidence.",
                    inventory.whole_source(manifest),
                )
    for market in MARKETPLACES:
        plugins = inventory.descriptor(market).get("plugins")
        if not isinstance(plugins, list):
            continue
        for plugin in plugins:
            source = plugin.get("source") if isinstance(plugin, dict) else None
            if isinstance(source, dict) and source.get("source") == "local":
                source = source.get("path")
            if not isinstance(source, str) or not source.startswith(".") or ".." in Path(source).parts:
                continue
            base = Path(source)
            if relative.is_relative_to(base) and relative.relative_to(base).parts[:1] == ("skills",):
                return (
                    "statically_bound",
                    "The marketplace lists a local plugin source containing this skill. Verify installation and routing separately.",
                    inventory.whole_source(market),
                )
    return "candidate", "Skill entry point. Discovery and invocation depend on the selected host.", None


def development_rule(path: str, text: str, inventory: Inventory) -> dict | None:
    if not text.strip():
        return None
    relative = Path(path)
    name = relative.name
    parts = relative.parts
    ide_offset = next((position for position, part in enumerate(parts[:-1]) if part in IDE_DIRS), 0)
    ide_parts = parts[ide_offset:]
    ide_workspace = Path(*parts[:ide_offset]).as_posix()
    scope = relative.parent.as_posix()
    kind, status, binding = None, "candidate", None
    reason = "Review how a development agent discovers and uses this source."

    if name in {"AGENTS.md", "AGENTS.override.md"}:
        kind, status = "agents_rule", "statically_bound"
        reason = "Codex selects a nonempty instruction file at each directory level on its startup path."
        override = (relative.parent / "AGENTS.override.md").as_posix()
        if name == "AGENTS.md" and override in inventory.files:
            other = inventory.sources.get(override)
            if other and other.strip():
                status, binding = "candidate", inventory.whole_source(override)
                reason = "A readable AGENTS.override.md takes precedence for Codex here. Check other hosts separately."
            elif other is None:
                status = "candidate"
                reason = "The override could not be screened. Codex precedence remains unverified."
    elif name in {"CLAUDE.md", "CLAUDE.local.md"}:
        kind, status = "claude_rule", "statically_bound"
        if relative.parent.name == ".claude":
            scope = relative.parent.parent.as_posix()
        reason = "Claude Code discovers project guidance and can load nested guidance when it accesses those paths."
    elif name == "GEMINI.md":
        kind = "gemini_rule"
    elif ide_parts == (".github", "copilot-instructions.md"):
        kind, status, scope = "copilot_rule", "statically_bound", "."
        reason = "This path identifies repository-wide Copilot guidance when custom instructions are enabled."
    elif ide_parts[:2] == (".github", "instructions") and name.endswith(".instructions.md"):
        kind = "copilot_scoped_rule"
        fields = frontmatter(text)
        if fields.get("applyTo") and fields["applyTo"][0]:
            scope, start, end = fields["applyTo"]
            status, binding = "statically_bound", locator(path, end, start)
            reason = "Copilot's applyTo field declares a path selector. Loading depends on matching paths and host support."
    elif ide_parts[:2] in {(".cursor", "rules"), (".claude", "rules"), (".windsurf", "rules")} and name.endswith((".md", ".mdc")):
        kind = ide_parts[0][1:] + "_rule"
        fields = frontmatter(text)
        field = {"cursor_rule": "globs", "claude_rule": "paths"}.get(kind)
        if field and fields.get(field) and fields[field][0]:
            scope, start, end = fields[field]
            status, binding = "statically_bound", locator(path, end, start)
            reason = "Project rule metadata declares a path selector. Loading depends on matching paths and host support."
        elif kind == "cursor_rule" and fields.get("alwaysApply", ("", 0, 0))[0].lower() == "true":
            _, start, end = fields["alwaysApply"]
            scope, status, binding = ".", "statically_bound", locator(path, end, start)
            reason = "Project rule metadata declares alwaysApply for Cursor."
        elif kind == "claude_rule" and not text.startswith("---"):
            scope, status = ".", "statically_bound"
            reason = "Claude Code discovers this unconditional project rule."
    elif name in {".cursorrules", ".windsurfrules"}:
        kind = "legacy_ide_rule"
    elif ide_parts[:2] in {(".github", "prompts"), (".claude", "commands"), (".cursor", "commands")} and name.endswith(".md"):
        kind = "invocable_prompt"
        reason = "Project command or prompt. Invocation and exposure depend on the host and task."
    elif name == "SKILL.md":
        kind = "skill_entry"
        status, reason, binding = skill_rule(relative, inventory)

    if not kind:
        return None
    finding = {"source": inventory.whole_source(path), "kind": kind, "status": status, "scope": scope, "reason": reason}
    if ide_workspace != "." and kind in {
        "copilot_rule", "copilot_scoped_rule", "cursor_rule", "claude_rule", "windsurf_rule", "invocable_prompt",
    } and name not in {"CLAUDE.md", "CLAUDE.local.md"}:
        finding.update(status="candidate", workspace=ide_workspace,
                       reason="A component-local IDE convention. Verify that the agent opens this component as a workspace.")
    if binding:
        finding["binding"] = binding
    return finding


def skill_references(inventory: Inventory, path: str, text: str, scope: str) -> Iterator[dict]:
    folder = Path(path).parent
    for number, line in active_markdown(text):
        for label, destination in DOCUMENT_LINK.findall(line):
            leaf = destination.split("#", 1)[0]
            if not leaf or not INSTRUCTION_LABEL.search(label) or ":" in leaf or "?" in leaf:
                continue
            registrar = locator(path, number, number)
            decoded = unquote(leaf)
            if "\0" in decoded:
                inventory.gap(path, "A skill instruction link contains an invalid path.", source=registrar)
                continue
            linked_path = Path(decoded)
            if linked_path.is_absolute():
                continue
            try:
                relative = relative_path(folder / linked_path, inventory.root)
            except ValueError:
                inventory.gap(path, "A skill instruction link leaves the repository.", source=registrar)
                continue
            source = relative.as_posix()
            if not inventory.exclude(relative, explicit=True) and inventory.in_nested_git(relative):
                inventory.gap(path, "A skill instruction link enters a separate Git checkout.",
                              source=registrar, target=source)
                continue
            if relative in inventory.enumerated_dirs:
                continue
            inventory.file(relative)
            if source not in inventory.sources:
                inventory.gap(path, "A skill links to instructions without readable text in the inventory.",
                              source=registrar, target=source, blocking=True)
                continue
            if not inventory.sources[source].strip():
                continue
            yield {"source": inventory.whole_source(source), "kind": "skill_reference", "status": "candidate",
                   "scope": scope, "binding": registrar,
                   "reason": "The skill links to this document as guidance. Verify which sections instruct agents and when they load."}


def document_sections(path: str, text: str) -> Iterator[dict]:
    lines = text.splitlines()
    open_sections = []
    reason = "The heading identifies possible agent guidance. Verify the audience and instruction binding."

    def finding(start: int, end: int) -> dict:
        return {"source": locator(path, end, start), "kind": "agent_facing_section",
                "status": "candidate", "reason": reason}

    for number, line in active_markdown(text):
        if not re.match(r"^#{1,6}\s", line):
            continue
        depth = len(line) - len(line.lstrip("#"))
        while open_sections and open_sections[-1][1] >= depth:
            start, _ = open_sections.pop()
            yield finding(start, number - 1)
        if AGENT_HEADING.fullmatch(line):
            open_sections.append((number, depth))
    for start, _ in open_sections:
        yield finding(start, len(lines))


def claude_imports(inventory: Inventory, root_source: str, scope: str) -> Iterator[dict]:
    pending = deque([(root_source, ())])
    scheduled = {root_source}
    while pending:
        path, ancestors = pending.popleft()
        for number, line in active_markdown(inventory.sources[path]):
            for match in CLAUDE_IMPORT.finditer(line):
                raw = match[1].replace("\\ ", " ").rstrip(".")
                if not raw or ("/" not in raw and "." not in raw):
                    continue
                registrar = locator(path, number, number)
                source = Path(raw)
                if source.is_absolute() or raw.startswith("~"):
                    inventory.gap(path, "An external Claude Code import is outside the audit scope.", source=registrar)
                    continue
                try:
                    relative = relative_path(Path(path).parent / source, inventory.root)
                except ValueError:
                    inventory.gap(path, "A Claude Code import leaves the repository.", source=registrar)
                    continue
                imported = relative.as_posix()
                chain = (*ancestors, path)
                if imported in chain:
                    inventory.gap(path, "Claude Code import is cyclic.",
                                  source=registrar, target=imported)
                    continue
                if not inventory.exclude(relative, explicit=True) and inventory.in_nested_git(relative):
                    inventory.gap(path, "A Claude Code import enters a separate Git checkout.",
                                  source=registrar, target=imported)
                    continue
                inventory.file(relative)
                if imported not in inventory.sources:
                    inventory.gap(path, "A Claude Code import has no readable text in the selected inventory.",
                                  source=registrar, target=imported, blocking=True)
                    continue
                if not inventory.sources[imported].strip():
                    continue
                yield {"source": inventory.whole_source(imported), "kind": "claude_import",
                       "status": "candidate" if len(ancestors) >= 4 else "statically_bound",
                       "scope": scope, "binding": registrar,
                       "reason": "Claude Code import links this file to a project instruction source. Verify host depth and exposure."}
                if imported not in scheduled:
                    scheduled.add(imported)
                    pending.append((imported, chain))


def project_directory(target: Path, repository_root: Path | None) -> tuple[Path, Path, Path | None]:
    selected = existing_directory(Path(target))
    nearest = git_root(selected)
    if repository_root is not None:
        root = existing_directory(Path(repository_root))
        if nearest and nearest != root and nearest.is_relative_to(root):
            raise ValueError("The supplied root crosses a nested Git checkout.")
    else:
        root = nearest or selected
    if not selected.is_relative_to(root):
        raise ValueError("The repository root must contain the audit target.")
    if nearest is not None and root != nearest:
        raise ValueError("The supplied root must match the containing Git checkout.")
    if excluded(selected.relative_to(root), allow_generated=True):
        raise ValueError("The audit target is inside an excluded directory.")
    return selected, root, nearest


def collect(
    target: Path,
    *,
    extra_paths: Sequence[Path] = (),
    repository_root: Path | None = None,
    report_workspace: Path | None = None,
) -> tuple[dict, dict[str, str]]:
    """Inventory the whole project containing the selected directory."""
    selected, root, nearest = project_directory(target, repository_root)
    workspace = normalized(report_workspace) if report_workspace is not None else None
    local_report = workspace.relative_to(root) if workspace is not None and workspace.is_relative_to(root) else None
    if local_report == Path("."):
        raise ValueError("The audit workspace cannot cover the project root.")
    extras = sorted({relative_path(Path(extra), root) for extra in extra_paths})
    index = git_index_paths(root) if nearest == root else None
    inventory = Inventory(root, local_report, index[1] if index is not None else set())
    if nearest == root and index is None:
        inventory.gap(".", "The Git index could not be inspected. Tracked paths could not be reconciled.", blocking=True)
    for extra in extras:
        inventory.extra(extra)
    inventory.walk(Path("."))

    development = []
    for path, text in sorted(inventory.sources.items()):
        # Files shipped from conventional public asset directories can share native
        # filenames. Require a coding-specific heading there before assuming a role.
        if "public" in Path(path).parts[:-1] and not any(
            AGENT_HEADING.fullmatch(line) for _, line in active_markdown(text)
        ):
            continue
        rule = development_rule(path, text, inventory)
        if rule:
            development.append(rule)
            if rule["kind"] == "claude_rule" and Path(path).name in {"CLAUDE.md", "CLAUDE.local.md"}:
                development.extend(claude_imports(inventory, path, rule["scope"]))
            if rule["kind"] == "skill_entry":
                development.extend(skill_references(inventory, path, text, rule["scope"]))
        elif path.lower().endswith((".md", ".mdc", ".mdx")):
            development.extend(document_sections(path, text))
    git = git_metadata(root, nearest)
    if index is not None:
        git["tracked"] = git_index_coverage(inventory, index[0])
    inventory.gaps.sort(key=lambda row: (row["path"], row["reason"]))
    development.sort(key=lambda row: (row["source"]["path"], row["source"]["start_line"], row["kind"]))
    return {
        "root": str(root), "target": str(selected),
        "files": [inventory.files[path] for path in sorted(inventory.files)],
        "development": development,
        "gaps": inventory.gaps,
        "coverage": {
            "scope": ".", "entries_screened": inventory.entries, "bytes_hashed": inventory.bytes_hashed,
            "utf8_files": len(inventory.sources), "limits": {"entries": MAX_ENTRIES},
            "status": "partial" if any(not row.get("scope_exclusion") for row in inventory.gaps) else "screened",
            "basis": "Filesystem snapshot of the project root and its admitted contents.",
            "extra_paths": [path.as_posix() for path in extras],
            "report_workspace": local_report.as_posix() if local_report is not None else None,
            "areas": inventory.areas(),
            "git": git,
        },
    }, inventory.sources
