from hashlib import sha256
import json
from pathlib import Path
import subprocess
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

    def test_path_inside_checkout_inventories_the_whole_project(self):
        commit = "a" * 40
        self.write(".git/HEAD", "ref: refs/heads/main\n")
        self.write(".git/packed-refs", f"# pack-refs\n{commit} refs/heads/main\n")
        self.write("AGENTS.md", "# Project instructions\nRun unit checks.\n")
        self.write("apps/AGENTS.md", "Older app rule.\n")
        self.write("apps/AGENTS.override.md", "Use the app check.\n")
        scoped = self.write("apps/support/handler.py", "print('test fixture')\n")
        self.write("apps/other/AGENTS.md", "Other component instructions.\n")
        self.write("services/worker/AGENTS.md", "Worker instructions.\n")
        self.write("services/worker/.cursor/rules/tools.mdc",
                   '---\nglobs: "*.ts"\n---\nUse the worker fixture.\n')
        self.write(".github/instructions/python.instructions.md",
                   '---\napplyTo: "apps/support/*.py"\n---\nUse typed inputs.\n')
        self.write(".cursor/rules/checks.mdc", "---\nalwaysApply: true\n---\nRead CI configuration.\n")

        result, sources = inventory.collect(scoped.parent)
        rules = {row["source"]["path"]: row for row in result["development"]}
        self.assertEqual(result["root"], str(self.root.resolve()))
        self.assertEqual(result["target"], str(scoped.parent.resolve()))
        self.assertEqual(result["coverage"]["scope"], ".")
        self.assertEqual(result["coverage"]["git"]["commit"], commit)
        self.assertEqual(rules["apps/AGENTS.md"]["status"], "candidate")
        self.assertEqual(rules["apps/AGENTS.md"]["binding"]["path"], "apps/AGENTS.override.md")
        self.assertEqual(rules["apps/AGENTS.override.md"]["scope"], "apps")
        self.assertEqual(rules[".github/instructions/python.instructions.md"]["scope"], "apps/support/*.py")
        self.assertEqual(rules[".github/instructions/python.instructions.md"]["binding"]["start_line"], 2)
        self.assertEqual(rules[".cursor/rules/checks.mdc"]["status"], "statically_bound")
        self.assertIn("apps/other/AGENTS.md", sources)
        self.assertIn("services/worker/AGENTS.md", rules)
        component_rule = rules["services/worker/.cursor/rules/tools.mdc"]
        self.assertEqual(component_rule["status"], "candidate")
        self.assertEqual(component_rule["workspace"], "services/worker")
        self.assertEqual(component_rule["scope"], "*.ts")
        areas = {area["path"]: area for area in result["coverage"]["areas"]}
        self.assertEqual(areas["."]["utf8_files"], 1)
        self.assertEqual(areas["apps"]["files"], 4)
        self.assertEqual(areas["services"]["utf8_files"], 2)
        with self.assertRaisesRegex(ValueError, "match the containing Git checkout"):
            inventory.collect(scoped.parent, repository_root=self.root / "apps")

    def test_mixed_documents_keep_only_evidenced_section_as_candidate(self):
        self.write("README.md", "# Human setup\nInstall the app.\n## Instructions for coding agents\n"
                   "Use structured output.\n### Further guidance\nEscalate uncertain writes.\n"
                   "## Manual testing\nCompare colors.\n")
        self.write("docs/design.md", "# Design decisions\nFor readers.\n"
                   "## Development agent guidance\nReview the rationale.\n")

        result, _ = inventory.collect(self.root)
        findings = {row["source"]["path"]: row for row in result["development"]}
        finding = findings["README.md"]
        self.assertEqual(finding["status"], "candidate")
        self.assertEqual(finding["source"], {"path": "README.md", "start_line": 3, "end_line": 6})
        self.assertEqual(findings["docs/design.md"]["source"], {"path": "docs/design.md", "start_line": 3, "end_line": 4})

    def test_git_index_coverage_separates_tracked_gaps_from_local_paths(self):
        def git(*arguments):
            subprocess.run(["git", "-C", str(self.root), *arguments], check=True,
                           capture_output=True, timeout=5)

        git("init", "--quiet")
        self.write("AGENTS.md", "Run project checks.\n")
        self.write(".env.example", "FIXTURE_ONLY=1\n")
        self.write("build/checked-in.txt", "Intentionally omitted generated output.\n")
        removed = self.write("removed.md", "Document deleted in working tree.\n")
        git("add", "--", "AGENTS.md", ".env.example", "build/checked-in.txt", "removed.md")
        removed.unlink()
        self.write("tmp/.env.local", "FIXTURE_ONLY=1\n")

        result, _ = inventory.collect(self.root)
        records = {row["path"]: row for row in result["files"]}
        gaps = {row["path"]: row for row in result["gaps"]}
        self.assertEqual(result["coverage"]["git"]["tracked"],
                         {"files": 4, "hashed": 1, "utf8_files": 1, "missing": 2})
        self.assertTrue(records["AGENTS.md"]["tracked"])
        self.assertTrue(gaps[".env.example"]["tracked"])
        self.assertFalse(gaps[".env.example"]["scope_exclusion"])
        self.assertTrue(gaps["build"]["tracked"])
        self.assertFalse(gaps["build"]["scope_exclusion"])
        self.assertTrue(gaps["removed.md"]["tracked"])
        self.assertTrue(gaps["removed.md"]["blocking"])
        self.assertFalse(gaps["tmp/.env.local"].get("tracked", False))
        self.assertTrue(gaps["tmp/.env.local"]["scope_exclusion"])

    def test_ignored_output_and_audit_workspaces_do_not_screen_arbitrary_project_subtrees(self):
        subprocess.run(["git", "-C", str(self.root), "init", "--quiet"], check=True, capture_output=True)
        self.write(".gitignore", "node_modules/\ndist/\n")
        self.write("node_modules/pkg/SKILL.md", "Third-party fixture.\n")
        self.write("build/AGENTS.md", "Authored root in a conventional output directory.\n")
        self.write("dist/AGENTS.md", "An ignored name alone does not establish a generated file.\n")
        self.write("app/credentials/AGENTS.md", "A familiar name can also denote a project component.\n")
        output = self.write("checks/project-audit/review.json", '{"generated": true}\n').parent

        result, sources = inventory.collect(self.root, report_workspace=output)
        gaps = {gap["path"]: gap for gap in result["gaps"]}
        self.assertTrue(gaps["node_modules"]["scope_exclusion"])
        self.assertFalse(gaps["build"]["scope_exclusion"])
        self.assertFalse(gaps["dist"]["scope_exclusion"])
        self.assertFalse(gaps["app/credentials"]["scope_exclusion"])
        self.assertTrue(gaps["checks/project-audit"]["scope_exclusion"])
        self.assertNotIn("checks/project-audit/review.json", sources)
        self.assertEqual(result["coverage"]["report_workspace"], "checks/project-audit")

        result, sources = inventory.collect(self.root, extra_paths=[Path("node_modules"), Path("build")])
        self.assertIn("node_modules/pkg/SKILL.md", sources)
        self.assertIn("build/AGENTS.md", sources)
        self.assertEqual(result["coverage"]["extra_paths"], ["build", "node_modules"])

    def test_nested_checkouts_and_report_workspaces_cannot_hide_tracked_sources(self):
        def git(*arguments):
            subprocess.run(["git", "-C", str(self.root), *arguments], check=True, capture_output=True)

        git("init", "--quiet")
        self.write("nested/AGENTS.md", "Instructions tracked by the parent checkout.\n")
        self.write(".local/ai-instructions/AGENTS.md", "Tracked internal instructions.\n")
        missing = self.write("review/AGENTS.md", "A missing tracked path in the output workspace.\n")
        git("add", "--", "nested/AGENTS.md", ".local/ai-instructions/AGENTS.md", "review/AGENTS.md")
        self.write("nested/.git", "gitdir: /outside\n")
        missing.unlink()

        result, _ = inventory.collect(self.root, report_workspace=missing.parent)
        gaps = {row["path"]: row for row in result["gaps"]}
        for path in ("nested", ".local/ai-instructions", "review"):
            with self.subTest(path=path):
                self.assertTrue(gaps[path]["tracked"])
                self.assertTrue(gaps[path]["blocking"])
                self.assertFalse(gaps[path]["scope_exclusion"])

    def test_tracked_instruction_under_conventional_output_must_be_admitted(self):
        def git(*arguments):
            subprocess.run(["git", "-C", str(self.root), *arguments], check=True, capture_output=True)

        git("init", "--quiet")
        self.write("build/AGENTS.md", "Instructions tracked in a conventional output directory.\n")
        git("add", "--", "build/AGENTS.md")

        result, sources = inventory.collect(self.root)
        gap = next(row for row in result["gaps"] if row["path"] == "build/AGENTS.md")
        self.assertNotIn("build/AGENTS.md", sources)
        self.assertTrue(gap["blocking"])
        self.assertIn("--extra-path", gap["reason"])

        result, sources = inventory.collect(self.root, extra_paths=[Path("build")])
        self.assertIn("build/AGENTS.md", sources)
        self.assertFalse(any(gap.get("blocking") for gap in result["gaps"]))

    def test_uninitialized_gitlink_is_an_independent_project(self):
        def git(*arguments):
            subprocess.run(["git", "-C", str(self.root), *arguments], check=True, capture_output=True)

        git("init", "--quiet")
        git("update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},third-party")
        result, sources = inventory.collect(self.root)
        gap = next(row for row in result["gaps"] if row["path"] == "third-party")
        self.assertEqual(sources, {})
        self.assertTrue(gap["scope_exclusion"])
        self.assertTrue(gap["tracked"])
        self.assertFalse(gap.get("blocking", False))

    def test_unavailable_index_and_directory_are_completion_blockers(self):
        self.write(".git/HEAD", "ref: refs/heads/main\n")
        self.write("app/AGENTS.md", "An unreadable directory can conceal guidance.\n")
        children = inventory.Inventory.children

        def inaccessible(instance, relative):
            if relative == Path("app"):
                raise PermissionError("restricted fixture")
            return children(instance, relative)

        with patch.object(inventory.Inventory, "children", new=inaccessible), patch.object(
            inventory, "git_index_paths", return_value=None
        ):
            result, _ = inventory.collect(self.root)
        gaps = {row["path"]: row for row in result["gaps"]}
        self.assertTrue(gaps["."]["blocking"])
        self.assertTrue(gaps["app"]["blocking"])

    def test_explicit_project_root_includes_siblings_without_treating_examples_as_imports(self):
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
        self.assertIn("docs/inline.md", sources)
        self.assertIn("docs/fenced.md", sources)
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

    def test_area_gaps_show_generated_and_budget_limited_subtrees(self):
        self.write("app/AGENTS.md", "App instructions.\n")
        self.write("build/template.md", "Generated instructions.\n")
        self.write("services/AGENTS.md", "Service instructions.\n")

        result, sources = inventory.collect(self.root)
        areas = {area["path"]: area for area in result["coverage"]["areas"]}
        self.assertEqual(areas["build"]["intentional_gaps"], 1)
        self.assertNotIn("build/template.md", sources)
        _, explicit = inventory.collect(self.root, extra_paths=[Path("build")])
        self.assertIn("build/template.md", explicit)

        with patch.object(inventory, "MAX_ENTRIES", 4):
            result, _ = inventory.collect(self.root)
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertEqual(result["coverage"]["entries_screened"], 4)
        areas = {area["path"]: area for area in result["coverage"]["areas"]}
        self.assertEqual(areas["app"]["gaps"], 1)
        self.assertEqual(areas["services"]["gaps"], 1)
        self.assertTrue(all(gap.get("blocking", False) for gap in result["gaps"] if "budget" in gap["reason"]))

    def test_nested_checkout_is_identified_even_when_enumeration_budget_is_limited(self):
        self.write("vendor/a.md", "Separate project instructions.\n")
        self.write("vendor/.git", "gitdir: /outside\n")
        with patch.object(inventory, "MAX_ENTRIES", 3):
            result, sources = inventory.collect(self.root)
        self.assertEqual(sources, {})
        self.assertEqual(result["gaps"][0]["path"], "vendor")
        self.assertIn("Nested Git checkout", result["gaps"][0]["reason"])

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

    def test_hashes_use_exact_bytes_and_only_utf8_text_is_indexed(self):
        guidance = "# Agent guidance\r\nDo work. é\r\n"
        data = guidance.encode("utf-8-sig")
        self.write("AGENTS.md", data)
        self.write("non_utf8.py", b"print('hello')\n\xc3")
        self.write("binary.bin", b"text before a NUL\x00")
        with patch.object(inventory, "READ_CHUNK_BYTES", 1):
            result, sources = inventory.collect(self.root)
        records = {row["path"]: row for row in result["files"]}
        self.assertEqual(records["AGENTS.md"]["sha256"], sha256(data).hexdigest())
        self.assertEqual(records["AGENTS.md"]["bytes"], len(data))
        self.assertEqual(records["AGENTS.md"]["line_count"], 2)
        self.assertEqual(sources, {"AGENTS.md": guidance})
        self.assertEqual(records["non_utf8.py"]["status"], "hashed")
        self.assertEqual(records["binary.bin"]["status"], "hashed")
        self.assertEqual(result["coverage"]["status"], "partial")

    def test_encoded_guidance_and_unidentified_binary_remain_visible(self):
        self.write("AGENTS.md", "Internal instructions.\n".encode("utf-16"))
        self.write("unclear", b"codebase\0other bytes")
        self.write("assets/example.png", b"\x89PNG\r\n\x1a\nfixture")
        self.write("assets/mislabeled.png", b"\0unknown data")
        result, _ = inventory.collect(self.root)
        gaps = {row["path"]: row for row in result["gaps"]}
        self.assertTrue(gaps["AGENTS.md"]["blocking"])
        self.assertFalse(gaps["unclear"]["blocking"])
        self.assertIn("assets/mislabeled.png", gaps)
        self.assertNotIn("assets/example.png", gaps)

    def test_lfs_placeholder_cannot_be_reviewed_as_the_instruction_file(self):
        pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{'a' * 64}\nsize 83000\n"
        self.write("AGENTS.md", pointer)
        self.write("guide/document.md", pointer)
        result, sources = inventory.collect(self.root)
        gaps = {row["path"]: row for row in result["gaps"]}
        files = {row["path"]: row for row in result["files"]}
        self.assertNotIn("AGENTS.md", sources)
        self.assertTrue(gaps["AGENTS.md"]["blocking"])
        self.assertIn("Git LFS placeholder", gaps["AGENTS.md"]["reason"])
        self.assertNotIn("guide/document.md", sources)
        self.assertIn("guide/document.md", gaps)
        self.assertEqual(files["AGENTS.md"]["content_kind"], "lfs_pointer")

    def test_chunked_reads_reject_files_that_change_while_open(self):
        source = self.write("source.txt", b"abcdefgh")
        with patch.object(inventory, "READ_CHUNK_BYTES", 4):
            chunks = inventory.member_chunks(self.root, Path("source.txt"))
            self.assertEqual(next(chunks), b"abcd")
            with source.open("ab") as stream:
                stream.write(b"i")
            with self.assertRaisesRegex(RuntimeError, "changed while it was being read"):
                list(chunks)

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
        scoped_skills = {row["source"]["path"]: row for row in scoped["development"]}
        self.assertEqual(scoped_skills["skills/review/SKILL.md"]["binding"]["path"], "plugin.json")

    def test_skill_finds_instruction_labeled_local_references_as_candidates(self):
        self.write("skills/audit/SKILL.md", "Follow the [review instructions](references/review.md).\n"
                   "Compare the [examples](references/examples.md).\n"
                   "~~~md\n[Rules](references/examples.md)\n~~~\n"
                   "Read the [policy](https://example.org/rules.md) and [missing rules](references/missing.md).\n")
        self.write("skills/audit/references/review.md", "Review findings.\n")
        self.write("skills/audit/references/examples.md", "An illustrative example.\n")
        result, _ = inventory.collect(self.root)
        references = [row for row in result["development"] if row["kind"] == "skill_reference"]
        self.assertEqual(len(references), 1)
        self.assertEqual(references[0]["source"]["path"], "skills/audit/references/review.md")
        self.assertEqual(references[0]["status"], "candidate")
        self.assertEqual(references[0]["binding"]["start_line"], 1)
        self.assertEqual(len(result["gaps"]), 1)
        self.assertEqual(result["gaps"][0]["source"]["start_line"], 6)

    def test_unavailable_internal_bindings_block_and_empty_bindings_can_be_screened(self):
        self.write("CLAUDE.md", "@missing.md\n@legacy.md\n@empty.md\n")
        self.write("legacy.md", "Extended encoding.\n".encode("utf-16"))
        self.write("empty.md", "")
        self.write("skills/audit/SKILL.md", "[Review instructions](references/missing.md)\n"
                   "[Older rules](references/unreadable.md)\n[Empty policy](references/empty.md)\n"
                   "[Working instructions](references/Policy%20Guide.md)\n")
        self.write("skills/audit/references/unreadable.md", "Extended encoding.\n".encode("utf-16"))
        self.write("skills/audit/references/empty.md", "")
        self.write("skills/audit/references/Policy Guide.md", "Use the working instructions.\n")

        result, sources = inventory.collect(self.root)
        binding_gaps = {row["target"]: row for row in result["gaps"] if "target" in row}
        self.assertEqual(set(binding_gaps), {"missing.md", "legacy.md", "skills/audit/references/missing.md",
                                             "skills/audit/references/unreadable.md"})
        self.assertTrue(all(row["blocking"] for row in binding_gaps.values()))
        self.assertEqual(sources["empty.md"], "")
        self.assertEqual(sources["skills/audit/references/empty.md"], "")
        self.assertIn("skills/audit/references/Policy Guide.md",
                      {row["source"]["path"] for row in result["development"]})

    def test_late_sections_and_links_are_discovered(self):
        self.write("guide.md", "## Guidance for coding agents\nUse project checks.\n" * 300)
        self.write("skills/audit/SKILL.md", "[Review instructions](references/review.md)\n" * 520
                   + "[Other instructions](../shared/POLICY)\n")
        self.write("skills/audit/references/review.md", "Use the project policy.\n")
        self.write("skills/shared/POLICY", "Retain the relevant guidance.\n")
        self.write(".cursor/rules/checks.mdc", "---\n" + "# Detail\n" * 210 + "alwaysApply: true\n---\nCheck CI.\n")

        result, _ = inventory.collect(self.root)
        self.assertFalse(result["gaps"])
        sections = [row for row in result["development"] if row["kind"] == "agent_facing_section"]
        self.assertEqual(len(sections), 300)
        self.assertEqual(sections[-1]["source"]["end_line"], 600)
        references = [row for row in result["development"] if row["kind"] == "skill_reference"]
        self.assertEqual(len(references), 521)
        self.assertEqual(references[-1]["source"]["path"], "skills/shared/POLICY")
        rule = next(row for row in result["development"] if row["kind"] == "cursor_rule")
        self.assertEqual(rule["binding"]["start_line"], 212)

    def test_deep_claude_imports_remain_discoverable(self):
        self.write("CLAUDE.md", "@imports/0.md\n")
        for number in range(6):
            self.write(f"imports/{number}.md", f"@{number + 1}.md\n")
        self.write("imports/6.md", "Late candidate rule.\n")

        result, _ = inventory.collect(self.root)
        deep = next(row for row in result["development"] if row["source"]["path"] == "imports/6.md")
        self.assertEqual(deep["status"], "candidate")
        self.assertFalse(result["gaps"])


if __name__ == "__main__":
    unittest.main()
