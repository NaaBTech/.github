<!-- markdownlint-disable-next-line MD041 -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="profile/assets/brand/naab-tech-logo-dark.svg">
    <img src="profile/assets/brand/naab-tech-logo-light.svg" alt="NaaB Tech — Organization Resources" width="520">
  </picture>
</p>

[![Validate documentation](https://github.com/NaaBTech/.github/actions/workflows/validate-docs.yml/badge.svg?branch=main)](https://github.com/NaaBTech/.github/actions/workflows/validate-docs.yml)
[![CodeQL](https://github.com/NaaBTech/.github/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/NaaBTech/.github/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/NaaBTech/.github/badge)](https://scorecard.dev/viewer/?uri=github.com/NaaBTech/.github)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/16953/badge)](https://www.bestpractices.dev/projects/16953)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

This repository holds the organization-wide resources for the [NaaB Tech](https://github.com/NaaBTech) GitHub organization:

- The **organization profile** shown on [github.com/NaaBTech](https://github.com/NaaBTech).
- **Default community health files** — contribution guidelines, code of conduct, security policy, support guidance, issue forms, discussion forms, a private vulnerability report form, and a pull request template that apply across the organization's repositories.
- The **repository layout** and conventions used for these files, so they stay consistent as the organization grows.

Nothing here is product code. It is documentation, configuration, and the maintenance tooling that validates them, kept so that every NaaB Tech repository starts from the same baseline.

---

## Contents

| File | Purpose |
| --- | --- |
| [`profile/README.md`](profile/README.md) | Organization profile. Rendered on the organization page on GitHub. |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Default contribution guidelines for all organization repositories. |
| [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) | Default code of conduct, based on the Contributor Covenant v2.1. |
| [`SECURITY.md`](SECURITY.md) | Default security policy and vulnerability disclosure process. |
| [`SUPPORT.md`](SUPPORT.md) | Default support guidance and channel routing. |
| [`PULL_REQUEST_TEMPLATE.md`](PULL_REQUEST_TEMPLATE.md) | Default pull request template. |
| [`REPOSITORY_ONBOARDING.md`](REPOSITORY_ONBOARDING.md) | Checklist for preparing and maintaining a repository. |
| [`LICENSE-POLICY.md`](LICENSE-POLICY.md) | Organization license policy: each repository's own LICENSE governs. |
| [`TRADEMARK.md`](TRADEMARK.md) | Trademark and logo-use rules for NaaB Tech names and logos. |
| [`.github/ISSUE_TEMPLATE/bug_report.yml`](.github/ISSUE_TEMPLATE/bug_report.yml) | Default issue form: bug report. |
| [`.github/ISSUE_TEMPLATE/feature_request.yml`](.github/ISSUE_TEMPLATE/feature_request.yml) | Default issue form: feature request. |
| [`.github/ISSUE_TEMPLATE/question.yml`](.github/ISSUE_TEMPLATE/question.yml) | Default issue form: question. |
| [`.github/ISSUE_TEMPLATE/config.yml`](.github/ISSUE_TEMPLATE/config.yml) | Default issue template chooser configuration. |
| [`.github/DISCUSSION_TEMPLATE/general.yml`](.github/DISCUSSION_TEMPLATE/general.yml) | Default discussion form: general conversation. |
| [`.github/DISCUSSION_TEMPLATE/ideas.yml`](.github/DISCUSSION_TEMPLATE/ideas.yml) | Default discussion form: ideas and proposals. |
| [`.github/DISCUSSION_TEMPLATE/q-a.yml`](.github/DISCUSSION_TEMPLATE/q-a.yml) | Default discussion form: questions and answers. |
| [`.github/DISCUSSION_TEMPLATE/show-and-tell.yml`](.github/DISCUSSION_TEMPLATE/show-and-tell.yml) | Default discussion form: community showcases. |
| [`.github/VULNERABILITY_REPORT.yml`](.github/VULNERABILITY_REPORT.yml) | Default private vulnerability report form. |
| [`.github/CODEOWNERS`](.github/CODEOWNERS) | Default code owner for this repository (@whoismh11); each repository carries its own copy. |
| [`schemas/README.md`](schemas/README.md) | Where the JSON Schemas come from, how they are licensed, and how to refresh them. |

---

## Repository Layout

```text
profile/
├── assets/
│   └── brand/
│       ├── naab-tech-logo-dark.svg        # Organization dark-theme logo (reserved trademark)
│       └── naab-tech-logo-light.svg       # Organization light-theme logo (reserved trademark)
└── README.md                              # Organization profile
.github/
├── CODEOWNERS                             # Default code owner (@whoismh11)
├── dependabot.yml                         # Dependency update schedules
├── DISCUSSION_TEMPLATE/
│   ├── general.yml                        # Discussion form: general conversation
│   ├── ideas.yml                          # Discussion form: ideas and proposals
│   ├── q-a.yml                            # Discussion form: questions and answers
│   └── show-and-tell.yml                  # Discussion form: community showcases
├── ISSUE_TEMPLATE/
│   ├── bug_report.yml                     # Default issue form: bug report
│   ├── feature_request.yml                # Default issue form: feature request
│   ├── question.yml                       # Default issue form: question
│   └── config.yml                         # Default issue template chooser
├── labeler.yml                            # PR auto-labeler configuration
├── release-drafter.yml                    # Release Drafter configuration
├── VULNERABILITY_REPORT.yml               # Default private vulnerability report form
└── workflows/
    ├── auto-merge.yml                     # Auto-merge workflow for Dependabot PRs
    ├── codeql.yml                         # CodeQL security analysis workflow
    ├── first-interaction.yml              # Contributor greeting workflow
    ├── labeler.yml                        # PR auto-labeling workflow
    ├── reusable-actionlint.yml            # Reusable GitHub Actions linting workflow
    ├── reusable-auto-merge.yml            # Reusable safe auto-merge workflow for bot PRs
    ├── reusable-gitleaks.yml              # Reusable secret scanning workflow
    ├── reusable-markdownlint.yml          # Reusable Markdown linting workflow
    ├── reusable-release-drafter.yml       # Reusable release notes drafting workflow
    ├── reusable-release-integrity.yml     # Reusable SHA256SUMS release workflow
    ├── reusable-trivy.yml                 # Reusable vulnerability scanning workflow
    ├── scorecard.yml                      # OpenSSF Scorecard supply-chain security
    ├── sync-labels.yml                    # Manual label synchronization workflow
    └── validate-docs.yml                  # Validation workflow for this repository
CODE_OF_CONDUCT.md                         # Default code of conduct
CONTRIBUTING.md                            # Default contribution guidelines
LICENSE                                    # License for this repository's own contents
LICENSE-POLICY.md                          # Organization license policy
TRADEMARK.md                               # Trademark and logo-use rules
PULL_REQUEST_TEMPLATE.md                   # Default pull request template
README.md                                  # This file
REPOSITORY_ONBOARDING.md                   # Repository setup and maintenance checklist
SECURITY.md                                # Default security policy
SUPPORT.md                                 # Default support guidance
schemas/
├── github-issue-forms.json                # Vendored JSON Schema for issue forms
├── github-issue-config.json               # Vendored JSON Schema for the chooser
├── github-vulnerability-report-form.json  # Derived schema for vulnerability forms
├── PROVENANCE.json                        # Where each schema came from, and when
├── README.md                              # Schema sources, licensing, and maintenance
└── third-party/
    ├── LICENSE-Apache-2.0.txt             # License text covering the vendored schemas
    └── NOTICE-SchemaStore.txt             # Upstream notice attribution
scripts/
├── validate_docs.py                       # File, form, link, and layout validation
├── test_validate_docs.py                  # Validator tests: negative cases and positive controls
├── test_auto_merge_policy.py              # Auto-merge policy tests for the reusable workflow
├── update_schemas.py                      # Refreshes the vendored schemas
└── sync_labels.py                         # Label synchronization tool
drafts/
├── LICENSE-REVIEW.md                      # A factual review of the license
├── ORGANIZATION-PROFILE-DRAFT.md          # A proposed organization profile
└── WEBSITE-LAUNCH-CHECKLIST.md            # What changes at the website launch
.codespellrc                               # codespell configuration
.editorconfig                              # Editor formatting defaults
ruff.toml                                  # ruff configuration
.gitleaks.toml                             # Secret scanning configuration
.pre-commit-config.yaml                    # pre-commit hook configuration
.gitattributes                             # Normalizes line endings to LF
.gitignore                                 # Ignores caches, dependencies, env files, and keys
.markdownlint.json                         # markdownlint configuration
.markdownlintignore                        # Paths excluded from markdownlint
.yamllint.yml                              # yamllint configuration
package.json                               # Node tooling declaration
package-lock.json                          # Pinned Node dependency tree
requirements-docs.txt                      # Pinned Python tooling
```

### Which files are inherited

Not every file in this repository applies to other organization repositories. There are four distinct groups:

| Group | Files | Applies to |
| --- | --- | --- |
| **Organization defaults** | `CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, `SECURITY.md`, `SUPPORT.md`, `PULL_REQUEST_TEMPLATE.md`, `.github/DISCUSSION_TEMPLATE/`, `.github/ISSUE_TEMPLATE/`, `.github/VULNERABILITY_REPORT.yml` | Every organization repository that does not define its own file of the same type |
| **Organization profile** | `profile/README.md` | The organization page on GitHub only |
| **This repository only** | `README.md`, `REPOSITORY_ONBOARDING.md`, `.github/workflows/`, `.github/dependabot.yml`, `.github/labeler.yml`, `.github/release-drafter.yml`, `schemas/`, `scripts/`, `drafts/`, and the tool configuration files | The `NaaBTech/.github` repository only |
| **Settings, not files** | Labels, private vulnerability reporting, branch protection, rulesets, code scanning, and Dependabot | Configured in GitHub, per repository or per organization |

`README.md` at the root of this repository is the readme for **this** repository. It is not a community health file and is not inherited by other repositories. `REPOSITORY_ONBOARDING.md` is a maintainer guide for this repository; GitHub has no mechanism for inheriting it.

The same applies to `.github/dependabot.yml`, `.github/labeler.yml`, and `.github/release-drafter.yml`: GitHub reads each of them only in the repository that contains it, so they configure this repository alone. In particular, nothing in this repository runs Release Drafter here — `.github/release-drafter.yml` is the configuration a consuming repository copies into its own `.github/` folder when it calls `reusable-release-drafter.yml` (see [REPOSITORY_ONBOARDING.md](REPOSITORY_ONBOARDING.md)). The `overrides` in `package.json` are exact pins, not ranges, so regenerating the lockfile cannot move `katex` or `minimatch` without a reviewed `package.json` change; note that `katex` is forced past `micromark-extension-math`'s declared `^0.16.0` range, so a `katex` security fix needs the override bumped by hand.

**Workflows are not organization defaults.** GitHub inherits community health files between repositories; it does not inherit workflow files. The `validate-docs.yml` workflow runs only in `NaaBTech/.github`. Shared reusable workflows (`reusable-actionlint.yml`, `reusable-auto-merge.yml`, `reusable-gitleaks.yml`, `reusable-markdownlint.yml`, `reusable-trivy.yml`, `reusable-release-drafter.yml`, and `reusable-release-integrity.yml`) must still be called explicitly by each consuming repository, and every project that needs CI defines its own workflows under `.github/workflows/` — see [REPOSITORY_ONBOARDING.md](REPOSITORY_ONBOARDING.md).

---

## How Organization Defaults Work

This repository is the organization's `.github` repository. GitHub serves the files here as **defaults** for the organization's repositories. That only works while this repository is **public**: GitHub serves default community health files from a public `.github` repository, so making it private would silently switch every default off.

The rules are:

1. A default applies only when the target repository does **not** define its own file of the same type. A repository's own file always wins.
2. If a repository defines any `.github/ISSUE_TEMPLATE` folder of its own — even one holding only a `config.yml` — **none** of the organization's default issue templates are used for that repository.
3. Files that can live in more than one location are resolved in this order: the repository's `.github` folder, then the repository root, then the repository's `docs` folder.
4. Defaults apply to the organization's repositories regardless of their visibility. One caveat: GitHub enforces form `validations: required: true` only in **public** repositories, so in a private or internal repository the required fields in these forms (including the code-of-conduct checkbox) are advisory rather than blocking.
5. **Defaults are not copied into the target repository.** They are served by GitHub when the page is requested. They do not appear in the target repository's Git history, in a clone, in a package, or in a download.

A repository may therefore replace any default here with something more specific, and that is an intended use — not a deviation. Individual repositories are expected to define stricter rules where their technology, audience, or release process requires it.

> **Location note.** GitHub resolves default discussion category forms, issue templates, and the vulnerability-report file from the `.github` folder *inside* this repository, which is why they live under [`.github/`](.github) rather than in the root. Root-level files here are the defaults for the remaining community health file types.

### What a default does not do

Defaults supply guidance and templates. They do not:

- Add configuration, code, or settings to a repository.
- Enable a repository setting, such as private vulnerability reporting, branch protection, or code scanning.
- Create labels in a repository. See [Label Requirements](#label-requirements).

---

## Label Requirements

The default issue forms apply labels automatically: `bug`, `enhancement`, and `question`. Default discussion forms also apply `enhancement` and `question` (`ideas.yml` and `q-a.yml`).

**GitHub applies a label only if a label with that name already exists in the destination repository.** A label created in this repository does not propagate to other repositories.

Two things are therefore required for automatic labeling to work:

1. **The label must exist in the destination repository** — and in this repository too, for the forms as they are used here. Label existence is a per-repository setting; the presence of the form files creates no labels anywhere.
2. **New repositories need the labels up front.** Organization owners can configure default labels under **Organization Settings → Repository → General → Repository labels**. Default labels are included in **newly created repositories only** — adding, editing, or deleting an organization default label does not add, edit, or delete that label in existing repositories.

Existing repositories in the organization therefore need `bug`, `enhancement`, and `question` created in them, or the forms will be submitted without a label.

The full standard label set that `scripts/sync_labels.py` creates is twelve labels: `bug`, `enhancement`, `question`, `documentation`, `security`, `dependencies`, `major`, `breaking-change`, `minor`, `good first issue`, `help wanted`, and `patch`. The forms need the first three; `.github/labeler.yml` needs `documentation`, `dependencies`, and `security`; and `.github/release-drafter.yml` categorizes by `enhancement`, `bug`, `security`, `documentation`, and `dependencies` (`VERSION` is the source of truth for the release version, not labels). A repository that creates only the three form labels gets a labeler that cannot apply its labels and release-draft categories that stay empty, so sync the whole set. That is a repository-level action, performed by a maintainer of each repository (or automated with `scripts/sync_labels.py` — running `.github/workflows/sync-labels.yml` requires the protected `labels-sync` environment with a `LABELS_SYNC_TOKEN` environment secret (fine-grained token: Issues: write plus Metadata: read, only on the target repositories; no fallback to the workflow token — a real run without the secret fails closed). Exact setup steps are in [`REPOSITORY_ONBOARDING.md`](REPOSITORY_ONBOARDING.md#sync-labels-setup-one-time)). The checklist in [`REPOSITORY_ONBOARDING.md`](REPOSITORY_ONBOARDING.md) covers it.

---

## Officially Published Channels

These are the channels NaaB Tech publishes on its GitHub organization profile. They are the only contact details that may be referenced in these files.

| Channel | Link |
| --- | --- |
| Website | [naabtech.ir](https://naabtech.ir) |
| Email (general) | [info@naabtech.ir](mailto:info@naabtech.ir) |
| Email (security) | [security@naabtech.ir](mailto:security@naabtech.ir) |
| GitHub Organization | [github.com/NaaBTech](https://github.com/NaaBTech) |
| LinkedIn | [company/naabtech](https://linkedin.com/company/naabtech) |
| X | [@naabtech](https://x.com/naabtech) |
| Telegram | [t.me/NaaBTech](https://t.me/NaaBTech) |
| Instagram | [@naabtech.ir](https://instagram.com/naabtech.ir) |

Three separate things are worth distinguishing:

- **Officially published** — the channel appears in NaaB Tech's GitHub organization profile. It is a sanctioned contact route.
- **Responding** — the URL currently returns a successful response. This is a transient technical condition and says nothing about whether the channel is maintained.
- **Actively maintained** — someone is actively posting to or answering on the channel. This cannot be inferred from a published URL, and is not claimed for any channel listed above.

A channel is listed here because it is officially published, not because it responded when this file was last edited. A temporary server error does not make an official channel invalid, and a channel that stops responding remains an official route until the organization owners say otherwise.

Anything not on this list must be confirmed with the organization owners before it is added to a document.

---

## License

**This repository is licensed under the Apache License, Version 2.0.** The license text is at [`LICENSE`](LICENSE).

GitHub does not use an organization's `.github` repository as the source of a default license for other projects, so each software project needs its own license. That is a separate matter from licensing the contents of *this* repository — its documentation, the Python scripts, and the vendored schemas.

- **The contents of this repository are licensed under Apache-2.0.** That covers the documentation, the Python scripts, the workflows, and the tool configuration, so that the organization defaults can be adopted and adapted in any repository, including proprietary ones. Two carve-outs apply: `CODE_OF_CONDUCT.md` is adapted from the Contributor Covenant v2.1 under CC BY 4.0 (with attribution in the file itself), and the brand logo SVGs under `profile/assets/brand/` are proprietary NaaB Tech marks (all rights reserved; unmodified display only — see [`TRADEMARK.md`](TRADEMARK.md)).
- **The vendored schemas are a separate matter and are already covered.** The two schemas taken from [SchemaStore](https://github.com/SchemaStore/schemastore) are redistributed under that repository's **Apache-2.0** license, with the license text at [`schemas/third-party/LICENSE-Apache-2.0.txt`](schemas/third-party/LICENSE-Apache-2.0.txt) and the upstream notice at [`schemas/third-party/NOTICE-SchemaStore.txt`](schemas/third-party/NOTICE-SchemaStore.txt). The modified schema carries a notice stating what was changed, and the derived schema is identified as a derived work. See [`schemas/README.md`](schemas/README.md) and `schemas/PROVENANCE.json`.
- **The upstream NOTICE is reproduced unchanged.** Apache-2.0 section 4(d) requires it to be redistributed as received, so it is never edited.

Copyright 2026 NaaB Tech. Changing this license requires the owners' approval and, where appropriate, legal review.

---

## Security Baseline

The organization defaults are scanned for committed secrets on every pull request, with [gitleaks](https://github.com/gitleaks/gitleaks) pinned to one version and its checksum verified. The configuration is in [`.gitleaks.toml`](.gitleaks.toml), which excludes only `.git` metadata: a path allowlist for `node_modules/`, virtual environments, or `.env*.local` would also exempt committed content under those paths. Every scan also passes `--ignore-gitleaks-allow`, so an inline suppression comment in the tree under review cannot silence its own finding; false positives belong in the reviewed `.gitleaksignore` of the base commit. No `.gitleaksignore` exists yet; creating one also means adding it to the layout tree above, or validation fails.

Three documents in [`drafts/`](drafts) record organization-level reviews and proposals. The organization profile proposal has been approved and published to `profile/README.md`; the remaining two do not change the security policy:

| Draft | Status and what it covers |
| --- | --- |
| [`drafts/ORGANIZATION-PROFILE-DRAFT.md`](drafts/ORGANIZATION-PROFILE-DRAFT.md) | Approved and adopted into `profile/README.md` |
| [`drafts/LICENSE-REVIEW.md`](drafts/LICENSE-REVIEW.md) | A factual review of the Apache-2.0 decision, and what still needs a qualified legal review |
| [`drafts/WEBSITE-LAUNCH-CHECKLIST.md`](drafts/WEBSITE-LAUNCH-CHECKLIST.md) | What has to change when the main website is published |

---

## Maintaining These Files

- **Single source of truth.** These defaults are edited here and nowhere else. Individual repositories are not expected to copy them.
- **Consistent terminology.** Use "NaaB Tech" for the company, "NaaB Tech organization" for the GitHub organization, and `naabtech.ir` for the website. "NaaB" is the short brand name, and it is the prefix a product carries: a product is introduced and published as `NaaB <Product>`. Write the brand in English only. Technical identifiers — package names, file names, and URLs — keep the `naabtech` spelling and are not renamed for style.
- **No fabricated information.** Never add contact addresses, customer names, certifications, partnerships, response-time commitments, funding details, or project statistics that have not been confirmed. Use only the channels in [Officially Published Channels](#officially-published-channels). Where a value is genuinely required but not yet available, use a clearly marked placeholder and track it as an open item.
- **No unapproved legal commitments.** Safe-harbor provisions, immunity, indemnification, response-time guarantees, and bug bounty terms are business and legal decisions. They require the organization owners' approval and, where appropriate, legal review before they are written into these files.
- **Repository-specific rules win.** A default must stay general enough to apply across different technologies. Anything that only makes sense for one repository belongs in that repository.
- **Change discipline.** Changes to these files follow the conventions in [`CONTRIBUTING.md`](CONTRIBUTING.md), including the branch naming and commit message conventions described there.
- **Validate before merging.** The `Validate documentation` workflow checks secret scanning (`gitleaks`), YAML syntax, GitHub Actions workflows (`actionlint`), spelling, the Python scripts, the GitHub form schemas, required file naming, internal links, Markdown formatting (`markdownlint`), and the layout tree in this file on every pull request. The validation itself reads only files in this repository, so a third-party website outage cannot fail a documentation change. Installing the tooling still needs access to the Python and npm package registries, so a registry outage can prevent the workflow from completing setup. Run the local subset of the same checks (Python 3.13 exactly — the hash closure in `requirements-docs.txt` is complete for 3.13 — and Node.js 22, the version CI uses, are required (package.json engines allow newer Node locally, but CI parity is 22); CI additionally runs the pinned `gitleaks` secret scans and `actionlint` — see [`validate-docs.yml`](.github/workflows/validate-docs.yml) — which are not reproduced below):

  ```bash
  python -m pip install --require-hashes --requirement requirements-docs.txt
  npm ci --ignore-scripts --no-fund --no-audit
  python scripts/validate_docs.py .
  python scripts/test_validate_docs.py
  python -m codespell_lib --check-hidden
  python -m ruff check scripts/
  python -m yamllint --strict --config-file .yamllint.yml .
  npx --no-install markdownlint --config .markdownlint.json "**/*.md"
  ```

  The Python dependencies are pinned in `requirements-docs.txt` and the Node dependency tree is pinned in `package-lock.json`, so a local run and the CI run use the same versions. The [pre-commit](.pre-commit-config.yaml) hooks run a smaller subset of these checks (whitespace, YAML/JSON syntax, spelling, `ruff`, and `yamllint`) on each commit after installing the `pre-commit` framework separately (`python -m pip install pre-commit==4.7.0` or `pipx install pre-commit==4.7.0`; it is deliberately not part of `requirements-docs.txt`, because every hook version is pinned by `rev` in `.pre-commit-config.yaml`; the framework pin itself is bumped by hand, as Dependabot does not see it) and running `pre-commit install`; passing hooks is not a substitute for the full local commands above or for CI.

---

## Reference

- [Creating a default community health file](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/creating-a-default-community-health-file)
- [Customizing your organization's profile](https://docs.github.com/en/organizations/collaborating-with-groups-in-organizations/customizing-your-organizations-profile)
- [Setting up your project for healthy contributions](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions)
- [Syntax for issue forms](https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-issue-forms)
- [Managing default labels for repositories in your organization](https://docs.github.com/en/organizations/managing-organization-settings/managing-default-labels-for-repositories-in-your-organization)
- [Configuring private vulnerability reporting for a repository](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository)
- [Contributor Covenant v2.1](https://www.contributor-covenant.org/version/2/1/code_of_conduct.html)
