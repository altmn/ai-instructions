# Supply request or prompt evidence

The audit can use local paths found by the scan and normalized JSON evidence you supply. Keep user messages, secrets, tenant identifiers, and production request bodies out of the evidence. Use synthetic data or sanitized exports and identifiers.

```json
{
  "schema": 1,
  "exports": [
    {"reference": "helpdesk/handoff", "revision": "v3", "text": "Offer a handoff after confirming that the user wants one."}
  ],
  "requests": [
    {
      "id": "synthetic-handoff",
      "instructions": [
        {"role": "system", "source": {"path": "support/prompt.md", "start_line": 1, "end_line": 4},
         "sha256": "<SHA-256 of the complete repository source file>"},
        {"role": "developer", "reference": "helpdesk/handoff", "revision": "v3",
         "sha256": "<SHA-256 of the UTF-8 export text>"}
      ]
    }
  ]
}
```

Supply `exports`, `requests`, or both. A request entry represents what was observed in a specific run. It names a repository source or an external reference and revision, with its source digest. The supported instruction roles are `system`, `developer`, `agent`, and `tool_description`. Repository digests appear in `snapshot.json`. Export digests cover the exact decoded text, including line endings.

The scan records a matched observation only when it can link the evidence to the indexed source or export by digest and confirm the requested line range. Treat matching observations as evidence about that request. Reports flag missing sources or stale digests. Supplied exports are copied to the private audit workspace and can be cited with `"origin": "export"`.
