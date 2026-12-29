#!/usr/bin/env python3
"""Validate the NaaB Tech organization default files.

The checks read only files inside this repository. Nothing is downloaded and no
external URL is fetched, so validation does not depend on the availability of
any third-party service. (The CI job that runs this script still needs access
to the Python and npm package registries to install its tooling.)

Three severities are reported:

- **error** - a problem that must be fixed. Any error makes the run fail.
- **warning** - something worth a maintainer's attention that does not
  necessarily block a change. Warnings are reported but do not fail the run.
- **info** - contextual output, such as the summary of what was checked.

Usage:
    python scripts/validate_docs.py [repository_root]

Exit code is 0 when no errors were found, 1 otherwise.
"""

import hashlib
import html
import json
import os
import re
import sys
import unicodedata
import urllib.parse

try:
    import yaml
except ImportError as exc:  # pragma: no cover
    sys.stderr.write("PyYAML is required: pip install -r requirements-docs.txt\n")
    raise SystemExit(2) from exc

try:
    from jsonschema import Draft7Validator
    from jsonschema.validators import validator_for
except ImportError as exc:  # pragma: no cover
    sys.stderr.write("jsonschema is required: pip install -r requirements-docs.txt\n")
    raise SystemExit(2) from exc

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Status codes returned by resolve_repository_path.
PATH_OK = "ok"
PATH_MISSING = "missing"
PATH_BROKEN_LINK = "broken link"
PATH_OUTSIDE = "outside the repository"

# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------


KNOWN_SCHEMA_DIALECTS = {
    "http://json-schema.org/draft-04/schema#",
    "http://json-schema.org/draft-06/schema#",
    "http://json-schema.org/draft-07/schema#",
    "https://json-schema.org/draft/2019-09/schema",
    "https://json-schema.org/draft/2020-12/schema",
}


def schema_validator(schema):
    """Return the validator class for a schema's declared JSON Schema dialect.

    Falls back to Draft 7 when the schema does not declare a dialect. An
    unknown dialect fails closed: silently downgrading it would ignore
    keywords the validator does not understand and accept anything.
    """
    if isinstance(schema, dict):
        dialect = schema.get("$schema")
        if dialect is not None and dialect not in KNOWN_SCHEMA_DIALECTS:
            raise ValueError(f"unknown JSON Schema dialect {dialect!r}")
    try:
        return validator_for(schema)
    except Exception:  # noqa: BLE001 - validator_for raises on odd $schema values
        return Draft7Validator


def external_ref_errors(schema):
    """Report $ref values that would resolve outside the schema document.

    The vendored schemas must be self-contained: a file:// or https://
    $ref would make validation read a local file or fetch a URL, which
    the module docstring promises never happens. Only fragment refs
    ('#...') are allowed. The walk is iterative and cycle-safe.
    """
    errors = []
    seen = set()
    stack = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if id(node) in seen:
                continue
            seen.add(id(node))
            ref = node.get("$ref")
            if isinstance(ref, str) and not ref.startswith("#"):
                errors.append(
                    f"schema $ref {ref!r} resolves outside the schema "
                    "document; vendored schemas must be self-contained"
                )
            stack.extend(node.values())
        elif isinstance(node, list):
            if id(node) in seen:
                continue
            seen.add(id(node))
            stack.extend(node)
    return errors


def _broken_symlink_component(path):
    """True when a component of the path is a symbolic link whose target is missing."""
    current = os.path.dirname(path)
    while current:
        if os.path.islink(current) and not os.path.exists(current):
            return True
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return False


def resolve_repository_path(root, relative):
    """Resolve a repository-relative path safely.

    The whole candidate path is canonicalized, so a symbolic link in *any*
    parent component is resolved as well. A path whose canonical destination
    lies outside the canonical repository root is rejected, and is never
    opened or enumerated.

    Returns (status, resolved_path). The status is one of PATH_OK,
    PATH_MISSING, PATH_BROKEN_LINK or PATH_OUTSIDE. ``resolved_path`` is
    only meaningful when the status is PATH_OK.
    """
    if relative is None:
        return PATH_MISSING, None
    try:
        canonical_root = os.path.realpath(root)
        candidate = os.path.join(canonical_root, relative.replace("/", os.sep))
        resolved = os.path.realpath(candidate)
    except (OSError, ValueError):
        return PATH_MISSING, None
    if not _is_within(canonical_root, resolved):
        return PATH_OUTSIDE, None
    if not os.path.lexists(candidate):
        if _broken_symlink_component(candidate):
            return PATH_BROKEN_LINK, None
        return PATH_MISSING, None
    if not os.path.exists(resolved):
        # The path exists as a symbolic link, but its target does not.
        return PATH_BROKEN_LINK, None
    return PATH_OK, resolved


def load_schema(root, relative):
    """Load a vendored schema and verify that it is a valid JSON Schema.

    The schema path is resolved through the repository containment check
    first, so a schema whose file, or whose parent directory, is a symbolic
    link pointing outside the repository is never read.

    Parsing a JSON document successfully does not mean the document is a
    valid schema, so the schema is also checked against its own declared
    meta-schema.
    """
    status, resolved = resolve_repository_path(root, relative)
    if status == PATH_MISSING:
        raise SystemExit(
            f"missing schema {relative} in {root}. "
            "Run scripts/update_schemas.py to vendor it."
        )
    if status != PATH_OK:
        raise SystemExit(f"schema {relative} cannot be used: it is {status}")
    if not os.path.isfile(resolved):
        raise SystemExit(f"schema {relative} cannot be used: it is not a regular file")
    def reject_duplicate_keys(pairs):
        mapping = {}
        for key, value in pairs:
            if key in mapping:
                raise ValueError(f"duplicate key {key!r}")
            mapping[key] = value
        return mapping

    def reject_constant(value):
        raise ValueError(f"non-JSON constant {value!r}")

    try:
        # utf-8-sig also tolerates a byte-order mark, which some editors add.
        with open(resolved, encoding="utf-8-sig") as handle:
            schema = json.load(
                handle,
                object_pairs_hook=reject_duplicate_keys,
                parse_constant=reject_constant,
            )
    except (OSError, UnicodeDecodeError, RecursionError, ValueError) as exc:
        raise SystemExit(f"schema {relative} could not be read as JSON: {exc}") from exc
    ref_errors = external_ref_errors(schema)
    if ref_errors:
        raise SystemExit(f"schema {relative}: " + "; ".join(ref_errors))
    try:
        schema_validator(schema).check_schema(schema)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"{relative} is not a valid JSON Schema: {exc}") from exc
    return schema


