from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import inventory


class InventoryTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.parent = Path(directory.name)
        self.root = self.parent / "project"
        self.root.mkdir()

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            file.write_bytes(content)
        else:
            file.write_text(content, encoding="utf-8")
        return file

    def test_scoped_rules_use_git_root_and_record_codex_precedence(self):
        commit = "a" * 40
        self.write(".git/HEAD", "ref: refs/heads/main\n")
        self.write(".git/packed-refs", f"# pack-refs\n{commit} refs/heads/main\n")
        self.write("AGENTS.md", "# Project instructions\nRun unit checks.\n")
        self.write("apps/AGENTS.md", "Older app rule.\n")
        self.write("apps/AGENTS.override.md", "Use the app check.\n")
        scoped = self.write("apps/support/handler.py", "print('test fixture')\n")
        self.write("apps/other/AGENTS.md", "Other component instructions.\n")
        self.write(".github/instructions/python.instructions.md",
                   '---\napplyTo: "apps/support/*.py"\n---\nUse typed inputs.\n')
        self.write(".cursor/rules/checks.mdc", "---\nalwaysApply: true\n---\nRead CI configuration.\n")

        result, sources = inventory.collect(scoped.parent)
        rules = {row["source"]["path"]: row for row in result["development"]}
        self.assertEqual(result["root"], str(self.root.resolve()))
        self.assertEqual(result["coverage"]["scope"], "apps/support")
        self.assertEqual(result["coverage"]["git"]["commit"], commit)
        self.assertEqual(rules["apps/AGENTS.md"]["status"], "candidate")
        self.assertEqual(rules["apps/AGENTS.md"]["binding"]["path"], "apps/AGENTS.override.md")
        self.assertEqual(rules["apps/AGENTS.override.md"]["scope"], "apps")
        self.assertEqual(rules[".github/instructions/python.instructions.md"]["scope"], "apps/support/*.py")
        self.assertEqual(rules[".github/instructions/python.instructions.md"]["binding"]["start_line"], 2)
        self.assertEqual(rules[".cursor/rules/checks.mdc"]["status"], "statically_bound")
        self.assertNotIn("apps/other/AGENTS.md", sources)

    def test_mixed_documents_keep_only_evidenced_section_as_candidate(self):
        self.write("README.md", "# Human setup\nInstall the app.\n## Instructions for AI agents\n"
                   "Use structured output.\n### Further guidance\nEscalate uncertain writes.\n"
                   "## Manual testing\nCompare colors.\n")

        result, _ = inventory.collect(self.root)
        self.assertEqual(len(result["development"]), 1)
        finding = result["development"][0]
        self.assertEqual(finding["status"], "candidate")
        self.assertEqual(finding["source"], {"path": "README.md", "start_line": 3, "end_line": 6})

    def test_scope_can_import_from_repo_but_not_read_external_or_example_imports(self):
        self.write("CLAUDE.md", """# Notes
See @docs/Policy\\ Guide.md.
See \u0060@docs/inline.md\u0060 in this example.
~~~md
@docs/fenced.md
~~~
@../external.md
""")
        self.write("docs/Policy Guide.md", "Retain the check.\nSee @more.md.\n")
        self.write("docs/more.md", "Follow project checks.\n")
        self.write("docs/inline.md", "Inline example.\n")
        self.write("docs/fenced.md", "Fenced example.\n")
        target = self.write("service/app.py", "pass\n").parent
        (self.parent / "external.md").write_text("External content", encoding="utf-8")

        result, sources = inventory.collect(target, repository_root=self.root)
        imported = {row["source"]["path"]: row for row in result["development"] if row["kind"] == "claude_import"}
        self.assertEqual(set(imported), {"docs/Policy Guide.md", "docs/more.md"})
        self.assertEqual(imported["docs/Policy Guide.md"]["binding"]["start_line"], 2)
        self.assertNotIn("docs/inline.md", sources)
        self.assertNotIn("docs/fenced.md", sources)
        self.assertTrue(any("leaves the repository" in row["reason"] for row in result["gaps"]))

    def test_optional_paths_respect_sensitive_and_nested_checkout_boundaries(self):
        self.write("app/main.js", "const app = 'fixture';\n")
        self.write("other/explicit.txt", "Explicit context.\n")
        self.write("other/.env.testing", "FIXTURE_TOKEN=private\n")
        self.write("other/vendor/.git", "gitdir: /outside\n")
        self.write("other/vendor/ignored.txt", "Unrelated checkout.\n")

        result, sources = inventory.collect(
            self.root / "app", repository_root=self.root,
            extra_paths=[Path("other/explicit.txt"), Path("other/.env.testing"), Path("other/vendor/ignored.txt")],
        )
        self.assertEqual(set(sources), {"app/main.js", "other/explicit.txt"})
        self.assertTrue(any("Sensitive" in row["reason"] for row in result["gaps"]))
        self.assertTrue(any("nested Git checkout" in row["reason"] for row in result["gaps"]))
        with self.assertRaisesRegex(ValueError, "inside the repository"):
            inventory.collect(self.root, extra_paths=[Path("../external.txt")])

    def test_symbolic_links_are_excluded_during_walk_and_explicit_reads(self):
        external = self.parent / "external"
        external.mkdir()
        (external / "secret.txt").write_text("unrelated", encoding="utf-8")
        try:
            (self.root / "linked").symlink_to(external, target_is_directory=True)
            (self.root / "alias.txt").symlink_to(external / "secret.txt")
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links are unavailable.")

        result, sources = inventory.collect(self.root, extra_paths=[Path("linked/secret.txt")])
        self.assertEqual(sources, {})
        self.assertTrue(any(row["status"] == "excluded" for row in result["files"]))
        with self.assertRaisesRegex(ValueError, "real directories"):
            inventory.collect(self.root / "linked")

    def test_hashes_use_exact_bytes_and_text_limits_are_visible(self):
        data = b"\xef\xbb\xbf# Agent guidance\r\nDo work.\r\n"
        self.write("AGENTS.md", data)
        self.write("large.py", b"a" * 65)
        self.write("non_utf8.py", b"\xff\x00")
        with patch.object(inventory, "MAX_FILE_BYTES", 64):
            result, sources = inventory.collect(self.root)
        records = {row["path"]: row for row in result["files"]}
        self.assertEqual(records["AGENTS.md"]["sha256"], sha256(data).hexdigest())
        self.assertEqual(records["AGENTS.md"]["bytes"], len(data))
        self.assertEqual(records["AGENTS.md"]["line_count"], 2)
        self.assertEqual(sources["AGENTS.md"], "# Agent guidance\r\nDo work.\r\n")
        self.assertEqual(records["large.py"]["status"], "too_large")
        self.assertNotIn("non_utf8.py", sources)
        self.assertEqual(result["coverage"]["status"], "partial")

    def test_portable_plugin_and_local_marketplace_register_skills(self):
        self.write("plugin.json", json.dumps({"name": "sample", "extensions": {"com.openai": {}}}))
        plugin_skill = self.write("skills/review/SKILL.md", "# Review work\n")
        self.write("skills/review/examples/nested/SKILL.md", "# Illustrative skill example\n")
        self.write(".agents/plugins/marketplace.json", json.dumps({
            "plugins": [{"source": {"source": "local", "path": "./components/market-plugin"}}]
        }))
        self.write("components/market-plugin/skills/check/SKILL.md", "# Check work\n")

        result, _ = inventory.collect(self.root)
        skills = {row["source"]["path"]: row for row in result["development"] if row["kind"] == "skill_entry"}
        self.assertEqual(skills["skills/review/SKILL.md"]["binding"]["path"], "plugin.json")
        self.assertEqual(skills["skills/review/examples/nested/SKILL.md"]["status"], "candidate")
        entry = skills["components/market-plugin/skills/check/SKILL.md"]
        self.assertEqual(entry["status"], "statically_bound")
        self.assertEqual(entry["binding"]["path"], ".agents/plugins/marketplace.json")
        scoped, _ = inventory.collect(plugin_skill.parent, repository_root=self.root)
        self.assertEqual(scoped["development"][0]["binding"]["path"], "plugin.json")


if __name__ == "__main__":
    unittest.main()
