# Release and publication

The public repository is [altmn/ai-instructions](https://github.com/altmn/ai-instructions). It follows the signed release and branch conventions of [Skill Builder](https://github.com/altmn/skill-builder/blob/v1.1.3/docs/releasing.md).

## First publication

Use a fresh `codex/` branch in an independent repository. Review the staged file inventory and create a signed root commit. Rename the bootstrap branch to `master` for publication. Keep other history outside the public repository.

Enable private vulnerability reporting, merge through pull requests with signed commits and linear history, require resolved conversations and the `standard-library` and `optional-validators` checks, and protect `v*` tags from changes and deletion.

## Build and verify

Run the local tests before releasing from the signed revision.

```sh
python3 -I -B -S -m unittest discover -s tests -v
git diff --check
python3 -I -B tools/build_release.py --output ../ai-instructions-release
```

The builder reads Git blobs from `HEAD`. For a pre-commit review, add `--staged` to build from the index. Choose a new output path with an existing parent. The builder inspects each ZIP after writing it and records the snapshot, payload identities, and archive hashes.

| Asset | Contents |
| --- | --- |
| `ai-instructions-<version>.zip` | Standalone `audit/` skill and notices |
| `ai-instructions-<version>-source.zip` | Reviewed repository source and disclosures |
| `ai-instructions-<version>-plugin.zip` | Portable plugin, marketplace, `skills/audit/`, and `skills/fix/` |
| `SHA256SUMS` | SHA-256 hashes for the archives and receipts |
| `build-receipt.json` | Snapshot and archive identities |
| `package-inspection.json` | Archive inspection results |

Smoke-test the plugin from the extracted archive in a disposable Codex environment. Register its directory as a local marketplace, install `ai-instructions@ai-instructions-dev`, and check that `ai-instructions:audit` and `ai-instructions:fix` are discoverable.

After both GitHub checks pass, create a signed `v<version>` tag from the reviewed commit and attach all six assets to the GitHub release. Download the public assets into a new directory and compare them against `SHA256SUMS` and the local build. Use `sha256sum -c SHA256SUMS` or `shasum -a 256 -c SHA256SUMS`.