def provenance_errors(root):
    """Verify the vendored files against schemas/PROVENANCE.json.

    The provenance record is only an integrity guarantee if something
    checks it: a schema edited without a refresh (or a refresh whose
    provenance was not committed with it) must fail validation, not pass
    silently until someone re-runs the manual snippet in schemas/README.md.
    A missing record is reported by the required-files check, so this
    check only runs when the record exists.
    """
    status, resolved = resolve_repository_path(root, "schemas/PROVENANCE.json")
    if status == PATH_MISSING:
        return []
    if status != PATH_OK or not os.path.isfile(resolved):
        return [f"schemas/PROVENANCE.json: cannot be used: it is {status}"]
    def reject_duplicate_keys(pairs):
        mapping = {}
        for key, value in pairs:
            if key in mapping:
                raise ValueError(f"duplicate key {key!r}")
            mapping[key] = value
        return mapping

    try:
        with open(resolved, encoding="utf-8-sig") as handle:
            provenance = json.load(handle, object_pairs_hook=reject_duplicate_keys)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError,
            ValueError) as exc:
        return [f"schemas/PROVENANCE.json: could not be read as JSON: {exc}"]
    if not isinstance(provenance, dict):
        return ["schemas/PROVENANCE.json: the document must be a mapping"]
    # The expected entry sets are fixed: deleting an entry must not
    # silently exempt a vendored file from its hash check.
    expected = {
        "schemas": {
            "github-issue-forms.json",
            "github-issue-config.json",
            "github-vulnerability-report-form.json",
        },
        "third_party": {
            "third-party/LICENSE-Apache-2.0.txt",
            "third-party/NOTICE-SchemaStore.txt",
        },
    }
    errors = []
    # Pin the provenance metadata itself, not only the hashes: rewriting
    # the recorded source to another origin must fail, not pass because
    # the (also rewritten) hash still matches the file.
    expected_top = {
        "source": "https://www.schemastore.org/",
        "upstream_repository": "https://github.com/SchemaStore/schemastore",
        "upstream_license": "Apache-2.0",
    }
    allowed_top = set(expected_top) | {
        "retrieved_utc", "upstream_license_note", "modification_notice",
        "schemas", "third_party",
    }
    if set(provenance) - allowed_top:
        errors.append(
            "schemas/PROVENANCE.json: unexpected top-level keys "
            f"{sorted(set(provenance) - allowed_top)}"
        )
    for meta_key, meta_value in expected_top.items():
        if provenance.get(meta_key) != meta_value:
            errors.append(
                f"schemas/PROVENANCE.json: {meta_key}="
                f"{provenance.get(meta_key)!r}, expected {meta_value!r}; "
                "provenance metadata is pinned"
            )
    expected_meta = {
        ("schemas", "github-issue-forms.json"): {
            "upstream_url": "https://www.schemastore.org/github-issue-forms.json",
            "upstream_repository_path": "src/schemas/json/github-issue-forms.json",
            "patched": True,
            "derived": False,
        },
        ("schemas", "github-issue-config.json"): {
            "upstream_url": "https://www.schemastore.org/github-issue-config.json",
            "upstream_repository_path": "src/schemas/json/github-issue-config.json",
            "patched": False,
            "derived": False,
        },
        ("schemas", "github-vulnerability-report-form.json"): {
            "derived_from": "github-issue-forms.json",
            "patched": False,
            "derived": True,
        },
        ("third_party", "third-party/LICENSE-Apache-2.0.txt"): {
            "upstream_url": (
                "https://raw.githubusercontent.com/SchemaStore/schemastore/"
                "master/LICENSE"
            ),
        },
        ("third_party", "third-party/NOTICE-SchemaStore.txt"): {
            "upstream_url": (
                "https://raw.githubusercontent.com/SchemaStore/schemastore/"
                "master/NOTICE"
            ),
        },
    }
    for section in ("schemas", "third_party"):
        entries = provenance.get(section)
        if not isinstance(entries, dict) or not entries:
            errors.append(
                f"schemas/PROVENANCE.json: '{section}' must be a non-empty mapping"
            )
            continue
        for missing in sorted(expected[section] - set(entries)):
            errors.append(
                f"schemas/PROVENANCE.json: '{section}' does not record "
                f"{missing}; every vendored file must be recorded"
            )
        for extra in sorted(set(entries) - expected[section]):
            errors.append(
                f"schemas/PROVENANCE.json: '{section}' records unexpected "
                f"entry {extra!r}"
            )
        for name, meta in sorted(entries.items()):
            relative = f"schemas/{name}"
            if not re.fullmatch(r"(third-party/)?[A-Za-z0-9._-]+", name) or ".." in name:
                errors.append(
                    f"schemas/PROVENANCE.json: {section}/{name} is not a "
                    "plain vendored filename"
                )
                continue
            if not isinstance(meta, dict) or not isinstance(
                meta.get("vendored_sha256"), str
            ) or not re.fullmatch(r"[0-9a-f]{64}", meta["vendored_sha256"]):
                errors.append(
                    f"schemas/PROVENANCE.json: {section}/{name} has no "
                    "vendored_sha256 to verify against"
                )
                continue
            for meta_key, meta_value in expected_meta.get((section, name), {}).items():
                if meta.get(meta_key) != meta_value:
                    errors.append(
                        f"schemas/PROVENANCE.json: {section}/{name} records "
                        f"{meta_key}={meta.get(meta_key)!r}, expected "
                        f"{meta_value!r}; provenance metadata is pinned"
                    )
            file_status, file_resolved = resolve_repository_path(root, relative)
            if file_status != PATH_OK or not os.path.isfile(file_resolved):
                errors.append(
                    f"{relative}: recorded in schemas/PROVENANCE.json but "
                    f"the file is {file_status}"
                )
                continue
            try:
                hasher = hashlib.sha256()
                with open(file_resolved, "rb") as handle:
                    for chunk in iter(lambda: handle.read(65536), b""):
                        hasher.update(chunk)
                digest = hasher.hexdigest()
            except OSError as exc:
                errors.append(f"{relative}: could not be read: {exc}")
                continue
            if digest != meta["vendored_sha256"]:
                errors.append(
                    f"{relative}: SHA-256 {digest} does not match the "
                    f"vendored_sha256 {meta['vendored_sha256']} recorded in "
                    "schemas/PROVENANCE.json; refresh the schemas with "
                    "scripts/update_schemas.py or revert the edit"
                )
    return errors


def load_schemas(root):
    """Load the vendored schemas that belong to a repository root.

    The schemas are read from the repository being validated, not from the
    directory this script happens to live in, so that validating a different
    checkout uses that checkout's schemas.
    """
    return {
        "issue_form": load_schema(root, "schemas/github-issue-forms.json"),
        "vulnerability_form": load_schema(root, "schemas/github-vulnerability-report-form.json"),
        "issue_config": load_schema(root, "schemas/github-issue-config.json"),
    }


# --------------------------------------------------------------------------
# Expectations
# --------------------------------------------------------------------------

# Files that must exist, and the GitHub-recognized role each one plays.
REQUIRED_FILES = {
    "README.md": "repository readme",
    "profile/README.md": "organization profile readme",
    "CONTRIBUTING.md": "contribution guidelines",
    "CODE_OF_CONDUCT.md": "code of conduct",
    "LICENSE": "repository license",
    "SECURITY.md": "security policy",
    "SUPPORT.md": "support guidance",
    "PULL_REQUEST_TEMPLATE.md": "pull request template",
    "REPOSITORY_ONBOARDING.md": "repository onboarding checklist",
    ".github/ISSUE_TEMPLATE/bug_report.yml": "issue form: bug report",
    ".github/ISSUE_TEMPLATE/feature_request.yml": "issue form: feature request",
    ".github/ISSUE_TEMPLATE/question.yml": "issue form: question",
    ".github/ISSUE_TEMPLATE/config.yml": "issue template chooser",
    ".github/DISCUSSION_TEMPLATE/general.yml": "discussion form: general",
    ".github/DISCUSSION_TEMPLATE/ideas.yml": "discussion form: ideas",
    ".github/DISCUSSION_TEMPLATE/q-a.yml": "discussion form: q&a",
    ".github/DISCUSSION_TEMPLATE/show-and-tell.yml": "discussion form: show and tell",
    ".github/VULNERABILITY_REPORT.yml": "vulnerability report form",
}

# Tooling this repository needs for its own validation to be reproducible.
# These are not organization defaults; they are required for the checks in
# this script and in the CI workflow to run at all.
REQUIRED_TOOLING_FILES = {
    ".gitattributes": "line-ending normalization",
    ".gitignore": "ignored build artifacts",
    ".markdownlint.json": "markdownlint configuration",
    ".markdownlintignore": "markdownlint exclusions",
    ".yamllint.yml": "yamllint configuration",
    ".codespellrc": "codespell configuration",
    ".editorconfig": "editor formatting defaults",
    ".gitleaks.toml": "secret scanning configuration",
    ".pre-commit-config.yaml": "pre-commit hook configuration",
    "ruff.toml": "ruff configuration",
    "package.json": "Node tooling declaration",
    "package-lock.json": "pinned Node dependency tree",
    "requirements-docs.txt": "pinned Python tooling",
    "schemas/github-issue-forms.json": "vendored issue form schema",
    "schemas/github-issue-config.json": "vendored chooser schema",
    "schemas/github-vulnerability-report-form.json": "derived vulnerability form schema",
    "schemas/PROVENANCE.json": "schema provenance record",
    "schemas/third-party/LICENSE-Apache-2.0.txt": (
        "Apache-2.0 license text for the vendored schemas"
    ),
    "schemas/third-party/NOTICE-SchemaStore.txt": (
        "upstream NOTICE attribution for the vendored schemas"
    ),
    "scripts/validate_docs.py": "documentation validator",
    "scripts/test_validate_docs.py": "validator tests",
    "scripts/update_schemas.py": "schema refresh tool",
    "scripts/sync_labels.py": "label synchronization tool",
}

# The GitHub form files. Only these are checked for keys that YAML parses as
# booleans: a workflow's `on:` key is parsed the same way but is legitimate.
FORM_FILES = (
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/ISSUE_TEMPLATE/question.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/VULNERABILITY_REPORT.yml",
)

# Labels the default issue forms apply. They must also exist in every
# repository that uses the forms -- see REPOSITORY_ONBOARDING.md.
EXPECTED_LABELS = {"bug", "enhancement", "question"}

# Key names that YAML 1.1 readers parse as booleans. GitHub rejects these as
# form keys, either as a boolean or as the corresponding string.
BOOLEAN_KEY_NAMES = {
    "y", "Y", "yes", "Yes", "YES", "n", "N", "no", "No", "NO",
    "true", "True", "TRUE", "false", "False", "FALSE",
    "on", "On", "ON", "off", "Off", "OFF",
}

# Option values that YAML 1.1 readers parse as booleans.
BOOLEAN_LIKE = {"y", "n", "yes", "no", "true", "false", "on", "off"}

# Element types that accept user input in an issue or discussion form. A
# `markdown` element is display-only; any other unknown type is rejected by
# the schema and must not count as the required input field either.
INPUT_TYPES = {"checkboxes", "dropdown", "input", "textarea", "upload"}

ID_PATTERN = re.compile(r"[A-Za-z0-9_-]+")

# Inline Markdown links are extracted by _inline_link_targets() below: a
# scanner rather than a pattern, because link text may nest brackets and a
# target may contain balanced parentheses.

# Reference-style link definitions: [label]: target, optionally with the
# destination on the following line (CommonMark allows both, including
# inside blockquotes). Footnote definitions ([^1]: ...) are not links, so a
# label starting with '^' is excluded. Group 1 is the label, group 2 the
# target; extract_link_targets keeps only the first definition per label.
REFERENCE_LINK_PATTERN = re.compile(
    r"^[ \t]{0,3}(?:>[ \t]{0,3})*\[(?!\^)((?:[^\]\\]|\\.)+)\]:"
    r"(?:[ \t]*(?:\n[ \t]*)?)(<[^>]*>|\S+)",
    re.MULTILINE,
)

