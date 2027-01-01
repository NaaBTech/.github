# Repository Onboarding

A repeatable checklist for preparing a NaaB Tech GitHub repository, and for keeping it healthy afterwards.

**This is a checklist, not a record.** It describes what should be true for each repository. Nothing in it asserts that a setting is currently enabled anywhere. Confirm each item on the repository you are working on, and record the result there.

---

## How the Pieces Fit Together

Before starting, it helps to know which layer each decision belongs to. Getting this wrong is the usual cause of a setting that was configured once and then silently lost.

| Layer | Where it lives | Who changes it |
| --- | --- | --- |
| **Files in the repository** | Committed to the repository: `README.md`, `SECURITY.md`, `.github/ISSUE_TEMPLATE/`, `.github/workflows/`, `LICENSE`, and similar | Anyone with write access, through a pull request |
| **Repository settings** | The GitHub settings for that one repository: visibility, topics, branches, Actions permissions, security features | A maintainer or administrator of that repository |
| **Organization settings** | Organization Settings: default labels, default branch name, member permissions, security policies | An organization owner |
| **Organization defaults** | The `.github` repository: the community health files every repository inherits | Anyone with write access to `.github` |

A committed file is the durable choice — it travels with the repository and is reviewable. A settings toggle is per-repository and has to be repeated for each repository.

---

## 1. Basic Repository Setup

- [ ] **Name** — chosen to match the project, consistently across the repository, the README, and any package metadata. A product published by the organization carries the short brand name as its prefix, so it is named `NaaB <Product>`.
- [ ] **Description** — one sentence describing what the project is. No claims about scale, customers, or certification.
- [ ] **Visibility** — decided deliberately. Public for work that is meant to be open; private for internal or client work. A repository that has been public keeps its history publicly reachable.
- [ ] **README** — what the project is, how to install it, how to use it, and how to get help. A repository without a README has no entry point.
- [ ] **Default branch** — `main`, matching the rest of the organization.
- [ ] **Project documentation** — anything longer than the README lives in `docs/` or equivalent, with the README linking to it.
- [ ] **LICENSE** — every project needs its own license, chosen for that project. The organization provides **no** default license for projects: GitHub does not use the `.github` repository as the source of a default project license, so a project without one is unlicensed until this is added. The license on this repository covers its own contents only.
- [ ] **Topics** — set on the repository so it is discoverable.

---

## 2. Community Health

**Understand what is inherited.** Every repository in the organization inherits the community health files in the `.github` repository. A default is used only where the repository does not define its own file of that type, and a repository-level file always takes precedence. Nothing is copied into the repository — the defaults are served by GitHub.

- [ ] **Repository-specific policies** — added only where the project genuinely needs something different. Each override should be specific to the project, not a copy of the default.
- [ ] **Issue forms** — the organization provides Bug report, Feature request, and Question forms by default. A project that needs its own forms adds `.github/ISSUE_TEMPLATE/` to the repository, which replaces **all** the organization defaults for that repository.
- [ ] **Discussion forms** — where Discussions are enabled, the organization provides General, Ideas, Q&A, and Show and Tell forms by default, provided the discussion categories keep the slugs `general`, `ideas`, `q-a`, and `show-and-tell`; the forms do not create categories, and renaming a category silently disables its form. A repository's own `.github/DISCUSSION_TEMPLATE/` directory overrides the defaults for matching category slugs.
- [ ] **Labels** — the default issue and discussion forms apply `bug`, `enhancement`, and `question`. Those labels must exist in the repository, or the forms are submitted without a label. Organization default labels apply to **newly created repositories only**, so an existing repository needs them created manually or synchronized with [`scripts/sync_labels.py`](scripts/sync_labels.py), which creates the full twelve-label standard set (`bug`, `enhancement`, `question`, `documentation`, `security`, `dependencies`, `major`, `breaking-change`, `minor`, `good first issue`, `help wanted`, `patch`) that the forms and the labeler between them require. Labels belong to the repository, so a maintainer of that repository creates them.
- [ ] **Pull request template** — inherited by default. Add a repository-level one only if the project needs a different one.
- [ ] **Support and Code of Conduct** — inherited by default, and linked from the README.
- [ ] **Issue tracker** — enabled, with the forms above available in the template chooser.

---

## 3. Security

