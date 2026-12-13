# Supply coding-agent evidence

Use normalized JSON to supply sanitized instructions or run traces from agents maintaining the codebase. Set `scope` to `codebase`. Omit user messages, secrets, tenant identifiers, and production requests.

```json
{
  "schema": 1,
  "scope": "codebase",
  "exports": [
    {"reference": "coding-agent/review", "revision": "v3", "text": "Run the package's targeted tests before requesting review."}
  ],
  "requests": [
    {
      "id": "synthetic-code-review",
      "instructions": [
        {"role": "system", "exposure": "startup_injected", "source": {"path": "AGENTS.md", "start_line": 1, "end_line": 4},
         "sha256": "<SHA-256 of the complete repository source file>"},
        {"role": "developer", "exposure": "included_in_request", "reference": "coding-agent/review", "revision": "v3",
         "sha256": "<SHA-256 of the UTF-8 export text>"}
      ]
    }
  ]
}
```

Supply `exports`, `requests`, or both. A request entry represents a specific run. It names a repository source or an external reference and revision, with its source digest. Supported roles are `system`, `developer`, `agent`, and `tool_description`. Set `exposure` to `startup_injected` when the trace shows the host supplied the source at startup, `opened_during_task` when the trace shows later retrieval, or `included_in_request` when the trace verifies inclusion without establishing its timing. Repository digests appear in `snapshot.json`. Export digests cover the exact decoded text, including line endings.

The scan matches observations by digest and checks the cited line range. Exposure timing comes from the supplied trace. Every named repository source must have readable text in the snapshot. When its range or digest is stale, review the current source and record the observation as unverified. An external reference without a matching export also stays unverified. Cite the private copy of a supplied export with `"origin": "export"`.