# HTML links and images, whose targets are files in the repository too.
# Quoted and unquoted attribute values are all accepted. This is a
# scanner, not a pattern: a lazy [^>]*? search rescans from every '<a'
# opener, so a file of repeated '<a ' with no href is quadratic.
_HTML_TAG_PATTERN = re.compile(r"<(a|img)(?=[\s/>])", re.IGNORECASE)
_HTML_ATTR_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(href|src)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'=<>`]+))",
    re.IGNORECASE,
)


def _html_link_targets(body):
    """Return href/src targets of <a>/<img> tags in one forward pass."""
    targets = []
    for tag in _HTML_TAG_PATTERN.finditer(body):
        wanted = "href" if tag.group(1).lower() == "a" else "src"
        end = body.find(">", tag.end())
        if end == -1:
            break
        for attr in _HTML_ATTR_PATTERN.finditer(body, tag.end(), end):
            if attr.group(1).lower() == wanted:
                raw = next(g for g in attr.groups()[1:] if g is not None)
                targets.append(html.unescape(raw))
                break
    return targets

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


class UniqueKeyLoader(yaml.SafeLoader):
    """A SafeLoader that rejects duplicate mapping keys.

    PyYAML silently keeps the last value for a duplicated key, which hides a
    real authoring mistake. This is still a safe loader: no YAML tags are
    constructed beyond the standard safe set.
    """


def _construct_unique_mapping(loader, node, deep=False):
    # Resolve YAML merge keys (<<) first. flatten_mapping prepends the merged
    # pairs to the explicit ones; explicit keys then override merged keys by
    # assignment order. Duplicate detection therefore tracks the two sections
    # separately: a repeated explicit key is an error, an explicit key that
    # repeats a merged key is the intended override, and repeats within the
    # merged section follow ordinary mapping assignment.
    explicit_count = sum(
        1 for key_node, _value_node in node.value
        if key_node.tag != "tag:yaml.org,2002:merge"
    )
    loader.flatten_mapping(node)
    merged_count = len(node.value) - explicit_count
    mapping = {}
    seen_explicit = set()
    for index, (key_node, value_node) in enumerate(node.value):
        key = loader.construct_object(key_node, deep=deep)
        in_explicit_section = index >= merged_count
        try:
            hash(key)
            # Python-equal keys of different types (true/1, 1/1.0, 0/false)
            # collide in the mapping dict even though YAML spells them
            # differently; the later one would silently overwrite.
            duplicate = in_explicit_section and key in seen_explicit
        except TypeError as exc:
            # An unhashable key cannot be stored in a mapping. PyYAML raises a
            # bare TypeError for this; it is turned into a normal YAML error
            # so that the validator reports the problem instead of crashing.
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found unhashable key of type {type(key).__name__}",
                key_node.start_mark,
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        if in_explicit_section:
            seen_explicit.add(key)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


# Bound on the size of a parsed YAML document after alias expansion. Aliases
# make PyYAML produce a shared-object graph whose expanded (per-use) size can
# be exponential in the size of the text, and the schema and boolean-key
# checks walk the expanded form, so an unbounded expansion is a hang.
MAX_EXPANDED_YAML_NODES = 100_000


def _expanded_node_count(root):
    """Return the expanded node count of a parsed document, capped at the limit.

    Aliases are counted once per use. Sizes are memoised by identity over the
    shared-object graph the aliases create, so the count itself is linear in
    the number of distinct objects. An alias cycle expands without bound and
    is reported as over the limit. The traversal is iterative, so deeply
    nested documents cannot exhaust the call stack here.
    """
    if not isinstance(root, (dict, list)):
        return 1
    cap = MAX_EXPANDED_YAML_NODES + 1
    memo = {}
    active = set()

    def children(node):
        if isinstance(node, dict):
            return [part for pair in node.items() for part in pair]
        return list(node)

    # Frames are [node, child iterator, running total].
    stack = [[root, iter(children(root)), 1]]
    active.add(id(root))
    exhausted = object()
    while stack:
        frame = stack[-1]
        node, iterator = frame[0], frame[1]
        child = next(iterator, exhausted)
        if child is exhausted:
            memo[id(node)] = min(frame[2], cap)
            active.discard(id(node))
            stack.pop()
            if stack:
                stack[-1][2] = min(stack[-1][2] + memo[id(node)], cap)
            continue
        if not isinstance(child, (dict, list)):
            frame[2] = min(frame[2] + 1, cap)
            continue
        child_id = id(child)
        if child_id in memo:
            frame[2] = min(frame[2] + memo[child_id], cap)
            continue
        if child_id in active:
            return cap
        active.add(child_id)
        stack.append([child, iter(children(child)), 1])
    return memo.get(id(root), 1)


def parse_yaml_text(text):
    """Parse YAML text. Returns (data, error_message). error_message is None on success."""
    try:
        data = yaml.load(text, Loader=UniqueKeyLoader)
    except RecursionError as exc:
        # Pathologically nested flow collections exhaust the parser stack;
        # that is a document problem to report, not a crash.
        return None, f"YAML parse error: document is nested too deeply ({exc})"
    except yaml.YAMLError as exc:
        return None, "YAML parse error: " + str(exc).replace("\n", " ")
    if _expanded_node_count(data) > MAX_EXPANDED_YAML_NODES:
        return None, (
            "YAML parse error: document expands to more than "
            f"{MAX_EXPANDED_YAML_NODES} nodes through aliases"
        )
    return data, None


def schema_errors(name, data, schema):
    """Validate a document against a JSON Schema. Returns a list of error strings."""
    validator = schema_validator(schema)(schema)
    errors = []
    # Path elements can be of mixed, mutually incomparable types (YAML dates
    # or integers as keys), so sort on their string forms.
    for error in sorted(
        validator.iter_errors(data), key=lambda e: [str(part) for part in e.path]
    ):
        location = "/".join(str(part) for part in error.absolute_path) or "<document>"
        errors.append(f"{name}: schema: {location}: {error.message}")
    return errors


def boolean_key_errors(name, data):
    """Report keys that YAML parses as booleans.

    GitHub's form parser rejects them. PyYAML turns an unquoted `yes:` or
    `on:` into a Python boolean, so the check has to look at the key's type
    as well as its name.
    """
    errors = []
    # Iterative: a deeply nested document must not exhaust the call stack.
    stack = [(data, name)]
    seen = set()
    while stack:
        node, trail = stack.pop()
        if isinstance(node, dict):
            if id(node) in seen:
                continue
            seen.add(id(node))
            for key in node:
                if isinstance(key, bool) or (isinstance(key, str) and key in BOOLEAN_KEY_NAMES):
                    errors.append(
                        f"{trail}.{key!r}: key is parsed as a boolean by YAML "
                        "and is rejected by GitHub"
                    )
                stack.append((node[key], f"{trail}.{key!r}"))
        elif isinstance(node, list):
            if id(node) in seen:
                continue
            seen.add(id(node))
            for index, value in enumerate(node):
                stack.append((value, f"{trail}[{index}]"))
    return errors


def normalize_labels(value):
    """Return the labels of a form's `labels` value as a list of strings.

    GitHub accepts `labels` both as a list and as a comma-delimited string
    (the vendored schemas allow both), so the two spellings are normalized
    to one list: string entries are stripped and empty entries dropped.
    Returns None when the value is neither form.
    """
    if isinstance(value, str):
        return [entry.strip() for entry in value.split(",") if entry.strip()]
    if isinstance(value, list):
        return [
            entry.strip() if isinstance(entry, str) else entry for entry in value
        ]
    return None


