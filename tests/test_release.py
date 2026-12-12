import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_release", ROOT / "tools" / "build_release.py")
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        self.repo = self.workspace / "project"
        self.repo.mkdir()
        self.git("init", "-q")
        self.write("README.md", b"# example\n")
        self.write("skills/audit/SKILL.md", b"---\nname: audit\ndescription: Example audit.\n---\n")
        self.write("skills/audit/scripts/example.py", b'print("hello")\n')
        self.write("skills/fix/SKILL.md", b"---\nname: fix\ndescription: Example fix.\n---\n")
        self.write("skills/fix/references/evaluation.md", b"# Blinded evaluation\n")
        for path in ("ATTRIBUTION.md", "LICENSE.md", "VERSION", "plugin.json", BUILDER.MARKETPLACE):
            self.write(path, (ROOT / path).read_bytes())
        self.git("add", "--all")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "commit.gpgSign=false",
             "-c", f"core.hooksPath={os.devnull}",
             "-c", "user.name=Test Author", "-c", "user.email=test@example.test", *args],
            stderr=subprocess.PIPE,
        )

    def write(self, path, data):
        output = self.repo / path
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)

    def test_builds_exact_snapshot_for_each_package(self):
        self.git("commit", "-qm", "First commit")
        self.write("skills/audit/scripts/example.py", b"WORKTREE ONLY\n")
        self.write("skills/audit/notes.md", b"UNTRACKED\n")
        output = self.workspace / "release"
        receipt = BUILDER.build(self.repo, output)
        second = self.workspace / "second-release"
        BUILDER.build(self.repo, second)
        self.assertEqual(receipt["snapshot"]["commit"], self.git("rev-parse", "HEAD").decode().strip())
        self.assertEqual(len(list(output.iterdir())), 6)
        for asset in output.iterdir():
            self.assertEqual(asset.read_bytes(), (second / asset.name).read_bytes())

        for row in receipt["archives"]:
            with zipfile.ZipFile(output / row["filename"]) as archive:
                prefix = row["archive_root"]
                payload = json.loads(archive.read(f"{prefix}/PACKAGE-MANIFEST.json"))
                hashes = {item["path"]: item["sha256"] for item in payload["files"]}
                names = hashes.keys()
                self.assertEqual(len(names), row["payload_file_count"])
                self.assertEqual(payload["payload_sha256"], row["payload_sha256"])
                self.assertNotIn("notes.md", {Path(item).name for item in names})
                path = "skills/audit/scripts/example.py"
                if row["kind"] == "installable-skill":
                    self.assertEqual(prefix, "audit")
                    self.assertIn("SKILL.md", names)
                    self.assertNotIn("skills/fix/SKILL.md", names)
                    self.assertNotIn("references/evaluation.md", names)
                    path = "scripts/example.py"
                else:
                    for skill_file in ("skills/audit/SKILL.md", "skills/fix/SKILL.md",
                                       "skills/fix/references/evaluation.md"):
                        expected = (self.repo / skill_file).read_bytes()
                        self.assertEqual(archive.read(f"{prefix}/{skill_file}"), expected)
                        self.assertEqual(hashes[skill_file], BUILDER.digest(expected))
                self.assertEqual(archive.read(f"{prefix}/{path}"), b'print("hello")\n')
                if row["kind"] == "openai-plugin":
                    self.assertIn(BUILDER.MARKETPLACE, names)
                    self.assertNotIn("README.md", names)
        for row in (output / "SHA256SUMS").read_text(encoding="ascii").splitlines():
            expected, filename = row.split("  ", 1)
            self.assertEqual(BUILDER.digest((output / filename).read_bytes()), expected)

    def test_staged_release_refuses_to_overwrite(self):
        output = self.workspace / "output"
        self.assertEqual(BUILDER.build(self.repo, output, staged=True)["snapshot"]["kind"], "index")
        existing = (output / "build-receipt.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "new directory"):
            BUILDER.build(self.repo, output, staged=True)
        self.assertEqual((output / "build-receipt.json").read_bytes(), existing)

    def test_private_tracked_file_blocks_build(self):
        self.write("skills/audit/.env", b"example-secret\n")
        self.git("add", "-f", "skills/audit/.env")
        output = self.workspace / "release"
        with self.assertRaisesRegex(ValueError, "Private or generated file"):
            BUILDER.build(self.repo, output, staged=True)
        self.assertFalse(output.exists())

    def test_version_mismatch_blocks_build(self):
        self.write("VERSION", b"9.0.0\n")
        self.git("add", "VERSION")
        with self.assertRaisesRegex(ValueError, "version"):
            BUILDER.build(self.repo, self.workspace / "release", staged=True)

    def test_fix_entry_point_must_be_present_and_named_fix(self):
        output = self.workspace / "release"
        self.write("skills/fix/SKILL.md", b"---\nname: audit\ndescription: Wrong name.\n---\n")
        self.git("add", "skills/fix/SKILL.md")
        with self.assertRaisesRegex(ValueError, "skill named fix"):
            BUILDER.build(self.repo, output, staged=True)
        self.git("rm", "-f", "skills/fix/SKILL.md")
        with self.assertRaisesRegex(ValueError, "missing skills/fix/SKILL.md"):
            BUILDER.build(self.repo, output, staged=True)


if __name__ == "__main__":
    unittest.main()
