# Releasing

A release is made by `.github/workflows/release.yml`: it runs for a tag `vX.Y.Z` (which must equal
`rhobear_computer.__version__`), pushed or picked by hand (`gh workflow run release.yml --ref vX.Y.Z`), never for a
pull request or a branch. It tests, builds, signs when signing is
configured, tests the built program, and attaches the zip and its `.sha256` to a **draft** GitHub release. A person
reads the draft and publishes it.

```
git tag v0.1.0 && git push origin v0.1.0            # a release
git tag v0.1.0-rc.1 && git push origin v0.1.0-rc.1  # a release candidate (a draft pre-release), for testing
```

## Microsoft Store package

Every build also makes `rhobear-computer-<version>-x64.msix` (`packaging/build_msix.py`, run after the folder is
built). It is left unsigned on purpose: upload it to the RHOBEAR Computer product in Partner Center, and the Store
signs what it publishes. Its identity is the one Partner Center reserved (Product identity page); the manifest's
choices (alias, unvirtualized writes) are explained at the top of that script.

## Signed or not

The zip's name says which: `rhobear-computer-<version>-windows-x64.zip` only when Windows itself reports a valid
Authenticode signature on `rhobear-computer.exe`; otherwise `...-windows-x64-unsigned.zip`. The name is decided by
asking Windows (`Get-AuthenticodeSignature`), not by which steps ran.

Signing is skipped, and the run's summary says so, while the repository variable `SIGNING_PROFILE` is empty. Once it
is set, a run that does not end with a valid, timestamped signature fails.

## Signing setup (Azure Trusted Signing, no secret in this repository)

The workflow signs with [azure/trusted-signing-action](https://github.com/Azure/trusted-signing-action) (pinned to a
commit), signed in through GitHub's OpenID Connect (`azure/login`, pinned). Nothing long-lived is stored here.

Repository variables (Settings → Secrets and variables → Actions → Variables; none of them is a secret):

| Variable | What |
|---|---|
| `SIGNING_ENDPOINT` | the signing account's regional endpoint, `https://<region>.codesigning.azure.net` |
| `SIGNING_ACCOUNT` | the Trusted Signing account name |
| `SIGNING_PROFILE` | the certificate profile name. **Leave unset until the profile exists: signing stays off** |
| `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` | the identity the workflow signs in as (ids, not secrets) |

One-time, in Azure:

1. Identity validation finished and a certificate profile created in the signing account.
2. A user-assigned managed identity used for nothing else, with a **federated credential** for GitHub Actions:
   issuer `https://token.actions.githubusercontent.com`, subject
   `repo:rhobear75/computer:environment:release`, audience `api://AzureADTokenExchange`. Only a job that
   runs in this repository's `release` environment can sign in as it.
3. That identity given the role **Artifact Signing Certificate Profile Signer** (older name: Trusted Signing
   Certificate Profile Signer) on that one certificate profile, and no other role anywhere.

In GitHub: the `release` environment accepts only tags named `v*`, so nothing on a branch or in a pull request can
reach the signing identity; only people who can push a tag to this repository can. Add a required reviewer to the
environment so each signature also needs a person's yes.

Only `rhobear-computer.exe` is signed. The Python runtime files next to it keep the signatures their own publishers
gave them.