def form_rule_errors(name, data, expected_labels=None):
    """Organization-specific form rules that a JSON Schema cannot express.

    Every value is type-checked before it is used. A malformed but parseable
    document must produce a list of errors, never a traceback.
    """
    errors = []
    if not isinstance(data, dict):
        return [f"{name}: the document must be a mapping"]

    labels = data.get("labels")
    if labels is not None and expected_labels is not None:
        normalized = normalize_labels(labels)
        if normalized is None:
            errors.append(f"{name}: 'labels' must be a list or a comma-delimited string")
        else:
            for index, label in enumerate(normalized):
                if not isinstance(label, str):
                    errors.append(
                        f"{name}: labels[{index}]: must be a string, got {type(label).__name__}"
                    )
                elif label not in expected_labels:
                    errors.append(
                        f"{name}: label '{label}' is not one of the labels declared for the "
                        f"organization forms ({sorted(expected_labels)}). It must exist in every "
                        "repository that uses the form."
                    )
            seen = [label for label in normalized if isinstance(label, str)]
            if len(set(seen)) != len(seen):
                errors.append(f"{name}: labels are not unique: {seen}")

    name_value = data.get("name")
    if isinstance(name_value, str) and len(name_value.strip()) < 4:
        errors.append(f"{name}: 'name' must be more than 3 characters")

    body = data.get("body")
    if not isinstance(body, list):
        return errors

    ids, field_labels, inputs = [], [], 0
    for index, item in enumerate(body):
        where = f"{name}: body[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        item_type = item.get("type")
        attributes = item.get("attributes")
        if not isinstance(attributes, dict):
            attributes = {}

        # A non-string type (for example a list) is unhashable and must not be
        # tested against the set; the schema reports it separately.
        if isinstance(item_type, str) and item_type in INPUT_TYPES:
            inputs += 1
            label = attributes.get("label")
            if isinstance(label, str) and label.strip():
                field_labels.append(label.strip())

        if "id" in item:
            item_id = item["id"]
            if not isinstance(item_id, str):
                errors.append(
                    f"{where}: id must be a string, got {type(item_id).__name__}"
                )
            else:
                if not ID_PATTERN.fullmatch(item_id):
                    errors.append(
                        f"{where}: id '{item_id}' may only contain letters, numbers, '-' and '_'"
                    )
                else:
                    # Only valid identifiers take part in duplicate detection.
                    ids.append(item_id)

        if item_type == "markdown" and "id" in item:
            errors.append(f"{where}: a markdown element must not declare an id")
        if item_type == "checkboxes" and "validations" in item:
            errors.append(f"{where}: a checkboxes element does not accept a 'validations' block")

        if item_type in ("dropdown", "checkboxes"):
            options = attributes.get("options")
            if item_type == "dropdown" and isinstance(options, list):
                default = attributes.get("default")
                if (
                    isinstance(default, int)
                    and not isinstance(default, bool)
                    and not 0 <= default < len(options)
                ):
                    errors.append(
                        f"{where}: default {default} is out of range for "
                        f"{len(options)} option(s)"
                    )
            if isinstance(options, list):
                # Each entry is (text, was_a_yaml_string). A quoted "yes"
                # arrives as a string and is a legitimate option; an
                # unquoted yes arrives as the boolean True and is not.
                entries = []
                for option in options:
                    if isinstance(option, str):
                        entries.append((option, True))
                    elif isinstance(option, dict):
                        if "label" not in option or option.get("label") is None:
                            continue
                        label = option.get("label")
                        if isinstance(label, str):
                            entries.append((label, True))
                        else:
                            entries.append((str(label), False))
                    else:
                        # A bare scalar here is already a YAML type error, and a
                        # boolean is the case worth reporting explicitly.
                        entries.append((str(option), False))
                texts = [text for text, _was_string in entries]
                if any(not text.strip() for text in texts):
                    errors.append(f"{where}: option labels must not be empty")
                stripped_texts = [text.strip() for text in texts]
                if len(set(stripped_texts)) != len(stripped_texts):
                    errors.append(f"{where}: option labels are not unique")
                for text, was_string in entries:
                    lowered = text.strip().lower()
                    if lowered == "none" and item_type == "dropdown":
                        errors.append(f"{where}: options must not include the reserved word 'none'")
                    if not was_string and lowered in BOOLEAN_LIKE:
                        errors.append(
                            f"{where}: option '{text}' is parsed as a boolean "
                            "by YAML; quote it"
                        )

    if len(set(ids)) != len(ids):
        errors.append(f"{name}: body ids are not unique: {ids}")
    if len(set(field_labels)) != len(field_labels):
        errors.append(f"{name}: body labels are not unique: {field_labels}")
    if inputs == 0:
        errors.append(f"{name}: body must contain at least one field that accepts input")
    return errors


def validate_form_document(name, data, schema, expected_labels=None):
    """Validate one issue form or vulnerability report form. Returns error strings."""
    errors = schema_errors(name, data, schema)
    errors.extend(boolean_key_errors(name, data))
    errors.extend(form_rule_errors(name, data, expected_labels))
    return errors