- [ ] **`SECURITY.md`** — inherited from the organization. Override it only if the project needs different instructions, and never remove the disclosure route in doing so.
- [ ] **Private vulnerability reporting** — enable it for **public repositories** in **Settings → Security and quality → Advanced Security → Private vulnerability reporting**. The feature is public-repository-only, is enabled per repository, and is **not** switched on by the presence of a `VULNERABILITY_REPORT.yml` file. Private and internal repositories need an agreed private route instead.
- [ ] **Vulnerability report form** — the organization default is inherited for public repositories with private reporting enabled. A project may add its own `.github/VULNERABILITY_REPORT.yml`.
- [ ] **Dependency security** — the dependency graph, Dependabot alerts, and Dependabot security updates. These are repository settings and are enabled per repository.
- [ ] **Secret protection** — secret scanning and push protection, where the plan supports them. Both are repository settings.
- [ ] **Secrets** — no credential is committed. A committed configuration file holds placeholders, and the real values live in a file that is ignored, such as `.env.local`. A value that was committed stays in the history, so it has to be rotated, not just removed.
- [ ] **Code scanning** — where supported and appropriate for the language in use. A default analysis setup is a reasonable starting point; CodeQL is not relevant to every project.
- [ ] **Security contact** — `security@naabtech.ir` is NaaB Tech's dedicated security contact address; reports use the subject line `Security report — <repository>`. Record the route in the repository's `SECURITY.md` if it differs.
- [ ] **Access** — the smallest team that can maintain the repository, and no stale accounts with write access.

### Organization-Level Security Configuration

The checklist above is repository by repository. Organization owners can instead manage security settings across repositories with **custom security configurations**, which is the right tool once there are several repositories to keep consistent.

A custom security configuration is a named set of enablement settings for GitHub's security products, including **private vulnerability reporting**, secret scanning and push protection, the dependency graph, Dependabot alerts, and code scanning.

To create one: **Organization Settings → Security → Advanced Security → Configurations → New configuration → Custom configuration**.

What it can do:

- **Configure private vulnerability reporting for selected eligible repositories.** A configuration includes a private vulnerability reporting setting, which can be enabled, disabled, or left as it is.
- **Apply a configuration to groups of existing repositories.** Open the configuration's **Repositories** tab, filter for the repositories in scope, and choose **Apply configuration**. This is how existing repositories are brought in — a default for new repositories does not do it for them.
- **Define a default for newly created repositories.** In the configuration's **Policy** section, **Use as default for newly created repositories** can be set to `Public`, `Private and internal`, or `All repositories`.
- **Enforce the configuration.** Setting **Enforce configuration** blocks repository owners from changing the features the configuration enables or disables. Features the configuration does not set are not enforced, and some situations can break enforcement.

Two limitations to keep in mind:

- **A default for newly created repositories does not backfill existing repositories.** The default is only applied automatically to repositories created in the organization afterwards. A repository transferred into the organization still needs a configuration applied manually. Existing repositories must be covered by applying the configuration to them explicitly.
- **Private vulnerability reporting does not become available for private or internal repositories through this mechanism.** It remains a public-repository feature. Private and internal repositories still need an agreed private reporting route, such as the organization's dedicated security address, `security@naabtech.ir`.

After applying a configuration, **verify it**. Each repository's configuration status reflects the result of the operation — `attached`, `attaching`, or `failed` — so check the repositories you intended to cover rather than assuming the change landed.

> **Not enabled.** NaaB Tech has not created an organization-level security configuration. Every setting described above is an option that an organization owner can configure, not something that is currently in place.

