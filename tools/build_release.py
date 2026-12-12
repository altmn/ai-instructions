#!/usr/bin/env python3
"""Build and inspect distributable archives from a reviewed Git snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "ai-instructions"
STANDALONE_SKILL = "audit"
SKILL_NAMES = (STANDALONE_SKILL, "fix")
RUNTIME_PREFIXES = tuple(f"skills/{name}/" for name in SKILL_NAMES)
SKILL_ENTRIES = {prefix + "SKILL.md" for prefix in RUNTIME_PREFIXES}
MARKETPLACE = ".agents/plugins/marketplace.json"
NOTICES = {"LICENSE.md", "ATTRIBUTION.md"}
REQUIRED = {"README.md", "VERSION", "plugin.json", MARKETPLACE, *NOTICES, *SKILL_ENTRIES}
ROOT_FILES = REQUIRED | {
    ".gitignore", "AGENTS.md", "CHANGELOG.md", "SECURITY.md", "PRIVACY.md",
    "TERMS.md", "CONTRIBUTING.md",
}
PUBLIC_DIRS = {".github", "docs", "tests", "tools"}
PRIVATE_DIRS = {".git", ".local", ".pytest_cache", "__pycache__", "build", "dist", "node_modules"}
PRIVATE_FILES = {".ds_store", ".env", ".netrc", ".pypirc", "auth.json", "credentials.json",
                 "id_rsa", "id_ed25519", "package-manifest.json"}
STAMP = (1980, 1, 1, 0, 0, 0)
MAX_ENTRIES = 5000
MAX_BYTES = 50 * 1024 * 1024


def canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def portable_path(path: str) -> None:
    parts = path.split("/")
    if (any(part in {"", ".", ".."} for part in parts) or path.startswith("/")
            or "\\" in path or ":" in path or any(ord(char) < 32 or ord(char) == 127 for char in path)):
        raise ValueError(f"Unsafe archive member path: {path!r}")


def public_path(path: str) -> None:
    portable_path(path)
    parts = path.lower().split("/")
    if (any(part in PRIVATE_DIRS or part.startswith(".venv") for part in parts)
            or parts[-1] in PRIVATE_FILES or parts[-1].startswith(".env.")
            or parts[-1].endswith((".p12", ".pfx", ".key", ".pem", ".pyc", ".pyo"))):
        raise ValueError(f"Private or generated file in the release snapshot: {path}")
    if path not in ROOT_FILES and parts[0] not in PUBLIC_DIRS and not path.startswith(RUNTIME_PREFIXES):
        raise ValueError(f"Path requires explicit release review: {path}")


def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "--no-pager", "--no-optional-locks", "-C", os.fspath(root), *args],
        check=False, capture_output=True, timeout=30,
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"Could not read the reviewed Git snapshot: {message}")
    return result.stdout


def snapshot(root: Path, *, staged: bool) -> tuple[dict[str, bytes], dict[str, str]]:
    if staged:
        revision = {"kind": "index"}
        records = git(root, "ls-files", "--stage", "--full-name", "-z")
    else:
        commit = git(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
        revision = {"kind": "commit", "commit": commit}
        records = git(root, "ls-tree", "-r", "--full-tree", "-z", commit)

    files = {}
    names = set()
    size = 0
    for record in records.rstrip(b"\0").split(b"\0"):
        if not record:
            continue
        header, raw_path = record.split(b"\t", 1)
        mode, second, third = header.decode("ascii").split()
        path = raw_path.decode("utf-8")
        if mode not in {"100644", "100755"} or (staged and third != "0") or (not staged and second != "blob"):
            raise ValueError(f"Only regular files from a resolved snapshot can be packaged: {path}")
        public_path(path)
        name = unicodedata.normalize("NFC", path).casefold()
        if name in names:
            raise ValueError(f"Colliding archive member: {path}")
        names.add(name)
        blob = second if staged else third
        if len(files) >= MAX_ENTRIES or size + int(git(root, "cat-file", "-s", blob)) > MAX_BYTES:
            raise ValueError("The release snapshot exceeds the archive size or entry budget")
        content = git(root, "cat-file", "blob", blob)
        size += len(content)
        files[path] = content
    missing = sorted(REQUIRED - files.keys())
    if missing:
        raise ValueError("Release snapshot is missing " + ", ".join(missing))
    return files, revision


def file_manifest(files: dict[str, bytes]) -> list[dict]:
    return [
        {"path": name, "size_bytes": len(data), "sha256": digest(data)}
        for name, data in sorted(files.items())
    ]


def contract(files: dict[str, bytes]) -> tuple[str, dict[str, bytes], dict[str, bytes]]:
    version = files["VERSION"].decode("ascii").strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?", version):
        raise ValueError("VERSION must be a release version")
    manifest = json.loads(files["plugin.json"])
    if (manifest.get("$schema") != "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
            or manifest.get("name") != PACKAGE or manifest.get("version") != version
            or manifest.get("license") != "MIT"):
        raise ValueError("Plugin identity, schema, version or license differs from the release")
    extension = manifest["extensions"]["com.openai"]
    if extension.get("requires_local_executor") is not True:
        raise ValueError("The plugin must declare local execution")
    if any(field in extension or field in manifest for field in ("mcpServers", "apps", "hooks")):
        raise ValueError("This package supports skills only")

    marketplace = json.loads(files[MARKETPLACE])
    entries = marketplace.get("plugins", [])
    if (len(entries) != 1 or entries[0].get("name") != PACKAGE
            or entries[0].get("source") != {"source": "local", "path": "./"}):
        raise ValueError("The marketplace must point to this plugin root")
    plugin = {name: data for name, data in files.items() if name.startswith(RUNTIME_PREFIXES)}
    for skill in SKILL_NAMES:
        entry = plugin[f"skills/{skill}/SKILL.md"].decode("utf-8").replace("\r\n", "\n")
        header, closing, _ = entry[4:].partition("\n---\n")
        if (not entry.startswith("---\n") or not closing
                or not re.search(rf"^name:[ \t]*{skill}[ \t]*$", header, re.M)
                or not re.search(r"^description:[ \t]*\S", header, re.M)):
            raise ValueError(f"The package must contain a skill named {skill} with a description")
    if any(name not in SKILL_ENTRIES for name in plugin if name.lower().endswith("/skill.md")):
        raise ValueError("The package cannot contain nested skill entry points")
    standalone_prefix = f"skills/{STANDALONE_SKILL}/"
    standalone = {name.removeprefix(standalone_prefix): data for name, data in plugin.items()
                  if name.startswith(standalone_prefix)}
    if not standalone.keys().isdisjoint(NOTICES):
        raise ValueError("Standalone license and attribution come from the root notices")
    notices = {name: files[name] for name in NOTICES}
    plugin.update({name: files[name] for name in {"plugin.json", MARKETPLACE, *NOTICES}})
    return version, {**standalone, **notices}, plugin


def write_archive(
    output: Path, prefix: str, files: dict[str, bytes], *, kind: str, version: str
) -> dict:
    entries = file_manifest(files)
    manifest = {
        "schema_version": 1, "kind": kind, "version": version, "license": "MIT",
        "payload_sha256": digest(canonical(entries)), "files": entries,
    }
    payload = {**files, "PACKAGE-MANIFEST.json": canonical(manifest)}
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_STORED) as archive:
        for name, data in sorted(payload.items()):
            member = zipfile.ZipInfo(f"{prefix}/{name}", date_time=STAMP)
            member.create_system = 3
            member.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(member, data)
    with zipfile.ZipFile(output) as archive:
        expected = [f"{prefix}/{name}" for name in sorted(payload)]
        if archive.namelist() != expected or archive.testzip() is not None:
            raise ValueError(f"Archive inventory or CRC mismatch for {output.name}")
        for name, data in payload.items():
            if archive.read(f"{prefix}/{name}") != data:
                raise ValueError(f"Archive member bytes differ for {output.name}: {name}")
    data = output.read_bytes()
    return {
        "filename": output.name, "kind": kind, "archive_root": prefix,
        "sha256": digest(data), "size_bytes": len(data),
        "payload_sha256": manifest["payload_sha256"], "payload_file_count": len(entries),
    }


def build(root: Path, output: Path, *, staged: bool = False) -> dict:
    parent = output.absolute().parent.resolve(strict=True)
    output = parent / output.name
    if output.exists() or output.is_symlink():
        raise ValueError("Output must be a new directory")
    files, revision = snapshot(root, staged=staged)
    version, standalone, plugin = contract(files)
    release = f"{PACKAGE}-{version}"
    with tempfile.TemporaryDirectory(prefix=f".{PACKAGE}-release-", dir=parent) as scratch:
        staging = Path(scratch)
        archives = [
            write_archive(staging / f"{release}.zip", STANDALONE_SKILL, standalone,
                          kind="installable-skill", version=version),
            write_archive(staging / f"{release}-source.zip", release, files,
                          kind="source-project", version=version),
            write_archive(staging / f"{release}-plugin.zip", PACKAGE, plugin,
                          kind="openai-plugin", version=version),
        ]
        receipt = {
            "schema_version": 1, "version": version, "license": "MIT",
            "snapshot": {**revision, "payload_sha256": digest(canonical(file_manifest(files)))},
            "archives": archives,
        }
        (staging / "build-receipt.json").write_bytes(canonical(receipt))
        (staging / "package-inspection.json").write_bytes(canonical({
            "schema_version": 1,
            "check": "Each archive was reopened and its member list, CRCs and bytes matched the snapshot.",
            "archives": archives,
        }))
        checksums = sorted(staging.iterdir())
        (staging / "SHA256SUMS").write_text(
            "".join(f"{digest(path.read_bytes())}  {path.name}\n" for path in checksums),
            encoding="ascii", newline="\n",
        )
        output.mkdir(mode=0o700)
        written = []
        try:
            for path in [*checksums, staging / "SHA256SUMS"]:
                target = output / path.name
                with target.open("xb") as handle:
                    written.append(target)
                    handle.write(path.read_bytes())
        except OSError:
            for target in written:
                target.unlink(missing_ok=True)
            if not any(output.iterdir()):
                output.rmdir()
            raise
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="A new directory with an existing parent")
    parser.add_argument("--staged", action="store_true", help="Build the reviewed Git index instead of HEAD")
    args = parser.parse_args()
    try:
        print(json.dumps(build(ROOT, args.output, staged=args.staged), indent=2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"Release build failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