def _is_valid_contact_url(url):
    """True when url is a plain https URL with a public-looking host.

    Contact links are shown to every reporter in every repository, so
    they must not carry credentials, a backslash (which some URL parsers
    read as a path separator, changing the host), control or zero-width
    characters, or a loopback/private literal host.
    """
    if not url or any(
        char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in url
    ):
        return False
    if "\\" in url or any(ord(char) > 0x7E for char in url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        _port = parts.port
        hostname = parts.hostname
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or not hostname:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if hostname in ("localhost",) or hostname.endswith(".local"):
        return False
    # Reject IP-literal hosts entirely: contact links name a service.
    return not (re.fullmatch(r"[0-9.]+", hostname) or ":" in hostname)


def validate_config_document(name, data, schema):
    """Validate the issue template chooser configuration. Returns error strings.

    The schema is passed in explicitly so that the configuration is always
    checked against the schema that belongs to the repository being validated.
    """
    errors = schema_errors(name, data, schema)
    errors.extend(boolean_key_errors(name, data))
    if isinstance(data, dict):
        links = data.get("contact_links")
        if isinstance(links, list):
            for index, link in enumerate(links):
                if not isinstance(link, dict):
                    errors.append(f"{name}: contact_links[{index}]: must be a mapping")
                    continue
                url = link.get("url")
                if isinstance(url, str) and not _is_valid_contact_url(url):
                    errors.append(
                        f"{name}: contact_links[{index}]: url must be a valid "
                        f"https:// URL without credentials (got '{url}')"
                    )
                about = link.get("about")
                if isinstance(about, str) and len(about) > 1024:
                    errors.append(
                        f"{name}: contact_links[{index}]: 'about' must be "
                        "1024 characters or fewer"
                    )
    return errors


DISCUSSION_TYPES = ("checkboxes", "dropdown", "input", "markdown", "textarea")
DISCUSSION_TOP_LEVEL = ("title", "labels", "body")


def _branch_const(branch):
    """The element type a form_item branch constrains, or None if unrecognizable."""
    if not isinstance(branch, dict):
        return None
    condition = branch.get("if")
    if not isinstance(condition, dict):
        return None
    properties = condition.get("properties")
    if not isinstance(properties, dict):
        return None
    type_property = properties.get("type")
    if not isinstance(type_property, dict):
        return None
    return type_property.get("const")


def derive_discussion_schema(issue_form_schema):
    """Derive a JSON Schema for GitHub Discussion category forms.

    Raises ValueError when the source schema does not have the expected
    shape. Failing closed matters here: silently dropping an unrecognizable
    branch would produce a permissive schema that accepts discussion forms
    GitHub rejects (for example an ``upload`` element).
    """
    if not isinstance(issue_form_schema, dict):
        raise ValueError("the issue forms schema is not a JSON object")
    schema = json.loads(json.dumps(issue_form_schema))
    definitions = schema.get("definitions")
    if not isinstance(definitions, dict):
        raise ValueError("the issue forms schema has no usable definitions object")
    type_def = definitions.get("type")
    if not isinstance(type_def, dict) or not isinstance(type_def.get("enum"), list):
        raise ValueError("the issue forms schema has no usable element-type enum")
    enum = type_def["enum"]
    if any(not isinstance(value, str) for value in enum) or len(set(enum)) != len(enum):
        raise ValueError("the element-type enum contains duplicate or non-string values")
    missing = [value for value in DISCUSSION_TYPES if value not in enum]
    if missing:
        raise ValueError(f"the element-type enum is missing discussion types {missing}")
    type_def["enum"] = [value for value in enum if value in DISCUSSION_TYPES]

    form_item = definitions.get("form_item")
    if not isinstance(form_item, dict) or not isinstance(form_item.get("allOf"), list):
        raise ValueError("the issue forms schema has no usable form_item branches")
    kept = []
    kept_consts = []
    for branch in form_item["allOf"]:
        const = _branch_const(branch)
        if not isinstance(const, str):
            raise ValueError("a form_item branch has no recognizable element type")
        if const in DISCUSSION_TYPES:
            kept.append(branch)
            kept_consts.append(const)
    if set(kept_consts) != set(DISCUSSION_TYPES) or len(kept) != len(DISCUSSION_TYPES):
        raise ValueError(
            "expected exactly one form_item branch per element type "
            f"{sorted(DISCUSSION_TYPES)}, kept {sorted(kept_consts)}"
        )
    form_item["allOf"] = kept

    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise ValueError("the issue forms schema has no usable properties object")
    schema["properties"] = {
        key: value for key, value in properties.items() if key in DISCUSSION_TOP_LEVEL
    }
    schema["required"] = ["body"]
    return schema


def validate_discussion_document(name, data, expected_labels=None, schema=None):
    """Validate one GitHub Discussion category form. Returns error strings."""
    if not isinstance(data, dict):
        return [f"{name}: the document must be a mapping"]
    active_schema = schema
    if active_schema is None:
        try:
            active_schema = derive_discussion_schema(_lazy_schema("ISSUE_FORM_SCHEMA"))
        except ValueError as exc:
            return [f"{name}: could not derive the discussion form schema: {exc}"]
    errors = schema_errors(name, data, active_schema)
    if "title" in data and not isinstance(data["title"], str):
        errors.append(
            f"{name}: 'title' must be a string, got {type(data['title']).__name__}"
        )
    if not isinstance(data.get("body"), list) or not data["body"]:
        errors.append(f"{name}: 'body' must be a non-empty list of form fields")
    errors.extend(boolean_key_errors(name, data))
    errors.extend(form_rule_errors(name, data, expected_labels))
    return errors


def guarded(label, function, *args):
    """Run a validation function, turning an unexpected failure into an error.

    A malformed document must produce a readable validation error rather than
    an unhandled traceback.
    """
    try:
        return function(*args)
    except Exception as exc:  # noqa: BLE001
        return [f"{label}: internal validation error: {type(exc).__name__}: {exc}"]


# --------------------------------------------------------------------------
# Repository-wide checks
# --------------------------------------------------------------------------


def strip_code_blocks(text):
    """Remove fenced and indented code blocks so their contents are not parsed as Markdown.

    Without this, a link or heading inside an example block would be
    validated as if it were real content. Removed lines are replaced with
    empty lines so vertical separation between blocks is preserved.
    """
    kept = []
    fence_char = None
    fence_len = 0
    previous_blank = True
    in_indented_code = False
    in_list = False
    in_quote = False

    def note_content(content_line, after_blank):
        # Track list/block quote context from kept content lines, so that an
        # indented list-marker line inside a list is read as content while
        # the same line at top level after a blank line is indented code.
        nonlocal in_list, in_quote
        content = content_line.strip()
        if not content:
            return
        expanded_content = content_line.expandtabs(4)
        indent = len(expanded_content) - len(expanded_content.lstrip())
        if re.match(r"(?:[-+*]|\d{1,9}[.)])\s", content):
            in_list = True
        elif after_blank and indent < 2 and not content.startswith(">"):
            in_list = False
        if content.startswith(">"):
            in_quote = True
        elif after_blank and indent < 2:
            in_quote = False
        if re.match(r"(?:>[ \t]{0,3})*#{1,6}\s", content):
            in_list = False
            in_quote = content.startswith(">")
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if fence_char is None and not stripped:
            kept.append(line)
            previous_blank = True
            in_indented_code = False
            continue
        if fence_char is None:
            expanded = line.expandtabs(4)
            indented = expanded.startswith("    ")
            marker_start = bool(
                re.match(r"(?:[#>]|(?:[-+*]|\d{1,9}[.)])(?:\s|$))", stripped)
            )
            if (
                indented
                and (previous_blank or in_indented_code)
                and not (marker_start and (in_list or in_quote))
            ):
                # An indented code block: a paragraph cannot be interrupted
                # by one, so only a line following a blank line (or another
                # indented-code line) starts one. A marker line inside a
                # list or block quote is container content, not code; the
                # same line at top level after a blank line is code.
                in_indented_code = True
                previous_blank = False
                kept.append("")
                continue
            in_indented_code = False
            was_blank = previous_blank
        previous_blank = False
        if fence_char is None:
            match = re.match(r"^(`{3,}|~{3,})", stripped)
            if match:
                candidate_char = match.group(1)[0]
                candidate_len = len(match.group(1))
                # Per CommonMark, a backtick info string cannot contain backticks;
                # an inline span like ```code``` on one line is not a fence.
                if candidate_char == "`" and "`" in stripped[candidate_len:]:
                    note_content(line, was_blank)
                    kept.append(line)
                    continue
                fence_char = candidate_char
                fence_len = candidate_len
                kept.append("")
                continue
            note_content(line, was_blank)
            kept.append(line)
        else:
            kept.append("")
            if re.match(rf"^{re.escape(fence_char)}{{{fence_len},}}\s*$", stripped):
                fence_char = None
                fence_len = 0
    return "\n".join(kept)


def _find_closing_backticks(text, start, run_len):
    """Return the end index of a matching closing backtick run, or None.

    Matches a run of exact length ``run_len`` within the same paragraph
    (stops before a blank line).
    """
    index = start
    length = len(text)
    while index < length:
        if text[index] == "\n":
            probe = index + 1
            while probe < length and text[probe] in " \t\r":
                probe += 1
            if probe < length and text[probe] == "\n":
                return None
            index += 1
            continue
        if text[index] != "`":
            index += 1
            continue
        end = index
        while end < length and text[end] == "`":
            end += 1
        if end - index == run_len:
            return end
        index = end
    return None


def strip_inline_code(text):
    """Blank out inline code spans and HTML comments so links inside them are not extracted.

    A code span opens with an unescaped run of backticks and closes with a
    run of the exact same length within the same paragraph. An HTML comment
    runs from ``<!--`` to the next ``-->``. Characters inside either are
    replaced with spaces (newlines preserved) so line structure -- and
    therefore reference-style link definitions -- stays intact for the
    patterns that run afterwards.
    """
    result = []
    index = 0
    length = len(text)
    while index < length:
        if text.startswith("<!--", index) and not _preceded_by_escape(text, index):
            comment_end = text.find("-->", index + 4)
            if comment_end != -1:
                span_end = comment_end + 3
                result.append(
                    "".join("\n" if char == "\n" else " " for char in text[index:span_end])
                )
                index = span_end
                continue
        if text[index] != "`" or _preceded_by_escape(text, index):
            result.append(text[index])
            index += 1
            continue
        end = index
        while end < length and text[end] == "`":
            end += 1
        span_end = _find_closing_backticks(text, end, end - index)
        if span_end is None:
            result.append(text[index:end])
            index = end
            continue
        result.append("".join("\n" if char == "\n" else " " for char in text[index:span_end]))
        index = span_end
    return "".join(result)


def _heading_text(raw):
    """Reduce raw heading Markdown to the text GitHub renders for it."""
    # Strip closing ATX hashes and HTML tags before unescaping entities so
    # escaped forms such as '&lt;T&gt;' are not removed as HTML tags.
    text = re.sub(r"\s+#+\s*$", "", raw.strip())
    # Autolinks render as their inner text, so unwrap them before tag
    # stripping can swallow them as markup.
    text = re.sub(
        r"<([A-Za-z][A-Za-z0-9+.-]*:[^<>\s]*|[^<>\s@]+@[^<>\s@]+)>", r"\1", text
    )
    # Only syntactically valid tags are markup; a stray "< b >" is text.
    text = re.sub(r"<!--.*?-->|</?[A-Za-z][^>]*>", "", text)
    text = html.unescape(text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\[[^\]]*\]", r"\1", text)
    # Emphasis delimiters are not rendered text. Underscores inside a word
    # are literal, so only boundary runs are removed (asterisks and tildes
    # are removed later by slugify's punctuation class).
    text = re.sub(r"(?<![^\W_])_+|_+(?![^\W_])", "", text)
    return text.strip()


def slugify(text):
    """Turn heading text into a GitHub-style anchor slug."""
    text = _heading_text(text).strip().lower()
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    return re.sub(r"\s", "-", text)


def headings(path):
    """Return the set of anchors a Markdown file defines.

    GitHub gives a repeated heading a numeric suffix, so the second '## Usage'
    becomes '#usage-1'. The same rule is applied here so that a link to
    either occurrence is accepted. Both ATX (`## Title`, up to three leading
    spaces, optional closing sequence) and Setext (`Title` underlined with
    `=` or `-`) headings are recognized.
    """
    with open(path, encoding="utf-8-sig") as handle:
        text = handle.read()
    anchors = set()
    occurrences = {}

    def record(raw_text):
        # GitHub's slugger resolves collisions against every slug issued so
        # far: "Usage, Usage, Usage 1" yields usage, usage-1, usage-1-1.
        base = slugify(raw_text)
        if not base:
            return
        slug = base
        while slug in occurrences:
            occurrences[base] += 1
            slug = f"{base}-{occurrences[base]}"
        occurrences[slug] = 0
        anchors.add(slug)

    cleaned = strip_code_blocks(text)
    # Explicit HTML anchors are link targets on GitHub too; ignore
    # examples inside code blocks, inline code spans, and HTML comments.
    for match in re.finditer(
        r"<[A-Za-z][^>]*\s(?:id|name)\s*=\s*(?:\"([^\"]+)\"|'([^']+)')",
        strip_inline_code(cleaned),
        flags=re.IGNORECASE,
    ):
        anchors.add(match.group(1) or match.group(2))

    lines = cleaned.split("\n")
    index = 0
    # Start of the current paragraph, tracked in one pass. Re-scanning
    # backwards from every Setext underline is quadratic on a file with
    # many headings, which a small pull request could use to hang CI.
    paragraph_start = None
    while index < len(lines):
        line = lines[index]
        match = re.match(r"^ {0,3}(?:>[ \t]{0,3})*(#{1,6})\s+(.*)$", line)
        if match:
            record(match.group(2))
            paragraph_start = None
            index += 1
            continue
        if not line.strip() or line.lstrip().startswith(
            ("#", ">", "-", "*", "+", "|")
        ):
            paragraph_start = None
            index += 1
            continue
        if paragraph_start is None:
            paragraph_start = index
        # Setext: a paragraph underlined by '=' (level 1) or '-' (level 2).
        # The heading text is the whole paragraph, which can span lines.
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if re.match(r"^ {0,3}(=+|-+)\s*$", following):
            record(
                " ".join(
                    part.strip() for part in lines[paragraph_start : index + 1]
                )
            )
            paragraph_start = None
            index += 2
            continue
        index += 1
    return anchors


# Directories that are never part of the validated content.
EXCLUDED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
}

# Working directories used by scripts/update_schemas.py: the staging area and
# the per-transaction backup directories.
EXCLUDED_DIRECTORY_PREFIXES = (".staging-", ".naabtech-")