Reference: [Creating a custom security configuration](https://docs.github.com/en/code-security/how-tos/secure-at-scale/configure-organization-security/establish-complete-coverage/create-custom-configuration) and [Applying a configuration to repositories](https://docs.github.com/en/code-security/how-tos/secure-at-scale/configure-organization-security/establish-complete-coverage/apply-custom-configuration).

---

## 4. Development Workflow

- [ ] **Branch protection or rulesets** — on the default branch, requiring review before merge, and blocking force pushes and branch deletion. Rulesets are preferred where available because they can be configured at the organization level. Both features depend on the plan: on GitHub Free they cover public repositories only, so a private repository needs a plan that includes it.
- [ ] **Review requirements** — a second approval for changes that touch authentication, authorization, cryptography, or deployment configuration. A required review needs at least two people who can approve, so it is only worth turning on once a second reviewer exists; until then it would block every merge.
- [ ] **Continuous integration** — a workflow under `.github/workflows/` that builds and tests the project on every pull request.
- [ ] **Automated tests** — the test suite runs in CI, and a failing test fails the build.
- [ ] **Dependabot** — the repository has its own `.github/dependabot.yml` (Dependabot configuration is not inherited from the organization defaults) with a weekly schedule, and Dependabot alerts are enabled in the repository settings.
- [ ] **Release and versioning** — `VERSION` at the repository root is the source of truth for the release version and tag (`v<VERSION>`). Package/plugin metadata and the changelog's latest release heading must match it. Release Drafter only drafts release notes; it must not resolve the version from labels, and the draft name/tag are set from `VERSION` before publishing.

> A workflow file belongs to the repository that contains it. The `.github` repository holds `validate-docs.yml`, which validates the organization's default files and runs only here. It is not inherited by other repositories — see [Community Health Files Are Not Inherited as Workflows](#community-health-files-are-not-inherited-as-workflows).

### Community Health Files Are Not Inherited as Workflows

The organization's `.github` repository provides **community health defaults**: contribution guidelines, the code of conduct, the security policy, support guidance, issue forms, and the pull request template. GitHub serves those to every repository in the organization that does not define its own.

**GitHub Actions workflow files are not inherited this way.** A workflow file in `.github/workflows/` runs only in the repository that contains it. The `validate-docs.yml` workflow in this repository runs only in `NaaBTech/.github` — it does not run in any other NaaB Tech repository, and it is not an organization-wide default.

Every project that needs continuous integration therefore needs its own workflow file in its own `.github/workflows/` directory. A project with no workflow file has no CI, regardless of what this repository contains.

### Sharing One Workflow Across Repositories

If the same checks are needed in several repositories, the workflow has to be made **reusable**, and each repository has to call it explicitly.

1. A reusable workflow must explicitly declare the `workflow_call` trigger:

   ```yaml
   on:
     workflow_call:
   ```

2. Each consuming repository adds its own caller workflow that calls it by path and reference. Using a hypothetical example — `example-org/example-repo` is not a NaaB Tech repository, and no such reusable workflow exists today:

   ```yaml
   jobs:
     validate-docs:
       uses: example-org/example-repo/.github/workflows/validate-docs.yml@<full-commit-sha> # vX.Y.Z
   ```

   A reusable workflow is called from a **job**, not from a step, and the reference is `owner/repository/.github/workflows/file.yml@ref`. Pin the reference to a **full commit SHA** with a `# vX.Y.Z` comment, never to a moving branch such as `@main`: a caller copied from a branch reference silently picks up unreviewed changes. Reusable workflows must sit directly in a repository's `.github/workflows/` directory — subdirectories of that directory are not supported.

3. **A consuming repository must call the workflow explicitly.** Nothing runs automatically. A repository that does not contain the caller workflow gets no checks.

4. **The documentation validator in this repository is not a reusable workflow.** `validate-docs.yml` does not declare `on: workflow_call`, so it cannot be called from another repository, and it is not offered as a shared workflow.

   Making it reusable would take more than adding the trigger. It validates this repository's own files — the vendored schemas, the default forms, and the organization-specific label, naming, and link rules — and it assumes those paths exist. Turning it into a reusable workflow would mean deciding what it should validate in a calling repository, what inputs it accepts, and how it reports results back. That is a deliberate adaptation, not a one-line change, and it has not been done. (The repository does provide [`.github/workflows/reusable-auto-merge.yml`](.github/workflows/reusable-auto-merge.yml) for verified bot auto-merge, [`.github/workflows/reusable-gitleaks.yml`](.github/workflows/reusable-gitleaks.yml) for secret scanning, [`.github/workflows/reusable-trivy.yml`](.github/workflows/reusable-trivy.yml) for vulnerability scanning, [`.github/workflows/reusable-actionlint.yml`](.github/workflows/reusable-actionlint.yml) for workflow linting, [`.github/workflows/reusable-markdownlint.yml`](.github/workflows/reusable-markdownlint.yml) for Markdown linting, [`.github/workflows/reusable-release-drafter.yml`](.github/workflows/reusable-release-drafter.yml) for draft release notes, and [`.github/workflows/reusable-release-integrity.yml`](.github/workflows/reusable-release-integrity.yml) for `SHA256SUMS` release manifests as reusable workflows that other organization repositories can invoke.)

   A calling job must grant every permission the reusable workflow needs — GitHub never widens a caller's grant, and a workflow called with less than it declares fails with a 403 instead of a clear message. For the reusable workflows in this repository those grants are:

   | Reusable workflow | Caller job permissions | Caller secrets |
   | --- | --- | --- |
   | `reusable-auto-merge.yml` | `contents: write`, `pull-requests: write`, `checks: read` | `AUTO_MERGE_TOKEN` (optional; define it in each caller repository that wants post-merge workflows to trigger) |
   | `reusable-gitleaks.yml` | `contents: read` | none |
   | `reusable-trivy.yml` | `contents: read` | none (registry credentials, if the caller scans a private image, are the caller's own step) |
   | `reusable-actionlint.yml` | `contents: read` | none |
   | `reusable-markdownlint.yml` | `contents: read` | none |
   | `reusable-release-drafter.yml` | `contents: write`, `pull-requests: read` | none (`GITHUB_TOKEN` is supplied by Actions) |
   | `reusable-release-integrity.yml` | `contents: write`, `actions: read` | none (`GITHUB_TOKEN` is supplied by Actions) |

   The `reusable-auto-merge.yml` policy is the safest maximal one: a Dependabot pull request merges only when every dependency in it is a patch or minor update, no minor update crosses from a 0.x version (semver promises no compatibility before 1.0), a `github-actions` update is pinned to a full commit SHA in the pull request diff (a movable tag never auto-merges), the Dependabot metadata is complete and consistent (missing or unverifiable metadata fails closed), and every check named in `required-checks` is present and successful with no other check or commit status pending or failed. Major updates and 0.x minors always wait for a maintainer. Naming the required checks is mandatory: leaving `required-checks` empty fails closed, because the generic gate alone could merge on the first trivial success before the real checks are even created; the earlier `allow-no-required-checks` and `allow-native-auto-merge` opt-ins are deprecated and ignored. GitHub native auto-merge is never queued — it would merge under branch-protection rules alone, immediately when no required status checks are configured — and any native queue already on a bot pull request is revoked and the revocation verified, so a stale queue from an earlier head or a manual click cannot merge. That revocation only happens if the caller actually calls the reusable workflow on the events where a maintainer changes the pull request — `opened`, `synchronize`, `reopened`, `ready_for_review`, `converted_to_draft`, and `edited` — and does not gate the caller job on the bot actor, the author, or the draft state; the reusable workflow's jobs apply those gates internally. Without `AUTO_MERGE_TOKEN`, merges fall back to `GITHUB_TOKEN`, whose events do not trigger further workflows, so post-merge runs on the default branch then happen only on the next human push or schedule; define a fine-grained token in the caller repository if that matters. Name required checks exactly as GitHub reports them, including the caller-job prefix for reusable workflows (`gitleaks / Gitleaks scan`); only github-actions checks can satisfy them, and a check name containing a comma (multi-dimension matrix jobs) must use the one-name-per-line block form of `required-checks`, since the comma-separated form cannot express it. If an auto-merge run times out or aborts, a maintainer rerun cannot recover it — the merge job requires the Dependabot actor — so comment `@dependabot rebase` on the pull request to start a fresh run.

   Trigger contract for the scanning and linting reusables: call `reusable-trivy.yml`, `reusable-actionlint.yml`, and `reusable-markdownlint.yml` from `pull_request`, `push`, `schedule`, or `workflow_dispatch` — never `pull_request_target`, under which a plain checkout is the base branch and the check would report a false green for the pull request's own code; those three fail the job if called that way. `reusable-gitleaks.yml` is the exception: it explicitly supports `pull_request_target`, scanning the pull request's commit range with the base branch's configuration. Conversely, `reusable-auto-merge.yml` must be called from `pull_request_target` (with the event types listed above) and fails the run from any other event; the caller should also set per-pull-request `concurrency` with `cancel-in-progress: true`, as this repository's `auto-merge.yml` does, so a new push supersedes a polling run for the old head. `reusable-trivy.yml` is advisory by default (`exit-code: '0'` reports findings without failing); pass `exit-code: '1'` to gate on them. `reusable-release-drafter.yml` reads its configuration from the caller repository, so a consuming repository copies `.github/release-drafter.yml` from this repository into its own `.github/` folder (adjusting the categories to its labels) and calls the reusable workflow from a `push` to its default branch; nothing runs Release Drafter in this repository itself.

5. **If the shared workflow lives in a private repository**, grant access to the repositories that will use it: in the private repository, go to **Settings → Actions → General**, and in the **Access** section select **Accessible from repositories in the 'NaaBTech' organization**.

   Be aware of the trade-off: making a private repository accessible to Actions workflows in other repositories means outside collaborators on those repositories can indirectly access the private repository, and can view the logs of workflow runs that use it. Share a workflow from a private repository only when that is acceptable.

Reference: [Sharing actions and workflows with your organization](https://docs.github.com/en/actions/how-tos/reuse-automations/share-with-your-organization) and [Reuse workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows).

---

## 5. Maintenance

- [ ] **Dependencies** — kept current; automated update PRs reviewed rather than merged blindly.
- [ ] **Documentation** — accurate and current. Stale documentation is a defect, and correcting it is a welcome contribution.
- [ ] **Repository access** — reviewed periodically, and former collaborators removed when they leave.
- [ ] **Archive rather than delete** — a project that is no longer maintained is archived with a short note in its README explaining why, rather than deleted.
- [ ] **Security settings** — reviewed periodically: branch protection, private vulnerability reporting, secret scanning, and the security contact route.
- [ ] **Community health files** — if the repository has its own copies, reviewed for drift against the organization defaults.

---

## The proposals and records in drafts

Three documents in `drafts/` track organization-level decisions, listed in the [repository README](README.md#security-baseline). The organization profile proposal has been approved and published to `profile/README.md`; the license review and the website launch checklist remain waiting for owner action. A responsible-testing and safe-harbor draft is prepared as well and is held with the security review, because a draft that grants no permission has no value in public and could be read as a permission the organization never gave. It is deliberately not in `drafts/` or anywhere else in this public repository; ask the owners where it is tracked.

---

## Sync labels setup (one-time)

`.github/workflows/sync-labels.yml` runs only from `main`, only against
`NaaBTech/*` repositories, and only inside the protected `labels-sync`
environment. It never falls back to the workflow `GITHUB_TOKEN`: a real
(non-dry-run) run without the environment secret fails closed. Set it up
once, in this order:

1. **Create the fine-grained token** (GitHub → Settings → Developer
   settings → Personal access tokens → Fine-grained tokens): resource
   owner `NaaBTech`, repository access **Only select repositories** =
   exactly the repositories whose labels will be synced, repository
   permissions **Issues: Read and write** and **Metadata: Read-only**
   (Metadata is mandatory), nothing else, and the shortest expiry you
   will actually rotate (90 days recommended; calendar the rotation).
2. **Create the environment** in `NaaBTech/.github` (Settings →
   Environments → New environment): name exactly `labels-sync`. Add
   **Required reviewers** (yourself) and set **Deployment branches** to
   selected branches → `main` only.
3. **Add the environment secret** in that environment (not a repository
   or organization secret): name exactly `LABELS_SYNC_TOKEN`, value = the
   token from step 1. Environment secrets are only exposed to jobs that
   declare `environment: labels-sync` after protection rules pass.
4. **Verify**: Actions → Sync standard labels → Run workflow from `main`,
   target `NaaBTech/.github`, dry run first (preview only, no API calls),
   then a real run and approve the environment deployment when prompted.
5. **Rotate** before expiry: create the replacement token with the same
   scope, update the `LABELS_SYNC_TOKEN` environment secret, run one real
   sync, then revoke the old token.

## Verifying the Result

After onboarding, confirm on the repository itself:

1. The repository's **About** panel shows the description, website, and topics.
2. Opening a new issue shows the expected templates in the chooser.
3. Submitting a test issue applies the `bug`, `enhancement`, or `question` label, and opening a new discussion in each category shows the expected form and applies its label where the form defines one.
4. The **Security** tab shows the security policy, and **Report a vulnerability** is present for a public repository where private reporting was enabled.
5. The repository's README links to the contributing, code of conduct, and support documents.
6. The default branch is protected, and a test pull request triggers the CI workflow.
