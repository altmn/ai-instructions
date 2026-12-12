from pathlib import Path
import sys
from textwrap import dedent
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "audit" / "scripts"))
from runtime_discovery import discover_runtime


class RuntimeDiscoveryTests(unittest.TestCase):
    def test_python_support_app_links_local_template_and_tool_but_skips_user_data(self):
        result = discover_runtime({
            "support/app.py": dedent("""\
                from pathlib import Path
                policy = (Path(__file__).parent / "prompts" / "handoff.md").read_text()
                unused_prompt = "Do not send this"
                messages = [
                    {"role": "system", "content": policy},
                    {"role": "user", "content": retrieved_article},
                    {"role": "tool", "content": lookup_result},
                ]
                client.chat.completions.create(
                    messages=messages,
                    tools=[{"type": "function", "function": {"description": "Hand off the conversation"}}],
                )
                """),
            "support/prompts/handoff.md": "Offer a human handoff.\nAsk for the requested time zone.\n",
            "support/README.md": "client.responses.create(instructions='example')",
        })
        findings = result["findings"]
        linked = {row["role"]: row for row in findings if row["status"] == "statically_bound"}
        self.assertEqual(linked["system"]["source"], {"path": "support/prompts/handoff.md", "start_line": 1, "end_line": 2})
        self.assertEqual(linked["system"]["call"]["start_line"], 9)
        self.assertEqual(linked["tool"]["kind"], "tool_description")
        self.assertEqual(linked["tool"]["source"]["start_line"], 11)
        self.assertEqual(set(linked), {"system", "tool"})
        self.assertEqual([row["source"]["start_line"] for row in findings if row["status"] == "candidate"], [3])
        self.assertEqual(result["gaps"], [])
        self.assertNotIn("Hand off the conversation", str(result))

    def test_python_remote_and_conditional_values_remain_unresolved(self):
        result = discover_runtime({"app.py": dedent("""\
            remote_policy = registry.get("support-instructions")
            current_policy = remote_policy if enabled else local_policy
            client.responses.create(instructions=current_policy, input=user_text)
            client.responses.create(instructions=registry.get("another-policy"))
            """)})
        self.assertEqual(result["findings"], [])
        self.assertEqual([(row["source"]["start_line"], row["kind"]) for row in result["gaps"]], [
            (2, "conditional_instruction"),
            (4, "unresolved_instruction"),
        ])

    def test_javascript_ignores_comments_and_inert_strings_and_cites_request_roles(self):
        result = discover_runtime({"app.ts": dedent("""\
            // client.responses.create({instructions:"comment"});
            const example = 'client.responses.create({instructions:"example"})';
            const pattern = /client.responses.create\\({instructions:"pattern"}\\)/;
            const developerPrompt = "Ask for the timezone";
            const unusedPrompt = "Never passed to the request";
            const messages = [
              {role:"developer", content: developerPrompt},
              {role:"user", content: retrieved},
            ];
            client.chat.completions.create({messages, tools: [{description:"Check support hours"}]});
            """)})
        self.assertEqual([(row["source"]["start_line"], row.get("role"), row["status"]) for row in result["findings"]], [
            (4, "developer", "statically_bound"),
            (5, None, "candidate"),
            (10, "tool", "statically_bound"),
        ])
        self.assertTrue(all(row.get("call", {}).get("start_line") == 10
                            for row in result["findings"] if row["status"] == "statically_bound"))
        self.assertEqual(result["gaps"], [])

    def test_javascript_anchored_template_and_registry_variant_have_distinct_evidence(self):
        result = discover_runtime({
            "support/app.mjs": dedent("""\
                const basePolicy = fs.readFileSync(new URL("./prompts/base.txt", import.meta.url), "utf8");
                const regionalPolicy = enabled ? registry.get(region) : "";
                client.messages.create({system:[{type:"text", text:basePolicy}, {type:"text", text:regionalPolicy}]});
                """),
            "support/prompts/base.txt": "Offer a human contact when requested.\n",
        })
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["source"]["path"], "support/prompts/base.txt")
        self.assertEqual(result["gaps"][0]["kind"], "conditional_instruction")
        self.assertEqual(result["gaps"][0]["source"]["start_line"], 2)

    def test_scoped_inputs_do_not_use_external_template_paths(self):
        result = discover_runtime({
            "app.py": 'client.responses.create(instructions=(Path(__file__).parent / "../outside.txt").read_text())',
            "prompts/only-candidate.txt": "Could be used by a different app.\n",
            "source.go": 'const systemPrompt = "Needs project interpretation";',
        })
        self.assertEqual({row["status"] for row in result["findings"]}, {"candidate"})
        self.assertEqual({row["source"]["path"] for row in result["findings"]}, {
            "prompts/only-candidate.txt", "source.go",
        })
        self.assertEqual(result["gaps"][0]["kind"], "unavailable_template")

    def test_scanner_reports_unparseable_sources_and_is_deterministic(self):
        sources = {"broken.ts": "a.client.messages.create({", "broken.py": 'client.responses.create("',
                   "prompts/unbound.md": "Prompt stub\n"}
        result = discover_runtime(sources)
        self.assertEqual(result, discover_runtime(dict(reversed(list(sources.items())))))
        self.assertEqual([row["kind"] for row in result["gaps"]], ["unsupported_source", "unsupported_source"])
        self.assertEqual(result["findings"][0]["kind"], "prompt_asset")

    def test_config_discovers_instruction_keys_and_explicit_roles_conservatively(self):
        result = discover_runtime({
            "agent.json": '{"messages":[{"role":"developer","content":"Guide"},{"role":"user","content":"Example"}]}',
            "agent.toml": 'system_prompt = "Follow the support policy"\nsource = "development"\n',
            "agent.yaml": 'instructions: |\n  system_prompt: example inside the block\nmodel: assistant\n',
            "settings.json": '{"system":"production","content":"hello"}',
        })
        self.assertEqual(
            [(row["source"]["path"], row["source"]["start_line"], row["status"]) for row in result["findings"]],
            [("agent.json", 1, "candidate"), ("agent.toml", 1, "candidate"), ("agent.yaml", 1, "candidate")],
        )

    def test_explicit_provider_prompt_and_unknown_roles_are_gaps(self):
        result = discover_runtime({
            "app.ts": 'client.responses.create({ prompt: { id: "managed" }, input: [{role:"policy",content:"custom"}] });',
            "app.py": 'client.responses.create(prompt={"id":"managed"}, messages=[{"role":"policy","content":"custom"}])',
        })
        self.assertEqual(result["findings"], [])
        self.assertEqual([row["kind"] for row in result["gaps"]], [
            "remote_instruction", "unresolved_instruction", "remote_instruction", "unresolved_instruction",
        ])

    def test_mutated_message_list_and_spread_options_stay_unresolved(self):
        result = discover_runtime({
            "app.py": 'messages = [{"role":"system","content":"initial"}]\n'
                      'messages.append(next_message)\nclient.chat.completions.create(messages=messages)\n',
            "app.ts": 'client.responses.create({instructions: "initial", ...options});',
        })
        self.assertEqual(result["findings"], [])
        self.assertEqual([row["kind"] for row in result["gaps"]], [
            "unresolved_instruction", "unresolved_instruction",
        ])


if __name__ == "__main__":
    unittest.main()