MAX_REPO_FILES = 20_000


def repo_files(root, suffixes=None):
    """Enumerate files for validation, rejecting anything outside the repository.

    A symbolic link whose canonical destination is outside the repository is
    never opened and never enters the inventory. Symlinked directories are
    followed only when they resolve inside the repository, and the files they
    contain are reported under the path as written, so that a link through
    the alias resolves. A cycle is detected by the chain of real directories
    currently being walked, so a link back to an ancestor is not followed.

    Returns (files, rejected). ``files`` holds (path, repository-relative
    name) pairs; ``rejected`` holds (repository-relative path, reason) for
    everything that was skipped.
    """
    found = []
    rejected = []
    # Sibling aliases to one directory are re-walked per path, so a DAG of
    # symlinks enumerates exponentially many paths. Cap the total work:
    # past the cap the inventory is reported as rejected, not hung on.
    budget = [MAX_REPO_FILES]
    capped = [False]

    def walk(directory, chain, display):
        if capped[0]:
            return
        real_dir = os.path.realpath(directory)
        if real_dir in chain:
            # A link back to a directory already being walked.
            return
        chain = chain | {real_dir}
        try:
            entries = sorted(os.listdir(directory))
        except OSError as exc:
            rejected.append(
                (display.replace(os.sep, "/") or ".", f"could not be listed: {exc}")
            )
            return
        for name in entries:
            if capped[0]:
                return
            shown = os.path.join(display, name)
            relative = shown.replace(os.sep, "/")
            # Every candidate goes through the containment check, so a
            # symbolic link in any parent component is caught as well.
            status, resolved = resolve_repository_path(root, relative)
            if status == PATH_OUTSIDE:
                rejected.append((relative, "points outside the repository"))
                continue
            if status == PATH_BROKEN_LINK:
                rejected.append((relative, "points to a target that does not exist"))
                continue
            if status == PATH_MISSING:
                rejected.append((relative, "no longer exists"))
                continue
            if os.path.isdir(resolved):
                parent = relative.rsplit("/", 1)[0] if "/" in relative else ""
                # The schema updater's working directories live in schemas/;
                # the same names anywhere else are content, not tooling.
                tool_directory = parent == "schemas" and name.startswith(
                    EXCLUDED_DIRECTORY_PREFIXES
                )
                if name in EXCLUDED_DIRECTORIES or tool_directory:
                    continue
                if resolved in chain:
                    rejected.append((relative, "is a symbolic-link cycle"))
                    continue
                walk(resolved, chain, shown)
                continue
            if not os.path.isfile(resolved):
                # FIFOs, sockets and devices are never opened for validation:
                # opening one could block forever.
                rejected.append((relative, "is not a regular file"))
                continue
            if suffixes is None or name.lower().endswith(
                tuple(suffix.lower() for suffix in suffixes)
            ):
                if budget[0] <= 0:
                    rejected.append(
                        (relative, "exceeds the repository file inventory cap")
                    )
                    capped[0] = True
                    return
                budget[0] -= 1
                found.append((resolved, relative))

    walk(root, frozenset(), "")
    return sorted(found, key=lambda item: item[1]), sorted(set(rejected))


# A layout tree is written with box-drawing characters. Only a fenced
# block that contains them is treated as a tree.
TREE_MARKER = re.compile(r"[\u251c\u2514]\u2500\u2500 ")


def parse_layout_tree(text):
    """Return the paths that a tree diagram describes.

    The paths are reconstructed from the indentation. A line that is only a
    comment continues the entry above it and is not a path of its own.
    """
    paths = set()
    stack = []
    for raw in text.split("\n"):
        if not raw.strip():
            continue
        marker = TREE_MARKER.search(raw)
        if marker is None:
            stripped = raw.strip()
            if stripped.startswith("\u2502"):
                continue
            name_start = len(raw) - len(raw.lstrip())
            rest = raw[name_start:].strip()
        else:
            name_start = marker.end()
            rest = raw[name_start:].strip()
        if not rest or rest.startswith("#"):
            continue
        name = rest.split("  #")[0].strip().rstrip("/")
        if not name:
            continue
        # Parenthood follows the marker column, so a tree indented by two
        # spaces nests the same way as one indented by four.
        stack = [entry for entry in stack if entry[0] < name_start]
        parent = "".join(entry[1] + "/" for entry in stack)
        paths.add((parent + name).rstrip("/"))
        stack.append((name_start, name))
    return paths


def _text_fence_blocks(text):
    """Yield the contents of ```text / ~~~text fenced blocks, line by line.

    A DOTALL regex over the whole README is quadratic when many fences
    are unclosed; a state machine is linear.
    """
    fence = None
    block = []
    for line in text.split("\n"):
        if fence is None:
            match = re.match(r"^[ \t]*(```+|~~~+)[ \t]*text[ \t]*$", line)
            if match:
                fence = match.group(1)
                block = []
            continue
        if re.match(r"^[ \t]*" + re.escape(fence) + r"[ \t]*$", line):
            yield "\n".join(block)
            fence = None
            block = []
        else:
            block.append(line)


def layout_errors(root, markdown_files):
    """Check the layout tree in the repository README against the real layout.

    A file that was added, renamed or removed without the tree being updated
    is reported, so that the map of the repository cannot silently rot.
    """
    errors = []
    readme = markdown_files.get("README.md")
    if readme is None:
        # On a case-insensitive filesystem the root readme may be spelled
        # with different case; the layout check should still run against it.
        readme = next(
            (
                path
                for name, path in markdown_files.items()
                if name.casefold() == "readme.md"
            ),
            None,
        )
    if readme is None:
        return errors
    try:
        with open(readme, encoding="utf-8-sig") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        return [f"README.md: could not be read for the layout check: {exc}"]
    described = set()
    for block in _text_fence_blocks(text):
        if "\u251c\u2500\u2500 " not in block and "\u2514\u2500\u2500 " not in block:
            continue
        described |= parse_layout_tree(block)
    if not described:
        if "\u251c\u2500\u2500 " in text or "\u2514\u2500\u2500 " in text:
            errors.append(
                "README.md: a layout tree is present but its fenced block was not recognized"
            )
        return errors

    files = {name for _path, name in repo_files(root, None)[0]}
    # The schema updater's lock file is a working file, not repository content.
    files.discard("schemas/.naabtech-update.lock")
    directories = set()
    for name in files:
        parts = name.split("/")
        for index in range(1, len(parts)):
            directories.add("/".join(parts[:index]))
    # File ancestors miss empty directories, which the tree may legitimately
    # list, so enumerate the real directories with the same exclusions.
    for dirpath, dirnames, _filenames in os.walk(root):
        relative_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        if relative_dir == ".":
            relative_dir = ""
        kept_names = []
        for dirname in dirnames:
            if dirname in EXCLUDED_DIRECTORIES:
                continue
            if relative_dir == "schemas" and dirname.startswith(
                EXCLUDED_DIRECTORY_PREFIXES
            ):
                continue
            kept_names.append(dirname)
            directories.add(f"{relative_dir}/{dirname}" if relative_dir else dirname)
        dirnames[:] = kept_names

    for name in sorted(files - described):
        errors.append(f"README.md: the layout tree does not list {name}")
    for name in sorted(described - files - directories):
        errors.append(f"README.md: the layout tree lists {name}, which does not exist")
    return errors


def required_file_status(root, relative):
    """Return (ok, reason) for a required file.

    The whole path is canonicalized, so a required file whose parent
    directory is a symbolic link pointing outside the repository is reported
    as unusable and is never opened.
    """
    status, resolved = resolve_repository_path(root, relative)
    if status == PATH_OK:
        if not os.path.isfile(resolved):
            return False, "is not a regular file"
        return True, ""
    if status == PATH_MISSING:
        return False, "is missing"
    if status == PATH_BROKEN_LINK:
        return False, "is a symbolic link whose target does not exist"
    return False, "is a symbolic link pointing outside the repository"


def _preceded_by_escape(text, index):
    """True when the character at index is escaped by an odd run of backslashes."""
    backslashes = 0
    position = index - 1
    while position >= 0 and text[position] == "\\":
        backslashes += 1
        position -= 1
    return backslashes % 2 == 1


