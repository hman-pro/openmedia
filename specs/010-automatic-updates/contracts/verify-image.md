# Contract: `validate_release.py verify-image`

```text
python3 validate_release.py verify-image --directory DIR --image REF --version V \
  --source-revision SHA --policy POLICY.json
```

Same arguments and policy validation as `verify`.

## Checks (all of `verify` except the source archives)

1. Policy validation (`validate_policy`), immutable image reference shape.
2. `release-manifest.json` validates (`validate_manifest`) and names `V`, `SHA`, and the
   digest of `REF`.
3. Every manifest artifact is present and matches its size and SHA-256, **except** the parts
   listed in `source-manifest.json` `parts` (the `sources-*.tar.gz` and `notices.tar.gz`
   archives), which are not required to be present.
4. `source-manifest.json` validates; its `parts` are each bound to a manifest artifact with the
   same SHA-256 (so skipping them cannot hide a substitution in the manifest).
5. OCI index: two children, platforms and digests equal the manifest's; each raw child manifest
   hashes to its platform digest and names the platform config ID.
6. Inventories equal `source-manifest.json` inventories and join to the config ID, version and
   revision; SBOMs are non-empty SPDX.
7. The two `gh attestation verify` calls on the raw index and the raw manifest, identical to
   `verify` (local bundles, anonymous environment, pinned identity, issuer, workflow, hosted
   runners), and the same claim checks.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | verified |
| 2 | usage error (argument parsing) |
| 3 | policy, local content, identity or attestation-claim mismatch (`ReleaseError`, unreadable files) |
| 4 | a `gh attestation verify` command failed (signature failure or network) |
| 5 | the local verifier setup is unusable: unreadable policy, missing `gh`, wrong `gh` version (checked before any release content) |

The full `verify` command is unchanged and remains the manual acceptance check.