def _inline_link_targets(body):
    """Return the targets of inline links and images in Markdown text.

    A small scanner rather than a regular expression: link text may nest
    brackets, and a target may contain balanced parentheses such as
    `docs/file_(1).md`. Escaped brackets do not start a link. Images are
    collected like links so that a reference definition used only by an
    image is checked exactly like one used by a link.

    The scan is a single forward pass keeping a stack of unmatched '['
    positions, so a ']' matches the same opener a backward balancing scan
    would find, in linear time. (The backward scan was quadratic: repeated
    '](' with no '[' before it rescanned the whole prefix every time.)
    Link text cannot cross a paragraph break, so a blank line clears the
    stack. Characters inside a consumed target still update the stack, as
    a backward scan from a later '](' would count them; only their own
    link candidacy is skipped. A plain target that reaches the end of the
    text unterminated is not a link and is not collected.
    """
    targets = []
    stack = []
    length = len(body)
    para_cache_start = -1
    para_cache_end = -1
    para_cache_close = -1

    def paragraph_break(position):
        """True when the newline at position is followed by a blank line."""
        following = position + 1
        while following < length and body[following] in " \t\r":
            following += 1
        return following < length and body[following] == "\n"

    def has_closing_paren_in_paragraph(position):
        """True when ')' appears from position up to the next blank line."""
        nonlocal para_cache_start, para_cache_end, para_cache_close
        if not (para_cache_start <= position < para_cache_end):
            para_cache_start = position
            probe = position
            while probe < length:
                if body[probe] == "\n" and paragraph_break(probe):
                    break
                probe += 1
            para_cache_end = probe
            para_cache_close = body.rfind(")", position, para_cache_end)
        return para_cache_close != -1 and position < para_cache_close

    def feed(position):
        """Apply one consumed character to the bracket stack."""
        char = body[position]
        if char == "\n" and paragraph_break(position):
            stack.clear()
        elif char == "[" and not _preceded_by_escape(body, position):
            stack.append(position)
        elif char == "]" and not _preceded_by_escape(body, position) and stack:
            stack.pop()

    index = 0
    while index < length:
        char = body[index]
        if char == "\n" and paragraph_break(index):
            stack.clear()
            index += 1
            continue
        if char == "[" and not _preceded_by_escape(body, index):
            stack.append(index)
            index += 1
            continue
        if char != "]" or _preceded_by_escape(body, index):
            index += 1
            continue
        opener = stack.pop() if stack else None
        if index + 1 >= length or body[index + 1] != "(":
            index += 1
            continue
        if opener is None:
            index += 2
            continue
        target_index = index + 2
        while target_index < length and body[target_index] in " \t\n":
            target_index += 1
        if target_index < length and body[target_index] == "<":
            closing = body.find(">", target_index)
            newline = body.find("\n", target_index)
            if (
                closing == -1
                or (newline != -1 and newline < closing)
                or not has_closing_paren_in_paragraph(closing)
            ):
                index += 2
                continue
            targets.append(body[target_index + 1 : closing])
            for position in range(index + 1, closing + 1):
                feed(position)
            index = closing + 1
            continue
        start = target_index
        depth = 1
        cursor = target_index
        terminated = False
        while cursor < length:
            char = body[cursor]
            if char == "\\":
                cursor += 2
                continue
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    terminated = True
                    break
            elif char == "\n" and paragraph_break(cursor):
                terminated = False
                break
            elif char in " \t\n" and depth == 1:
                terminated = has_closing_paren_in_paragraph(cursor)
                break
            cursor += 1
        if terminated:
            targets.append(body[start:cursor])
        for position in range(index + 1, min(cursor + 1, length)):
            feed(position)
        index = cursor + 1
    return targets


def extract_link_targets(text):
    """Return the link targets in a Markdown document.

    Inline links and images, reference-style link definitions, and HTML
    links and images are collected. Fenced and indented code blocks and
    inline code spans are excluded, as are footnote definitions.
    """
    body = strip_inline_code(strip_code_blocks(text))
    targets = _inline_link_targets(body)
    # CommonMark keeps the first definition of a label; later duplicates are
    # not links and must not be validated as targets.
    seen_labels = set()
    for match in REFERENCE_LINK_PATTERN.finditer(body):
        label = " ".join(match.group(1).split()).casefold()
        if label in seen_labels:
            continue
        seen_labels.add(label)
        targets.append(match.group(2))
    targets.extend(_html_link_targets(body))
    return targets


def split_link_target(target):
    """Split a Markdown link target into (path, anchor, query).

    Returns (None, None, None) for a target that points somewhere other than
    a file in this repository.
    """
    target = target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    if not target:
        return "", None, None
    if target.startswith("//"):
        # A protocol-relative URL points at another host, not at this repo.
        return None, None, None
    scheme = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", target)
    if scheme:
        if len(scheme.group(1)) == 1 or scheme.group(1).lower() == "file":
            # A Windows drive path or file: URL is a broken link on
            # GitHub, not an external reference; surface it as a path
            # that cannot exist in the repository.
            return target, None, None
        # An absolute URL with a scheme, including mailto:.
        return None, None, None
    path, _, fragment = target.partition("#")
    path, _, query = path.partition("?")
    # Fragments copied from a rendered page may be percent-encoded; decode
    # so they compare equal to the slug of the heading they name. A
    # leading '/' path is left for the caller to reject: GitHub resolves
    # it against the host root, not against this repository.
    fragment = urllib.parse.unquote(fragment) if fragment else None
    if fragment is not None:
        fragment = unicodedata.normalize("NFC", fragment)
    if not path:
        return "", fragment, query or None
    return urllib.parse.unquote(path), fragment, query or None


def _is_within(root, path):
    """True when path is the root itself or sits underneath it."""
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:
        # Different drives on Windows, or a mix of absolute and relative paths.
        return False


def resolve_within(root, relative):
    """Resolve a repository-relative path and confirm it stays inside root.

    The root and the candidate are canonicalized, so a symbolic link inside
    the repository that points outside it is rejected rather than followed.

    Returns the absolute path, or None when the target escapes the repository.
    """
    if relative is None:
        return None
    try:
        canonical_root = os.path.realpath(root)
        candidate = os.path.join(canonical_root, relative.replace("/", os.sep))
        # Reject an obviously outside path before touching the filesystem.
        if not _is_within(canonical_root, os.path.normpath(candidate)):
            return None
        canonical = os.path.realpath(candidate)
    except (OSError, ValueError):
        return None
    if not _is_within(canonical_root, canonical):
        return None
    return canonical


# Minimum content anchors for the inherited health files: existence alone
# is not enough, because an emptied SECURITY.md still "exists" while
# GitHub serves the blank page to every repository.
HEALTH_FILE_ANCHORS = {
    "LICENSE": ("Apache License",),
    "SECURITY.md": ("vulnerab",),
    "CODE_OF_CONDUCT.md": ("conduct",),
    "CONTRIBUTING.md": ("contribut",),
    "SUPPORT.md": ("support",),
}


def health_file_content_errors(root):
    """Report required health files that are empty or lost their subject."""
    errors = []
    for name, anchors in HEALTH_FILE_ANCHORS.items():
        status, resolved = resolve_repository_path(root, name)
        if status != PATH_OK or not os.path.isfile(resolved):
            continue
        try:
            with open(resolved, encoding="utf-8-sig") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"{name}: could not be read: {exc}")
            continue
        if not text.strip():
            errors.append(f"{name}: the file is empty; GitHub would serve a blank page")
            continue
        lowered = text.lower()
        for anchor in anchors:
            if anchor.lower() not in lowered:
                errors.append(
                    f"{name}: does not mention {anchor!r}; the file may have "
                    "lost its content"
                )
    return errors


def case_collision_errors(root):
    """Report paths that collide on case-insensitive filesystems.

    README.md beside readme.md (or CONFIG.YML beside config.yml) cannot
    be checked out on Windows or default macOS, and GitHub's template
    lookup would be ambiguous.
    """
    files, _rejected = repo_files(root, None)
    seen = {}
    errors = []
    for _path, name in files:
        key = name.casefold()
        if key in seen and seen[key] != name:
            errors.append(
                f"{name}: collides with {seen[key]} on case-insensitive "
                "filesystems; rename one of them"
            )
        else:
            seen.setdefault(key, name)
    return errors


def run_checks(root):
    """Run every check. Returns (errors, warnings)."""
    errors = []
    warnings = []
    schemas = load_schemas(root)

    for name, purpose in REQUIRED_FILES.items():
        ok, reason = required_file_status(root, name)
        if not ok:
            if reason == "is missing":
                errors.append(f"missing required file: {name} ({purpose})")
            else:
                errors.append(f"required file: {name} ({purpose}) {reason}")

    for name, purpose in REQUIRED_TOOLING_FILES.items():
        ok, reason = required_file_status(root, name)
        if not ok:
            if reason == "is missing":
                errors.append(f"missing required tooling file: {name} ({purpose})")
            else:
                errors.append(f"required tooling file: {name} ({purpose}) {reason}")

    errors.extend(provenance_errors(root))
    errors.extend(health_file_content_errors(root))
    errors.extend(case_collision_errors(root))

    parsed = {}
    rejected = {}
    yaml_files, yaml_rejected = repo_files(root, (".yml", ".yaml"))
    for name, reason in yaml_rejected:
        rejected[name] = reason
    for path, name in yaml_files:
        try:
            with open(path, encoding="utf-8-sig") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"{name}: could not be read: {exc}")
            continue
        data, error = parse_yaml_text(text)
        if error:
            errors.append(f"{name}: {error}")
            continue
        parsed[name] = data

    markdown_files = {}
    markdown_paths, markdown_rejected = repo_files(root, (".md",))
    for name, reason in markdown_rejected:
        rejected[name] = reason
    for path, name in markdown_paths:
        markdown_files[name] = path
    for name, reason in sorted(rejected.items()):
        errors.append(f"{name}: was not validated because the file {reason}")
    validated_forms = set()

    template_status, template_dir = resolve_repository_path(root, ".github/ISSUE_TEMPLATE")
    if template_status == PATH_OUTSIDE:
        errors.append(
            ".github/ISSUE_TEMPLATE: was not listed because the directory is outside the repository"
        )
    elif template_status == PATH_BROKEN_LINK:
        errors.append(
            ".github/ISSUE_TEMPLATE: was not listed because the directory is a broken symbolic link"
        )
    elif template_status == PATH_OK and os.path.isdir(template_dir):
        try:
            listed = os.listdir(template_dir)
            for legacy in sorted(listed):
                if legacy.lower().endswith(".md"):
                    errors.append(
                        f".github/ISSUE_TEMPLATE/{legacy}: legacy Markdown "
                        "issue templates bypass the form rules (including "
                        "the expected-labels check); use a YAML form"
                    )
            form_names = sorted(
                name for name in listed
                if name.lower().endswith((".yml", ".yaml")) and name.lower() != "config.yml"
            )
        except OSError as exc:
            errors.append(f".github/ISSUE_TEMPLATE: could not be listed: {exc}")
            form_names = []
        template_form_names = {}
        for filename in form_names:
            name = f".github/ISSUE_TEMPLATE/{filename}"
            if name not in parsed:
                errors.append(f"{name}: could not be parsed, so it was not validated")
                continue
            validated_forms.add(name)
            form_name = parsed[name].get("name") if isinstance(parsed[name], dict) else None
            if isinstance(form_name, str) and form_name.strip():
                key = form_name.strip()
                if key in template_form_names:
                    errors.append(
                        f"{name}: form name '{key}' is also used by "
                        f"{template_form_names[key]}; form names must be unique"
                    )
                else:
                    template_form_names[key] = name
            if name not in FORM_FILES:
                warnings.append(
                    f"{name}: is not listed in FORM_FILES in scripts/validate_docs.py, "
                    "so it is validated as an issue form by default"
                )
            errors.extend(
                guarded(
                    name,
                    validate_form_document,
                    name,
                    parsed[name],
                    schemas["issue_form"],
                    EXPECTED_LABELS,
                )
            )

    vuln_name = ".github/VULNERABILITY_REPORT.yml"
    if vuln_name in parsed:
        validated_forms.add(vuln_name)
        errors.extend(
            guarded(
                vuln_name,
                validate_form_document,
                vuln_name,
                parsed[vuln_name],
                schemas["vulnerability_form"],
            )
        )

    config_name = ".github/ISSUE_TEMPLATE/config.yml"
    if config_name in parsed:
        validated_forms.add(config_name)
        errors.extend(
            guarded(
                config_name,
                validate_config_document,
                config_name,
                parsed[config_name],
                schemas["issue_config"],
            )
        )

    for name in FORM_FILES:
        if name not in validated_forms:
            errors.append(f"{name}: declared as a form file but was not validated")

    disc_status, disc_dir = resolve_repository_path(root, ".github/DISCUSSION_TEMPLATE")
    if disc_status == PATH_OUTSIDE:
        errors.append(
            ".github/DISCUSSION_TEMPLATE: was not listed because the directory is "
            "outside the repository"
        )
    elif disc_status == PATH_BROKEN_LINK:
        errors.append(
            ".github/DISCUSSION_TEMPLATE: was not listed because the directory is "
            "a broken symbolic link"
        )
    elif disc_status == PATH_OK and os.path.isdir(disc_dir):
        try:
            discussion_schema = derive_discussion_schema(schemas["issue_form"])
        except ValueError as exc:
            errors.append(
                ".github/DISCUSSION_TEMPLATE: could not derive the discussion "
                f"form schema: {exc}"
            )
            discussion_schema = None
        try:
            disc_names = sorted(
                name for name in os.listdir(disc_dir)
                if name.lower().endswith((".yml", ".yaml"))
            )
        except OSError as exc:
            errors.append(f".github/DISCUSSION_TEMPLATE: could not be listed: {exc}")
            disc_names = []
        for filename in disc_names:
            name = f".github/DISCUSSION_TEMPLATE/{filename}"
            if name not in parsed:
                errors.append(f"{name}: could not be parsed, so it was not validated")
                continue
            if discussion_schema is None:
                continue
            errors.extend(
                guarded(
                    name,
                    validate_discussion_document,
                    name,
                    parsed[name],
                    EXPECTED_LABELS,
                    discussion_schema,
                )
            )

    # Labels that are declared for the organization forms but are not used by
    # any of them are dead weight and usually mean the set has drifted.
    used_labels = set()
    for name in FORM_FILES:
        data = parsed.get(name)
        if isinstance(data, dict):
            normalized = normalize_labels(data.get("labels"))
            if normalized is not None:
                used_labels.update(label for label in normalized if isinstance(label, str))
    for label in sorted(EXPECTED_LABELS - used_labels):
        warnings.append(
            f"label '{label}' is declared for the organization forms but no form applies it"
        )

    errors.extend(layout_errors(root, markdown_files))

    linked = set()
    heading_cache = {}
    # On a case-insensitive filesystem a link may spell a file's name with
    # different case; resolve it to the enumerated name for anchor and
    # orphan purposes instead of reporting the file as unreached.
    markdown_by_casefold = {}
    for md_name in markdown_files:
        markdown_by_casefold.setdefault(md_name.casefold(), md_name)
    for name, path in markdown_files.items():
        try:
            with open(path, encoding="utf-8-sig") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"{name}: could not be read: {exc}")
            continue
        for raw_target in extract_link_targets(text):
            relative, anchor, query = split_link_target(raw_target)
            if relative is None:
                continue
            if not relative and anchor is None and query is None:
                if raw_target.strip() == "#":
                    continue
                errors.append(f"{name}: link '{raw_target}' has an empty target")
                continue
            if relative and "\\" in relative:
                # A backslash is a literal character in a URL path, not a
                # separator. Some platforms' path joins would treat it as
                # one and accept a link GitHub cannot resolve.
                errors.append(
                    f"{name}: link '{raw_target}' points to '{relative}', "
                    "which does not exist"
                )
                continue
            if relative:
                target = os.path.normpath(
                    os.path.join(os.path.dirname(name), relative)
                ).replace(os.sep, "/")
                linked.add(target)
            else:
                target = name
            resolved = resolve_within(root, target)
            if resolved is None:
                errors.append(
                    f"{name}: link '{raw_target}' resolves outside the repository and was rejected"
                )
                continue
            if not os.path.exists(resolved):
                errors.append(
                    f"{name}: link '{raw_target}' points to '{target}', "
                    "which does not exist"
                )
                continue
            actual_name = (
                target
                if target in markdown_files
                else markdown_by_casefold.get(target.casefold())
            )
            if actual_name is not None:
                linked.add(actual_name)
            if anchor:
                if actual_name is None:
                    errors.append(
                        f"{name}: link '{raw_target}' has an anchor but "
                        f"'{target}' is not a Markdown file"
                    )
                else:
                    if actual_name not in heading_cache:
                        try:
                            heading_cache[actual_name] = headings(
                                markdown_files[actual_name]
                            )
                        except (OSError, UnicodeDecodeError) as exc:
                            errors.append(f"{actual_name}: could not be read: {exc}")
                            heading_cache[actual_name] = set()
                    if anchor not in heading_cache[actual_name]:
                        errors.append(
                            f"{name}: link '{raw_target}' points to an anchor "
                            f"that does not exist in '{target}'"
                        )

    # Markdown that nothing links to is hard to find. The root README is
    # the entry point and is exempt; every other unlinked document,
    # root-level or below, is reported.
    for name in sorted(markdown_files):
        if name == "README.md" or name in linked:
            continue
        warnings.append(f"{name}: no Markdown file links to it, so it is hard to discover")

    return errors, warnings


def main():
    args = sys.argv[1:]
    usage = "usage: python scripts/validate_docs.py [repository_root]"
    if args in (["-h"], ["--help"]):
        print(usage)
        return 0
    if len(args) > 1 or (args and (args[0].startswith("-") or not args[0])):
        sys.stderr.write(f"{usage}\n")
        return 2
    root = os.path.abspath(args[0] if args else ROOT)
    if not os.path.isdir(root):
        sys.stderr.write(f"error: repository root is not a directory: {root}\n")
        return 2
    errors, warnings = run_checks(root)
    print(f"validate_docs: {root}")
    for message in warnings:
        print(f"  warning: {message}")
    if errors:
        for message in errors:
            print(f"  error: {message}")
        print(f"\n{len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"  no errors ({len(warnings)} warning(s))")
    return 0


# The default repository's schemas, for direct use by the test suite. They
# are loaded lazily (PEP 562): importing this module must not fail just
# because the checkout the script lives in has no vendored schemas yet --
# run_checks() loads the schemas of the repository actually being validated.
_LAZY_SCHEMA_FILES = {
    "ISSUE_FORM_SCHEMA": "schemas/github-issue-forms.json",
    "VULNERABILITY_FORM_SCHEMA": "schemas/github-vulnerability-report-form.json",
    "ISSUE_CONFIG_SCHEMA": "schemas/github-issue-config.json",
}


def _lazy_schema(name):
    """Return (and cache) one of this repository's vendored schemas by name."""
    if name in globals():
        return globals()[name]
    schema = load_schema(ROOT, _LAZY_SCHEMA_FILES[name])
    globals()[name] = schema
    return schema


def __getattr__(name):
    if name in _LAZY_SCHEMA_FILES:
        return _lazy_schema(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    raise SystemExit(main())
