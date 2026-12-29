#!/usr/bin/env python3
"""Negative and positive tests for the documentation validator.

The suite contains three kinds of case:

- **Negative cases** - intentionally invalid documents. The validator must
  report an error for each one, so that a regression which silently accepts a
  malformed form is caught.
- **Positive control cases** - valid documents. The validator must report no
  errors at all for these, so that the checks cannot become so strict that
  they reject a good form.
- **Behavior cases** - specific behaviors that were implemented in response
  to a confirmed defect: schema injection, path containment, and the Markdown
  link edge cases.

The expected error text is pinned for each negative case, so a change in the
validator that stops detecting a problem is visible.

Usage:
    python scripts/test_validate_docs.py
"""

import contextlib
import http.client as _http_client
import io as _io
import json
import os
import shutil
import sys
import tempfile
import urllib.error as _urllib_error
import urllib.request as _urllib_request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SCHEMA_SOURCE_DIR = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "schemas")
)

import validate_docs  # noqa: E402
from validate_docs import (  # noqa: E402
    EXPECTED_LABELS,
    ISSUE_FORM_SCHEMA,
    ISSUE_CONFIG_SCHEMA,
    VULNERABILITY_FORM_SCHEMA,
    _is_valid_contact_url,
    derive_discussion_schema,
    extract_link_targets,
    headings,
    load_schemas,
    parse_yaml_text,
    provenance_errors,
    repo_files,
    required_file_status,
    resolve_within,
    run_checks,
    split_link_target,
    validate_config_document,
    validate_discussion_document,
    validate_form_document,
)
import update_schemas  # noqa: E402
import sync_labels  # noqa: E402

VALID_ISSUE_FORM = """
name: Valid form
description: A form that should pass every check.
title: "[Test]: "
labels:
  - bug
body:
  - type: markdown
    attributes:
      value: |
        Some introductory text.
  - type: input
    id: subject
    attributes:
      label: Subject
    validations:
      required: true
  - type: checkboxes
    id: confirm
    attributes:
      label: Confirm
      options:
        - label: I agree
          required: true
"""

VALID_VULNERABILITY_FORM = """
name: Valid report
description: A vulnerability report form that should pass every check.
body:
  - type: markdown
    attributes:
      value: |
        Thank you for reporting a vulnerability.
  - type: textarea
    id: summary
    attributes:
      label: Summary
    validations:
      required: true
  - type: input
    id: contact
    attributes:
      label: Contact details
"""

# A workflow's `on:` key is parsed as a boolean by YAML 1.1 readers and is
# perfectly legal there. The boolean-key rule must therefore not be applied to
# workflow files. This is the control for that scoping.
WORKFLOW_WITH_ON_KEY = """
name: Workflow
on:
  push:
    branches: [main]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo hello
"""

# (case name, document kind, YAML text, expected substring in the error output)
FORM_CASES = [
    (
        "unsupported element type",
        "issue",
        """
name: Bad element type
description: Uses an element type GitHub does not support.
body:
  - type: slider
    id: volume
    attributes:
      label: Volume
""",
        "slider",
    ),
    (
        "unsupported attribute",
        "issue",
        """
name: Bad attribute
description: Uses an attribute GitHub does not support.
body:
  - type: input
    id: subject
    attributes:
      label: Subject
      bogus: value
""",
        "bogus",
    ),
    (
        "missing top-level body",
        "issue",
        """
name: Missing body
description: Has no body at all.
""",
        "body",
    ),
    (
        "missing required attributes",
        "issue",
        """
name: Missing attributes
description: An element without an attributes block.
body:
  - type: input
    id: subject
""",
        "attributes",
    ),
    (
        "duplicate field ids",
        "issue",
        """
name: Duplicate ids
description: Two fields share an id.
body:
  - type: input
    id: subject
    attributes:
      label: Subject
  - type: input
    id: subject
    attributes:
      label: Subject again
""",
        "body ids are not unique",
    ),
    (
        "duplicate field labels",
        "issue",
        """
name: Duplicate labels
description: Two fields share a label.
body:
  - type: input
    id: first
    attributes:
      label: Same label
  - type: input
    id: second
    attributes:
      label: Same label
""",
        "body labels are not unique",
    ),
    (
        "duplicate dropdown options",
        "issue",
        """
name: Duplicate options
description: A dropdown with the same option twice.
body:
  - type: dropdown
    id: choice
    attributes:
      label: Choice
      options:
        - One
        - One
""",
        "option labels are not unique",
    ),
    (
        "reserved option word",
        "issue",
        """
name: Reserved option
description: A dropdown that offers the reserved word none.
body:
  - type: dropdown
    id: choice
    attributes:
      label: Choice
      options:
        - One
        - none
""",
        "reserved word 'none'",
    ),
    (
        "boolean-like option",
        "issue",
        """
name: Boolean option
description: A dropdown option that YAML reads as a boolean.
body:
  - type: dropdown
    id: choice
    attributes:
      label: Choice
      options:
        - yes
""",
        "parsed as a boolean",
    ),
    (
        "checkboxes with validations",
        "issue",
        """
name: Checkbox validations
description: A checkboxes element with a validations block.
body:
  - type: checkboxes
    id: confirm
    attributes:
      label: Confirm
      options:
        - label: I agree
    validations:
      required: true
""",
        "does not accept a 'validations' block",
    ),
    (
        "markdown with an id",
        "issue",
        """
name: Markdown id
description: A markdown element that declares an id.
body:
  - type: markdown
    id: intro
    attributes:
      value: |
        Some text.
""",
        "must not declare an id",
    ),
    (
        "label outside the declared set",
        "issue",
        """
name: Unknown label
description: Applies a label that is not one of the organization labels.
labels:
  - triage
body:
  - type: input
    id: subject
    attributes:
      label: Subject
""",
        "is not one of the labels declared",
    ),
    (
        "body with no input field",
        "issue",
        """
name: No input
description: A body that only contains markdown.
body:
  - type: markdown
    attributes:
      value: |
        Nothing to fill in.
""",
        "at least one field that accepts input",
    ),
    (
        "vulnerability form with an upload element",
        "vulnerability",
        """
name: Bad report form
description: Uses an upload element, which GitHub does not support here.
body:
  - type: upload
    id: evidence
    attributes:
      label: Evidence
""",
        "upload",
    ),
    (
        "vulnerability form with a top-level label",
        "vulnerability",
        """
name: Bad report form
description: Applies a label, which vulnerability report forms do not support.
labels:
  - bug
body:
  - type: textarea
    id: summary
    attributes:
      label: Summary
""",
        "labels",
    ),
    (
        "vulnerability form missing a body",
        "vulnerability",
        """
name: Bad report form
description: Has no body at all.
""",
        "body",
    ),
    (
        "form document that is not a mapping",
        "issue",
        """
- one
- two
""",
        "mapping",
    ),
    (
        "key that YAML parses as a boolean",
        "issue",
        """
name: Boolean key
description: Has a key that YAML 1.1 readers parse as a boolean.
body:
  - type: input
    id: subject
    attributes:
      label: Subject
    yes: 1
""",
        "parsed as a boolean by YAML",
    ),
    (
        "quoted key that YAML would parse as a boolean",
        "issue",
        """
name: Quoted boolean key
description: Has a quoted key that YAML 1.1 readers parse as a boolean.
body:
  - type: input
    id: subject
    attributes:
      label: Subject
    "on": 1
""",
        "parsed as a boolean by YAML",
    ),
    (
        "id is a list",
        "issue",
        """
name: List id
description: Has an id that is a list.
body:
  - type: input
    id:
      - one
      - two
    attributes:
      label: Subject
""",
        "id must be a string",
    ),
    (
        "id is a mapping",
        "issue",
        """
name: Mapping id
description: Has an id that is a mapping.
body:
  - type: input
    id:
      key: value
    attributes:
      label: Subject
""",
        "id must be a string",
    ),
    (
        "labels contains a list",
        "issue",
        """
name: List label
description: Has a label entry that is a list.
labels:
  - - one
    - two
body:
  - type: input
    id: subject
    attributes:
      label: Subject
""",
        "must be a string",
    ),
    (
        "labels contains a mapping",
        "issue",
        """
name: Mapping label
description: Has a label entry that is a mapping.
labels:
  - key: value
body:
  - type: input
    id: subject
    attributes:
      label: Subject
""",
        "must be a string",
    ),
    (
        "body element has a null key",
        "issue",
        """
name: Null key
description: Has an element with an explicit null key.
body:
  - type: input
    ? null
    attributes:
      label: Subject
""",
        "schema",
    ),
    (
        "body is not a list",
        "issue",
        """
name: Bad body
description: The body is a string rather than a list.
body: not a list
""",
        "body",
    ),
    (
        "attributes is not a mapping",
        "issue",
        """
name: Bad attributes
description: An element whose attributes are a string.
body:
  - type: input
    id: subject
    attributes: not a mapping
""",
        "schema",
    ),
]

# (case name, YAML text, expected substring)
YAML_CASES = [
    (
        "malformed YAML",
        """
name: Broken
description: "an unterminated string
body:
  - type: input
""",
        "YAML parse error",
    ),
    (
        "duplicate YAML keys",
        """
name: First name
description: Has the same key twice.
name: Second name
body:
  - type: input
    id: subject
    attributes:
      label: Subject
""",
        "duplicate key",
    ),
    (
        "unhashable mapping key",
        """
name: Unhashable
description: Has a list as a mapping key.
? [a, b]
: value
""",
        "YAML parse error",
    ),
]

# (case name, YAML text, expected substring)
CONFIG_CASES = [
    (
        "contact link with a non-http url",
        """
blank_issues_enabled: false
contact_links:
  - name: Email us
    url: mailto:info@example.invalid
    about: Email.
""",
        "url",
    ),
    (
        "unknown top-level key",
        """
blank_issues_enabled: false
unknown_key: true
""",
        "unknown_key",
    ),
    (
        "contact link that is not a mapping",
        """
blank_issues_enabled: false
contact_links:
  - just a string
""",
        "must be a mapping",
    ),
]


def read_bytes(path):
    """Read a file and close it, instead of relying on the garbage collector."""
    with open(path, "rb") as handle:
        return handle.read()


def make_temp_repo(files=None, alternate_config_schema=None):
    """Create a temporary repository that the validator can run against."""
    temp_root = tempfile.mkdtemp()
    os.makedirs(os.path.join(temp_root, "schemas"))
    for schema_name in (
        "github-issue-forms.json",
        "github-vulnerability-report-form.json",
        "github-issue-config.json",
    ):
        shutil.copy(
            os.path.join(SCHEMA_SOURCE_DIR, schema_name),
            os.path.join(temp_root, "schemas", schema_name),
        )
    if alternate_config_schema is not None:
        config_path = os.path.join(
            temp_root, "schemas", "github-issue-config.json"
        )
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(alternate_config_schema, handle)
    for relative, content in (files or {}).items():
        path = os.path.join(temp_root, relative.replace("/", os.sep))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
    return temp_root


def run():
    failures = []
    positive = 0
    negative = 0
    behavior = 0
    skipped = 0

    # ------------------------------------------------------------------
    # Positive control cases: valid documents must produce no errors.
    # ------------------------------------------------------------------
    for name, kind, text in (
        ("valid issue form", "issue", VALID_ISSUE_FORM),
        ("valid vulnerability form", "vulnerability", VALID_VULNERABILITY_FORM),
    ):
        positive += 1
        data, error = parse_yaml_text(text)
        if error:
            failures.append(f"{name}: the fixture itself did not parse: {error}")
            continue
        schema = ISSUE_FORM_SCHEMA if kind == "issue" else VULNERABILITY_FORM_SCHEMA
        errors = validate_form_document(name, data, schema, EXPECTED_LABELS)
        if errors:
            failures.append(f"{name}: expected no errors, got {errors}")

    # A workflow's `on:` key must never be reported as a boolean key. The rule
    # is scoped to the files listed in FORM_FILES, so a workflow is checked
    # through run_checks rather than through the rule in isolation.
    positive += 1
    data, error = parse_yaml_text(WORKFLOW_WITH_ON_KEY)
    if error:
        failures.append(f"workflow with an 'on:' key: the fixture itself did not parse: {error}")
    elif True not in data:
        failures.append("workflow with an 'on:' key: the fixture no longer exercises a boolean key")
    else:
        workflow_root = make_temp_repo(
            files={".github/workflows/workflow.yml": WORKFLOW_WITH_ON_KEY}
        )
        try:
            workflow_errors, _warnings = run_checks(workflow_root)
        finally:
            shutil.rmtree(workflow_root, ignore_errors=True)
        if any(
            ".github/workflows/workflow.yml" in message and "boolean" in message
            for message in workflow_errors
        ):
            failures.append(
                "workflow with an 'on:' key: run_checks reported the workflow's 'on:' "
                f"key as a boolean-key error: {workflow_errors}"
            )

    # ------------------------------------------------------------------
    # Negative cases.
    # ------------------------------------------------------------------
    for name, kind, text, expected in FORM_CASES:
        negative += 1
        data, error = parse_yaml_text(text)
        if error:
            failures.append(f"{name}: the fixture itself did not parse: {error}")
            continue
        schema = ISSUE_FORM_SCHEMA if kind == "issue" else VULNERABILITY_FORM_SCHEMA
        errors = validate_form_document(name, data, schema, EXPECTED_LABELS)
        if not errors:
            failures.append(f"{name}: expected an error, but the validator reported none")
        elif not any(expected.lower() in message.lower() for message in errors):
            failures.append(f"{name}: expected an error containing '{expected}', got {errors}")

    for name, text, expected in YAML_CASES:
        negative += 1
        data, error = parse_yaml_text(text)
        if error is None:
            failures.append(
                f"{name}: expected a YAML parse error, but the text parsed successfully"
            )
        elif expected.lower() not in error.lower():
            failures.append(f"{name}: expected the error to mention '{expected}', got '{error}'")

    for name, text, expected in CONFIG_CASES:
        negative += 1
        data, error = parse_yaml_text(text)
        if error:
            failures.append(f"{name}: the fixture itself did not parse: {error}")
            continue
        errors = validate_config_document(name, data, ISSUE_CONFIG_SCHEMA)
        if not errors:
            failures.append(f"{name}: expected an error, but the validator reported none")
        elif not any(expected.lower() in message.lower() for message in errors):
            failures.append(f"{name}: expected an error containing '{expected}', got {errors}")

    # ------------------------------------------------------------------
    # Behavior case: the issue configuration schema is taken from the
    # repository being validated, not from a global constant.
    # ------------------------------------------------------------------
    behavior += 1
    alternate_schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://example.invalid/alternate-issue-config.json",
        "title": "Alternate issue configuration schema used only by the test suite",
        "type": "object",
        "required": ["alternate_marker"],
        "properties": {"alternate_marker": {"type": "string"}},
    }
    temp_root = make_temp_repo(
        files={
            ".github/ISSUE_TEMPLATE/config.yml": "blank_issues_enabled: false\n",
        },
        alternate_config_schema=alternate_schema,
    )
    try:
        errors, _warnings = run_checks(temp_root)
        if not any("alternate_marker" in message for message in errors):
            failures.append(
                "issue configuration schema injection: expected the alternate schema to be "
                f"used, but no error mentioned 'alternate_marker'. Errors were {errors}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    errors, _warnings = run_checks(
        os.path.abspath(os.path.join(os.path.dirname(SCHEMA_SOURCE_DIR)))
    )
    if any("alternate_marker" in message for message in errors):
        failures.append(
            "issue configuration schema injection: the real repository must not report the "
            "alternate schema's requirement"
        )

    # ------------------------------------------------------------------
    # Behavior cases: path containment.
    # ------------------------------------------------------------------
    repo_root = os.path.abspath(os.path.join(os.path.dirname(SCHEMA_SOURCE_DIR)))
    behavior += 1
    if resolve_within(repo_root, "CONTRIBUTING.md") is None:
        failures.append("path containment: a normal internal file was rejected")

    behavior += 1
    if resolve_within(repo_root, "../../../../Windows/win.ini") is not None:
        failures.append("path containment: a relative path escaping the root was accepted")

    behavior += 1
    outside = os.path.abspath(os.path.join(repo_root, "..", "..", "outside.txt"))
    if resolve_within(repo_root, outside) is not None:
        failures.append("path containment: an absolute path outside the root was accepted")

    behavior += 1
    if resolve_within(repo_root, "does-not-exist.md") is None:
        failures.append("path containment: a nonexistent internal target was rejected")

    symlink_supported = True
    symlink_reason = ""
    link_dir = None
    outside_dir = None
    try:
        link_dir = tempfile.mkdtemp()
        # The escaping target has to live outside the directory that is
        # treated as the repository root, otherwise the link is legitimate.
        outside_dir = tempfile.mkdtemp()
        outside_target = os.path.join(outside_dir, "outside.md")
        with open(outside_target, "w", encoding="utf-8") as handle:
            handle.write("# Outside\n")
        internal_target = os.path.join(link_dir, "internal.md")
        with open(internal_target, "w", encoding="utf-8") as handle:
            handle.write("# Internal\n")

        escaping_link = os.path.join(link_dir, "escape.md")
        os.symlink(outside_target, escaping_link)
        internal_link = os.path.join(link_dir, "inside.md")
        os.symlink(internal_target, internal_link)
    except (OSError, NotImplementedError, AttributeError) as exc:
        symlink_supported = False
        symlink_reason = f"{type(exc).__name__}: {exc}"
        if link_dir:
            shutil.rmtree(link_dir, ignore_errors=True)
            link_dir = None
        if outside_dir:
            shutil.rmtree(outside_dir, ignore_errors=True)
            outside_dir = None

    if symlink_supported:
        behavior += 1
        if resolve_within(link_dir, "escape.md") is not None:
            failures.append("path containment: a symlink pointing outside the root was accepted")
        behavior += 1
        if resolve_within(link_dir, "inside.md") is None:
            failures.append("path containment: a symlink pointing to an internal file was rejected")
    else:
        skipped += 2
        print(
            "  skipped 2 symlink case(s): symbolic links are not available here "
            f"({symlink_reason})"
        )

    for directory in (link_dir, outside_dir):
        if directory:
            shutil.rmtree(directory, ignore_errors=True)

    # The same rule is exercised on every platform by simulating what a
    # symbolic link resolves to, so the containment decision is covered even
    # where the account cannot create a link.
    behavior += 1
    original_realpath = os.path.realpath
    simulated_outside = os.path.abspath(os.path.join(tempfile.gettempdir(), "simulated-outside.md"))

    def simulated_realpath(path, *args, **kwargs):
        real = original_realpath(path, *args, **kwargs)
        if os.path.basename(real) == "escape.md":
            return simulated_outside
        return real

    os.path.realpath = simulated_realpath
    try:
        accepted = resolve_within(repo_root, "escape.md") is not None
    finally:
        os.path.realpath = original_realpath
    if accepted:
        failures.append("path containment: a simulated symlink escape was accepted")

    behavior += 1
    original_realpath = os.path.realpath
    simulated_inside = os.path.join(original_realpath(repo_root), "CONTRIBUTING.md")

    def simulated_internal_realpath(path, *args, **kwargs):
        real = original_realpath(path, *args, **kwargs)
        if os.path.basename(real) == "inside.md":
            return simulated_inside
        return real

    os.path.realpath = simulated_internal_realpath
    try:
        accepted = resolve_within(repo_root, "inside.md") is not None
    finally:
        os.path.realpath = original_realpath
    if not accepted:
        failures.append("path containment: a simulated symlink to an internal file was rejected")

    # ------------------------------------------------------------------
    # Behavior cases: Markdown link handling.
    # ------------------------------------------------------------------
    behavior += 1
    targets = extract_link_targets("[x](CONTRIBUTING.md?plain=1)\n")
    if len(targets) != 1:
        failures.append("markdown links: a query string link was not extracted")
    else:
        relative, anchor, query = split_link_target(targets[0])
        if relative != "CONTRIBUTING.md" or query != "plain=1" or anchor is not None:
            failures.append(
                "markdown links: query string was split incorrectly: "
                f"{relative!r} {anchor!r} {query!r}"
            )

    behavior += 1
    relative, _anchor, _query = split_link_target("my%20file.md")
    if relative != "my file.md":
        failures.append(f"markdown links: a percent-encoded target was not decoded: {relative!r}")

    behavior += 1
    relative, anchor, _query = split_link_target("<my file.md>")
    if relative != "my file.md" or anchor is not None:
        failures.append(f"markdown links: an angle-bracketed target was not handled: {relative!r}")

    behavior += 1
    targets = extract_link_targets("[x][ref]\n\n[ref]: MISSING.md\n")
    if "MISSING.md" not in targets:
        failures.append("markdown links: a reference-style link definition was not extracted")

    behavior += 1
    temp_root = make_temp_repo(files={
        "README.md": "# Root\n\n[see other](other.md#section)\n",
        "other.md": "# Other\n\n## Section\n",
    })
    try:
        _errors, warnings = run_checks(temp_root)
        if any("other.md" in message for message in warnings):
            failures.append(
                "markdown links: a document referenced only through an anchor "
                "was reported as an orphan"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo(files={
        "README.md": "# Root\n\n[x](other.md#usage-1)\n",
        "other.md": "# Other\n\n## Usage\n\n## Usage\n",
    })
    try:
        errors, _warnings = run_checks(temp_root)
        if any("anchor" in message for message in errors):
            failures.append(
                "markdown links: a link to a repeated heading was reported as a broken anchor: "
                f"{errors}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo(files={
        "README.md": "# Root\n\n```text\n[x](MISSING.md)\n```\n\n[x](MISSING.md)\n",
    })
    try:
        errors, _warnings = run_checks(temp_root)
        inside = [message for message in errors if "MISSING.md" in message]
        if len(inside) != 1:
            failures.append(
                "markdown links: a link inside a fenced code block was counted: "
                f"expected 1 error, got {inside}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo(files={
        "doc.md": (
            "# Title Here\n\n## A Heading With Punctuation!\n\n"
            "## NaaB Tech - Guide\n\n### Usage\n\n### Usage\n"
        ),
    })
    try:
        anchors = headings(os.path.join(temp_root, "doc.md"))
        expected = {
            "title-here",
            "a-heading-with-punctuation",
            "naab-tech---guide",
            "usage",
            "usage-1",
        }
        missing = expected - anchors
        if missing:
            failures.append(
                f"markdown anchors: the heading slugs {sorted(missing)} were not produced, "
                f"got {sorted(anchors)}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    disc_ok, disc_err = parse_yaml_text(
        "title: '[Idea]: '\nlabels:\n  - enhancement\n"
        "body:\n  - type: textarea\n    id: prop\n    attributes:\n      label: Proposal\n"
    )
    if disc_err or validate_discussion_document("valid-discussion.yml", disc_ok, EXPECTED_LABELS):
        failures.append(f"discussion form: valid form failed validation: {disc_err}")
    disc_bad, disc_bad_err = parse_yaml_text(
        "labels:\n  - nonexistent-label\nbody: []\n"
    )
    if disc_bad_err or not validate_discussion_document(
        "bad-discussion.yml", disc_bad, EXPECTED_LABELS
    ):
        failures.append("discussion form: invalid form was unexpectedly accepted")

    # Discussion forms must reject unsupported element types (such as upload),
    # unknown top-level keys (such as name), and elements missing attributes.
    for disc_case, disc_yaml, expected in (
        (
            "discussion form with upload element",
            "body:\n  - type: upload\n    id: files\n    attributes:\n      label: Files\n",
            "upload",
        ),
        (
            "discussion form with unknown top-level key",
            "name: Not allowed\nbody:\n  - type: textarea\n    id: topic\n"
            "    attributes:\n      label: Topic\n",
            "name",
        ),
        (
            "discussion form element missing attributes",
            "body:\n  - type: textarea\n    id: topic\n",
            "attributes",
        ),
    ):
        behavior += 1
        disc_data, disc_parse_err = parse_yaml_text(disc_yaml)
        if disc_parse_err:
            failures.append(f"{disc_case}: fixture failed to parse: {disc_parse_err}")
        else:
            disc_errors = validate_discussion_document(disc_case, disc_data, EXPECTED_LABELS)
            if not disc_errors:
                failures.append(f"{disc_case}: expected validation error, got none")
            elif not any(expected.lower() in message.lower() for message in disc_errors):
                failures.append(
                    f"{disc_case}: expected error mentioning '{expected}', got {disc_errors}"
                )

    # Nested fenced code blocks (e.g. a 3-backtick block inside a 4-backtick
    # block) must not leak links from inside the outer fence.
    behavior += 1
    nested_targets = extract_link_targets(
        "````markdown\n```text\n[a](INNER1.md)\n```\n[b](INNER2.md)\n````\n[c](OUTER.md)\n"
    )
    if nested_targets != ["OUTER.md"]:
        failures.append(
            f"markdown links: nested fenced code block leaked links: {nested_targets}"
        )

    # An inline triple-backtick code span on its own line must not open a fence
    # and swallow links that follow it.
    behavior += 1
    inline_fence_targets = extract_link_targets(
        "```inline```\n\n[after](MISSING.md)\n"
    )
    if inline_fence_targets != ["MISSING.md"]:
        failures.append(
            "markdown links: inline triple-backtick span swallowed following links: "
            f"{inline_fence_targets}"
        )

    # A whitespace-padded short form name must still fail the length rule, and
    # a checkbox option missing its label must not report a spurious 'none' error.
    behavior += 1
    padded_name_data, padded_err = parse_yaml_text(
        "name: '  a  '\ndescription: Short name.\n"
        "body:\n  - type: input\n    id: x\n    attributes:\n      label: X\n"
    )
    padded_errors = (
        []
        if padded_err
        else validate_form_document("padded.yml", padded_name_data, ISSUE_FORM_SCHEMA)
    )
    if padded_err or not any("more than 3 characters" in msg for msg in padded_errors):
        failures.append(
            f"form validation: whitespace-padded short name was accepted: {padded_errors}"
        )

    behavior += 1
    missing_label_data, missing_label_err = parse_yaml_text(
        "name: Missing option label\ndescription: Checkbox option has no label.\n"
        "body:\n  - type: checkboxes\n    id: cb\n    attributes:\n"
        "      label: Confirm\n      options:\n        - required: true\n"
    )
    missing_label_errors = (
        []
        if missing_label_err
        else validate_form_document("missing-label.yml", missing_label_data, ISSUE_FORM_SCHEMA)
    )
    if missing_label_err or any("reserved word 'none'" in msg for msg in missing_label_errors):
        failures.append(
            "form validation: missing checkbox option label triggered spurious 'none' error: "
            f"{missing_label_errors}"
        )
    if not any("'label' is a required property" in msg for msg in missing_label_errors):
        failures.append(
            "form validation: missing checkbox option label was not reported by the schema: "
            f"{missing_label_errors}"
        )

    # update_schemas.download must refuse non-HTTPS URLs.
    behavior += 1
    try:
        update_schemas.download("http://example.invalid/schema.json")
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: non-HTTPS download URL was accepted")

    # A quoted boolean-like option is a legitimate string; an out-of-range
    # dropdown default is not. A comma-delimited labels string is valid.
    behavior += 1
    comma_data, comma_err = parse_yaml_text(
        "name: Comma labels\ndescription: Uses the comma form.\nlabels: bug, enhancement\n"
        "body:\n  - type: dropdown\n    id: d\n    attributes:\n      label: D\n"
        "      default: 5\n      options: [\"yes\", \"on\"]\n"
    )
    comma_errors = (
        []
        if comma_err
        else validate_form_document("comma.yml", comma_data, ISSUE_FORM_SCHEMA, EXPECTED_LABELS)
    )
    if comma_err or any("must be a list" in msg for msg in comma_errors):
        failures.append(f"form validation: comma-delimited labels were rejected: {comma_errors}")
    if comma_err or not any("out of range" in msg for msg in comma_errors):
        failures.append(
            f"form validation: out-of-range dropdown default was accepted: {comma_errors}"
        )
    if comma_err or any("boolean" in msg for msg in comma_errors):
        failures.append(
            f"form validation: quoted boolean-like options were rejected: {comma_errors}"
        )

    # Markdown link extraction must follow the rendered document: footnotes
    # and code are not links, balanced parentheses and nested brackets are.
    behavior += 1
    link_cases = (
        ("Text[^1]\n\n[^1]: Note text\n\n[real](REAL.md)\n", ["REAL.md"]),
        ("`[x](MISSING.md)` and [y](OK.md)\n", ["OK.md"]),
        ("# Title\n\n    [x](CODE.md)\n\n[y](OK.md)\n", ["OK.md"]),
        ("[x](docs/file_(1).md)\n", ["docs/file_(1).md"]),
        ("[a [b] c](MISSING.md)\n", ["MISSING.md"]),
        ("\\[not](missing.md) [yes](OK.md)\n", ["OK.md"]),
        ('<a href="page.md">x</a> <img src="img.png">\n', ["page.md", "img.png"]),
        ('<a data-href="no.md" href="page.md">x</a> <img data-src="no.png">\n', ["page.md"]),
        ("`foo ``` bar` and [y](OK.md) and `other`\n", ["OK.md"]),
        ("\\` and [y](OK.md) and `other`\n", ["OK.md"]),
        ("`unclosed\n\n[y](OK.md) and `other`\n", ["OK.md"]),
        ("![alt](missing.png)\n", ["missing.png"]),
    )
    for markdown_text, expected_targets in link_cases:
        actual_targets = extract_link_targets(markdown_text)
        if actual_targets != expected_targets:
            failures.append(
                "markdown links: "
                f"{markdown_text!r} produced {actual_targets}, expected {expected_targets}"
            )
    if split_link_target("//example.com/page.md") != (None, None, None):
        failures.append("markdown links: a protocol-relative URL was treated as a repository file")

    # Heading anchors must match GitHub for Setext, indented and closed ATX
    # headings, rendered link text, and percent-encoded fragments.
    behavior += 1
    anchors_root = make_temp_repo()
    try:
        doc_path = os.path.join(anchors_root, "doc.md")
        with open(doc_path, "w", encoding="utf-8") as handle:
            handle.write(
                "Setext Title\n============\n\n  ## Indented ATX\n\n"
                "## Closed ##\n\n## [Link](x) Heading\n\n> ## Quoted Heading\n\n"
                "## Using &lt;T&gt;\n\n"
                "Not a heading\n```bash\necho hi\n```\n---\n"
            )
        anchors = headings(doc_path)
        for expected_anchor in (
            "setext-title",
            "indented-atx",
            "closed",
            "link-heading",
            "quoted-heading",
            "using-t",
        ):
            if expected_anchor not in anchors:
                failures.append(
                    f"heading anchors: '{expected_anchor}' missing from {sorted(anchors)}"
                )
        if "not-a-heading" in anchors:
            failures.append(
                "heading anchors: paragraph before code block and '---' became a Setext heading"
            )
    finally:
        shutil.rmtree(anchors_root, ignore_errors=True)
    for encoded_target in ("doc.md#%C3%BCber", "#%C3%BCber"):
        _path, fragment, _query = split_link_target(encoded_target)
        if fragment != "\u00fcber":
            failures.append(
                f"heading anchors: {encoded_target!r} decoded fragment to {fragment!r}"
            )

    # Malformed content must be reported, never crash the run: deeply nested
    # YAML and invalid UTF-8 files.
    behavior += 1
    _data, deep_err = parse_yaml_text("[" * 2000 + "]" * 2000)
    if _data is not None or not deep_err or "too deeply" not in deep_err:
        failures.append(f"yaml parsing: deep nesting was not reported cleanly: {deep_err!r}")
    utf8_root = make_temp_repo(files={"README.md": "# Root\n", "bad.md": "# Placeholder\n"})
    try:
        with open(os.path.join(utf8_root, "bad.md"), "wb") as handle:
            handle.write(b"# Title \xff\xfe\n")
        utf8_errors, _warnings = run_checks(utf8_root)
        utf8_reported = any(
            "bad.md" in message and "could not be read" in message for message in utf8_errors
        )
        if not utf8_reported:
            failures.append(
                f"file reading: invalid UTF-8 was not reported per-file: {utf8_errors}"
            )
    finally:
        shutil.rmtree(utf8_root, ignore_errors=True)

    # Schema derivation must refuse a weakened shape instead of KeyError or
    # a silently duplicated branch.
    behavior += 1
    weakened = {
        "definitions": {
            "type": {"enum": ["checkboxes", "dropdown", "input", "markdown", "textarea"]},
            "form_item": {
                "allOf": [
                    {"if": {"properties": {"type": {"const": kind}}}}
                    for kind in ("input", "textarea", "input", "dropdown", "checkboxes")
                ]
            },
        },
        "properties": {"name": {}, "description": {}, "body": {}},
    }
    try:
        update_schemas.derive_vulnerability_schema(weakened)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: a duplicated element branch was accepted")
    try:
        update_schemas.apply_min_length_patch(
            {
                "definitions": {
                    "validations": {"properties": {}},
                    "form_item": {
                        "allOf": [
                            {"if": {"properties": {"type": {"const": "input"}}}},
                            {"if": {"properties": {"type": {"const": "textarea"}}}},
                        ]
                    },
                }
            }
        )
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: a branch without a validations block was accepted")

    # Downloads follow redirects only inside the confined HTTPS hosts.
    behavior += 1
    handler = update_schemas._ConfinedRedirectHandler()
    for target, allowed in (
        ("http://www.schemastore.org/x.json", False),
        ("https://example.invalid/x.json", False),
        ("https://www.schemastore.org/x.json", True),
    ):
        probe_request = _urllib_request.Request("https://www.schemastore.org/start.json")
        try:
            redirected = handler.redirect_request(
                probe_request, None, 302, "Found", {}, target
            )
        except update_schemas.UpdateError:
            redirected = None
            accepted = False
        else:
            accepted = redirected is not None
        if accepted != allowed:
            failures.append(
                f"schema refresh: redirect to {target} accepted={accepted}, want {allowed}"
            )

    # An oversized download is refused instead of being read into memory
    # without bound.
    behavior += 1

    class _OversizeResponse:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def geturl(self):
            return "https://www.schemastore.org/big.json"

        def read(self, _size=-1):
            return b"x" * 100

    class _FakeOpener:
        def open(self, _request, timeout=60):
            return _OversizeResponse()

    original_build_opener = update_schemas.urllib.request.build_opener
    original_max = update_schemas.MAX_DOWNLOAD_BYTES
    update_schemas.urllib.request.build_opener = lambda *_handlers: _FakeOpener()
    update_schemas.MAX_DOWNLOAD_BYTES = 8
    try:
        update_schemas.download("https://www.schemastore.org/big.json")
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: an oversized download was accepted")
    finally:
        update_schemas.urllib.request.build_opener = original_build_opener
        update_schemas.MAX_DOWNLOAD_BYTES = original_max

    # Truncated HTTP reads must turn into UpdateError instead of escaping as
    # an unhandled HTTPException.
    behavior += 1

    class _TruncatedResponse:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def geturl(self):
            return "https://www.schemastore.org/truncated.json"

        def read(self, _size=-1):
            raise _http_client.IncompleteRead(b"partial")

    class _TruncatedOpener:
        def open(self, _request, timeout=60):
            return _TruncatedResponse()

    update_schemas.urllib.request.build_opener = lambda *_handlers: _TruncatedOpener()
    try:
        update_schemas.download("https://www.schemastore.org/truncated.json")
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: IncompleteRead was not converted to UpdateError")
    finally:
        update_schemas.urllib.request.build_opener = original_build_opener

    # Downloads are read in chunks under an overall deadline, so a slow or
    # never-ending body cannot hold the refresh open indefinitely.
    behavior += 1

    class _ChunkedResponse:
        headers = {}

        def __init__(self, chunks):
            self._chunks = list(chunks)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def geturl(self):
            return "https://www.schemastore.org/chunked.json"

        def read(self, _size=-1):
            return self._chunks.pop(0) if self._chunks else b""

    class _ChunkedOpener:
        def __init__(self, chunks):
            self._chunks = chunks

        def open(self, _request, timeout=60):
            return _ChunkedResponse(self._chunks)

    original_build_opener = update_schemas.urllib.request.build_opener
    original_deadline = update_schemas.DOWNLOAD_DEADLINE_SECONDS
    try:
        update_schemas.urllib.request.build_opener = (
            lambda *_handlers: _ChunkedOpener([b"ab", b"cd", b"ef"])
        )
        joined = update_schemas.download("https://www.schemastore.org/chunked.json")
        if joined != b"abcdef":
            failures.append(f"schema refresh: chunked download wrong: {joined!r}")
        update_schemas.urllib.request.build_opener = (
            lambda *_handlers: _ChunkedOpener([b"x"] * 100)
        )
        update_schemas.DOWNLOAD_DEADLINE_SECONDS = -1
        try:
            update_schemas.download("https://www.schemastore.org/slow.json")
        except update_schemas.UpdateError as exc:
            if "time limit" not in str(exc):
                failures.append(f"schema refresh: deadline error wrong: {exc!r}")
        else:
            failures.append("schema refresh: an expired download deadline was accepted")
    finally:
        update_schemas.urllib.request.build_opener = original_build_opener
        update_schemas.DOWNLOAD_DEADLINE_SECONDS = original_deadline

    # ------------------------------------------------------------------
    # Behavior cases: file discovery rejects links that leave the repository.
    # ------------------------------------------------------------------
    discovery_root = make_temp_repo(files={
        "README.md": "# Root\n",
        "docs/normal.md": "# Normal\n",
        ".github/ISSUE_TEMPLATE/forms.yml": (
            "name: Form\ndescription: A form.\nbody:\n  - type: input\n    id: x\n"
            "    attributes:\n      label: X\n"
        ),
    })
    outside_root = tempfile.mkdtemp()
    with open(os.path.join(outside_root, "external.md"), "w", encoding="utf-8") as handle:
        handle.write("# External\n")
    with open(os.path.join(outside_root, "external.yml"), "w", encoding="utf-8") as handle:
        handle.write("name: External\n")

    symlink_cases = []
    try:
        os.symlink(os.path.join(outside_root, "external.md"),
                    os.path.join(discovery_root, "external.md"))
        os.symlink(os.path.join(outside_root, "external.yml"),
                    os.path.join(discovery_root, "external.yml"))
        os.symlink(os.path.join(discovery_root, "docs", "normal.md"),
                    os.path.join(discovery_root, "internal.md"))
        os.symlink(os.path.join(discovery_root, "docs", "normal.md"),
                    os.path.join(discovery_root, "alias.md"))
        os.symlink(os.path.join(outside_root, "missing.md"),
                    os.path.join(discovery_root, "broken.md"))
        os.makedirs(os.path.join(discovery_root, "linkdir"))
        os.symlink(os.path.join(discovery_root, "docs"),
                    os.path.join(discovery_root, "linkdir", "docs"))
        symlink_cases = ["external_md", "external_yml", "internal_md", "alias_md",
                          "broken_md", "linkdir", "required_symlink"]
    except (OSError, NotImplementedError, AttributeError) as exc:
        skipped += 6
        print(f"  skipped 6 discovery symlink case(s): symbolic links are not available here "
              f"({type(exc).__name__}: {exc})")

    behavior += 1
    venv_root = make_temp_repo(
        files={
            "README.md": "# Root\n",
            ".venv/lib/site.md": "# Virtualenv\n",
            "venv/lib/site.yml": "key: value\n",
        }
    )
    try:
        md_found, _ = repo_files(venv_root, (".md",))
        yml_found, _ = repo_files(venv_root, (".yml",))
        if any(".venv" in name for _p, name in md_found) or any(
            "venv" in name for _p, name in yml_found
        ):
            failures.append(
                f"file discovery: virtualenv directories were not excluded: {md_found}, {yml_found}"
            )
    finally:
        shutil.rmtree(venv_root, ignore_errors=True)

    behavior += 1
    files, rejected = repo_files(discovery_root, (".md",))
    names = {display for _path, display in files}
    if "docs/normal.md" not in names:
        failures.append(
            "file discovery: a normal Markdown file was not found, "
            f"got {sorted(names)}"
        )

    behavior += 1
    files, rejected = repo_files(discovery_root, (".yml",))
    names = {display for _path, display in files}
    if ".github/ISSUE_TEMPLATE/forms.yml" not in names:
        failures.append(f"file discovery: a normal YAML file was not found, got {sorted(names)}")

    if symlink_cases:
        behavior += 1
        files, rejected = repo_files(discovery_root, (".md",))
        names = {display for _path, display in files}
        rejected_names = {name for name, _reason in rejected}
        if "external.md" in names:
            failures.append("file discovery: an external Markdown symlink entered the inventory")
        if "external.md" not in rejected_names:
            failures.append(
                f"file discovery: the external Markdown symlink was not reported, got {rejected}"
            )

        behavior += 1
        files, rejected = repo_files(discovery_root, (".yml",))
        names = {display for _path, display in files}
        rejected_names = {name for name, _reason in rejected}
        if "external.yml" in names:
            failures.append("file discovery: an external YAML symlink entered the inventory")
        if "external.yml" not in rejected_names:
            failures.append(
                f"file discovery: the external YAML symlink was not reported, got {rejected}"
            )

        behavior += 1
        files, rejected = repo_files(discovery_root, (".md",))
        names = {display for _path, display in files}
        if "internal.md" not in names:
            failures.append("file discovery: an internal Markdown symlink was not accepted")
        if "alias.md" not in names:
            failures.append("file discovery: a second internal symlink was not accepted")

        behavior += 1
        files, rejected = repo_files(discovery_root, (".md",))
        rejected_names = {name for name, _reason in rejected}
        if "broken.md" not in rejected_names:
            failures.append(
                f"file discovery: a symlink with a missing target was not reported, got {rejected}"
            )

        behavior += 1
        files, rejected = repo_files(discovery_root, (".md",))
        names = {display for _path, display in files}
        if "linkdir/docs/normal.md" not in names:
            failures.append(
                "file discovery: a symlinked directory inside the repository was not followed, "
                f"got {sorted(names)}"
            )

        behavior += 1
        # A required file that is a symlink outside the repository must be
        # reported as unusable rather than accepted.
        os.symlink(os.path.join(outside_root, "external.md"),
                    os.path.join(discovery_root, "REQUIRED.md"))
        ok, reason = required_file_status(discovery_root, "REQUIRED.md")
        if ok or "outside" not in reason:
            failures.append(
                f"required file: an external symlink was accepted, got {(ok, reason)}"
            )

    shutil.rmtree(discovery_root, ignore_errors=True)
    shutil.rmtree(outside_root, ignore_errors=True)

    # The content behind an external symlink must never be read by the
    # validator. A file whose content would break YAML parsing proves it.
    outside_root = tempfile.mkdtemp()
    with open(os.path.join(outside_root, "poison.yml"), "w", encoding="utf-8") as handle:
        handle.write("name: POISON-MARKER\ndescription: [unclosed\n")
    discovery_root = make_temp_repo(files={"README.md": "# Root\n"})
    try:
        os.symlink(os.path.join(outside_root, "poison.yml"),
                    os.path.join(discovery_root, "poison.yml"))
        behavior += 1
        _files, rejected = repo_files(discovery_root, (".yml",))
        rejected_names = {name for name, _reason in rejected}
        if "poison.yml" not in rejected_names:
            failures.append(
                f"file discovery: an external symlink was not rejected, got {rejected}"
            )
        errors, _warnings = run_checks(discovery_root)
        if any("POISON-MARKER" in message for message in errors):
            failures.append("file discovery: the content behind an external symlink was read")
    except (OSError, NotImplementedError, AttributeError):
        skipped += 1
        print("  skipped 1 external-content case(s): symbolic links are not available here")
    shutil.rmtree(discovery_root, ignore_errors=True)
    shutil.rmtree(outside_root, ignore_errors=True)

    # ------------------------------------------------------------------
    # Behavior cases: nothing outside the repository is read or listed.
    # ------------------------------------------------------------------
    marker = "EXTERNAL-SCHEMA-MARKER"
    external_schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://example.invalid/external.json",
        "title": marker,
        "type": "object",
    }
    outside_root = tempfile.mkdtemp()
    with open(os.path.join(outside_root, "external.json"), "w", encoding="utf-8") as handle:
        json.dump(external_schema, handle)
    with open(os.path.join(outside_root, "external-only.yml"), "w", encoding="utf-8") as handle:
        handle.write("name: External only\ndescription: External.\nbody: []\n")

    def repo_with_schemas():
        """Build a repository whose schemas directory holds the real schemas."""
        root = make_temp_repo()
        for name in (
            "github-issue-forms.json",
            "github-vulnerability-report-form.json",
            "github-issue-config.json",
        ):
            shutil.copy(
                os.path.join(SCHEMA_SOURCE_DIR, name),
                os.path.join(root, "schemas", name),
            )
        return root

    def schema_mentions_marker(root):
        """True when the schema the validator would use carries the marker."""
        try:
            schemas = load_schemas(root)
        except SystemExit:
            return False
        return any(
            marker in json.dumps(schema) for schema in schemas.values()
        )

    symlinks_available = True
    symlink_reason = ""
    try:
        probe = tempfile.mkdtemp()
        os.symlink(os.path.join(outside_root, "external.json"),
                    os.path.join(probe, "probe.json"))
        shutil.rmtree(probe, ignore_errors=True)
    except (OSError, NotImplementedError, AttributeError) as exc:
        symlinks_available = False
        symlink_reason = f"{type(exc).__name__}: {exc}"

    behavior += 1
    # Normal repository paths: everything resolves and is read.
    plain_root = repo_with_schemas()
    try:
        schemas = load_schemas(plain_root)
        if set(schemas) != {"issue_form", "vulnerability_form", "issue_config"}:
            failures.append(
                "path containment: a normal repository did not yield the "
                f"three schemas, got {sorted(schemas)}"
            )
    except SystemExit as exc:
        failures.append(f"path containment: a normal repository was rejected: {exc}")
    finally:
        shutil.rmtree(plain_root, ignore_errors=True)

    if symlinks_available:
        behavior += 1
        # An external schemas directory symlink must never be read.
        root = make_temp_repo()
        shutil.rmtree(os.path.join(root, "schemas"))
        os.symlink(outside_root, os.path.join(root, "schemas"))
        try:
            load_schemas(root)
        except SystemExit:
            pass
        else:
            failures.append("path containment: an external schemas directory symlink was read")
        if schema_mentions_marker(root):
            failures.append("path containment: the external schema content was read")
        shutil.rmtree(root, ignore_errors=True)

        behavior += 1
        # An external individual schema symlink must never be read.
        root = repo_with_schemas()
        os.remove(os.path.join(root, "schemas", "github-issue-forms.json"))
        os.symlink(os.path.join(outside_root, "external.json"),
                   os.path.join(root, "schemas", "github-issue-forms.json"))
        try:
            load_schemas(root)
        except SystemExit:
            pass
        else:
            failures.append("path containment: an external schema symlink was read")
        if schema_mentions_marker(root):
            failures.append("path containment: the external schema content was read")
        shutil.rmtree(root, ignore_errors=True)

        behavior += 1
        # A nested parent symlink must not smuggle an external directory in.
        root = make_temp_repo()
        shutil.rmtree(os.path.join(root, "schemas"))
        os.makedirs(os.path.join(root, "internal"))
        os.symlink(outside_root, os.path.join(root, "internal", "schemas"))
        os.symlink(os.path.join(root, "internal", "schemas"), os.path.join(root, "schemas"))
        try:
            load_schemas(root)
        except SystemExit:
            pass
        else:
            failures.append("path containment: a nested parent symlink was read")
        if schema_mentions_marker(root):
            failures.append("path containment: the external schema content was read")
        shutil.rmtree(root, ignore_errors=True)

        behavior += 1
        # An internal schemas directory symlink is legitimate.
        root = make_temp_repo()
        internal = os.path.join(root, "real-schemas")
        shutil.copytree(os.path.join(root, "schemas"), internal)
        shutil.rmtree(os.path.join(root, "schemas"))
        os.symlink(internal, os.path.join(root, "schemas"))
        try:
            schemas = load_schemas(root)
            if set(schemas) != {"issue_form", "vulnerability_form", "issue_config"}:
                failures.append("path containment: an internal schemas symlink did not resolve")
        except SystemExit as exc:
            failures.append(f"path containment: an internal schemas symlink was rejected: {exc}")
        shutil.rmtree(root, ignore_errors=True)

        behavior += 1
        # An internal file symlink is legitimate.
        root = repo_with_schemas()
        os.remove(os.path.join(root, "schemas", "github-issue-forms.json"))
        os.symlink(os.path.join(root, "schemas", "github-issue-config.json"),
                   os.path.join(root, "schemas", "github-issue-forms.json"))
        try:
            load_schemas(root)
        except SystemExit as exc:
            failures.append(f"path containment: an internal file symlink was rejected: {exc}")
        shutil.rmtree(root, ignore_errors=True)

        behavior += 1
        # A symlink whose target does not exist is reported, not followed.
        root = repo_with_schemas()
        os.remove(os.path.join(root, "schemas", "github-issue-forms.json"))
        os.symlink(os.path.join(root, "schemas", "absent.json"),
                   os.path.join(root, "schemas", "github-issue-forms.json"))
        try:
            load_schemas(root)
        except SystemExit as exc:
            if "broken link" not in str(exc):
                failures.append(
                    f"path containment: a missing symlink target was not reported as such: {exc}"
                )
        else:
            failures.append("path containment: a symlink with a missing target was accepted")
        shutil.rmtree(root, ignore_errors=True)

        behavior += 1
        # An external issue template directory must never be listed.
        root = make_temp_repo()
        template_dir = os.path.join(root, ".github", "ISSUE_TEMPLATE")
        os.makedirs(template_dir, exist_ok=True)
        shutil.rmtree(template_dir)
        os.symlink(outside_root, template_dir)
        errors, _warnings = run_checks(root)
        if not any("ISSUE_TEMPLATE" in message for message in errors):
            failures.append(
                "path containment: an external issue template directory was not reported"
            )
        if any("external-only.yml" in message for message in errors):
            failures.append(
                "path containment: an external issue template file was enumerated"
            )
        shutil.rmtree(root, ignore_errors=True)
    else:
        skipped += 7
        print(f"  skipped 7 containment symlink case(s): symbolic links are not available here "
              f"({symlink_reason})")

    behavior += 1
    # The same decisions, reached without a real symbolic link, so they are
    # covered on every platform.
    original_realpath = os.path.realpath
    original_islink = os.path.islink
    simulated_root = make_temp_repo()
    simulated_outside = os.path.join(outside_root, "external.json")
    simulated_link = os.path.join(simulated_root, "schemas", "github-issue-forms.json")

    def simulated_realpath(path, *args, **kwargs):
        real = original_realpath(path, *args, **kwargs)
        if os.path.abspath(real) == os.path.abspath(simulated_link):
            return simulated_outside
        return real

    def simulated_islink(path):
        if os.path.abspath(path) == os.path.abspath(simulated_link):
            return True
        return original_islink(path)

    os.path.realpath = simulated_realpath
    os.path.islink = simulated_islink
    try:
        try:
            load_schemas(simulated_root)
        except SystemExit:
            rejected = True
        else:
            rejected = False
    finally:
        os.path.realpath = original_realpath
        os.path.islink = original_islink
    if not rejected:
        failures.append(
            "path containment: a simulated external schema symlink was not rejected"
        )
    shutil.rmtree(simulated_root, ignore_errors=True)
    shutil.rmtree(outside_root, ignore_errors=True)

    # ------------------------------------------------------------------
    # Behavior cases: the schema refresh is transactional.
    # ------------------------------------------------------------------
    good_downloads = {
        name: read_bytes(os.path.join(SCHEMA_SOURCE_DIR, name))
        for name in ("github-issue-forms.json", "github-issue-config.json")
    }
    for name in update_schemas.UPSTREAM_THIRD_PARTY:
        good_downloads[name] = b"placeholder"

    behavior += 1
    broken = dict(good_downloads)
    broken["github-issue-forms.json"] = b"{ this is not json"
    try:
        update_schemas.build_artifacts(broken)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: invalid upstream JSON was accepted")

    behavior += 1
    not_a_schema = dict(good_downloads)
    not_a_schema["github-issue-config.json"] = b'{"type": 12}'
    try:
        update_schemas.build_artifacts(not_a_schema)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: a document that is not a JSON Schema was accepted")

    behavior += 1
    try:
        update_schemas.build_artifacts({"github-issue-forms.json": b"{}"})
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: a missing download was accepted")

    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {"a.json": b'{"a": 1}\n', "b.json": b'{"b": 2}\n'}
        staging = os.path.join(temp_root, "staging")
        os.makedirs(staging)
        update_schemas.stage_artifacts(artifacts, staging)
        with open(os.path.join(staging, "b.json"), "wb") as handle:
            handle.write(b'{"tampered": true}\n')
        try:
            update_schemas.verify_staged(artifacts, staging)
        except update_schemas.UpdateError:
            pass
        else:
            failures.append("schema refresh: a tampered staged file was not detected")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    downloads = {
        name: read_bytes(os.path.join(SCHEMA_SOURCE_DIR, name))
        for name in ("github-issue-forms.json", "github-issue-config.json")
    }
    for name in update_schemas.UPSTREAM_THIRD_PARTY:
        downloads[name] = read_bytes(
            os.path.join(SCHEMA_SOURCE_DIR, name.replace("/", os.sep))
        )
    rebuilt = update_schemas.build_artifacts(downloads)
    for name in (
        "github-issue-forms.json",
        "github-issue-config.json",
        "github-vulnerability-report-form.json",
    ):
        with open(os.path.join(SCHEMA_SOURCE_DIR, name), "rb") as handle:
            current = handle.read()
        if rebuilt[name] != current:
            failures.append(
                f"schema refresh: rebuilding {name} did not reproduce the vendored file"
            )

    def stage_for(temp_root, artifacts):
        staging = os.path.join(temp_root, "staging")
        os.makedirs(staging, exist_ok=True)
        update_schemas.stage_artifacts(artifacts, staging)
        return staging

    def seed_target(temp_root, artifacts, original=b'{"original": true}\n'):
        target_dir = os.path.join(temp_root, "target")
        os.makedirs(target_dir, exist_ok=True)
        for name in artifacts:
            path = os.path.join(target_dir, name.replace("/", os.sep))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(original)
        return target_dir

    def inject_restore_failure():
        """Return the original copy2 and a version that fails on a restore."""
        original = shutil.copy2

        def failing(source, destination, *args, **kwargs):
            if update_schemas.BACKUP_DIR_NAME in str(source):
                raise OSError("injected restore failure")
            return original(source, destination, *args, **kwargs)

        return original, failing

    def inject_promotion_failure(fail_at):
        original_replace = os.replace
        state = {"count": 0, "failed": False}

        def failing_replace(source, destination, *args, **kwargs):
            state["count"] += 1
            if state["count"] == fail_at and not state["failed"]:
                state["failed"] = True
                raise OSError("injected promotion failure")
            return original_replace(source, destination, *args, **kwargs)

        return original_replace, failing_replace

    # Failure on the second promotion, and on a later one.
    for fail_at, label in ((2, "the second promotion"), (4, "a subsequent promotion")):
        behavior += 1
        temp_root = make_temp_repo()
        try:
            artifacts = {f"f{i}.json": f'{{"v": {i}}}\n'.encode() for i in range(5)}
            target_dir = seed_target(temp_root, artifacts)
            staging = stage_for(temp_root, artifacts)
            original_replace, failing_replace = inject_promotion_failure(fail_at)
            os.replace = failing_replace
            try:
                update_schemas.promote(artifacts, staging, target_dir, temp_root)
            except OSError:
                pass
            else:
                failures.append(f"schema refresh: the injected failure at {label} did not raise")
            finally:
                os.replace = original_replace
            for name in artifacts:
                with open(os.path.join(target_dir, name), "rb") as handle:
                    content = handle.read()
                if content != b'{"original": true}\n':
                    failures.append(
                        f"schema refresh: rollback after a failure at {label} did not "
                        f"restore {name}"
                    )
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    # Failure while restoring one backup, and while restoring several.
    for promote_count, label in ((2, "one backup"), (4, "multiple backups")):
        behavior += 1
        temp_root = make_temp_repo()
        try:
            artifacts = {f"f{i}.json": f'{{"v": {i}}}\n'.encode() for i in range(5)}
            target_dir = seed_target(temp_root, artifacts)
            staging = stage_for(temp_root, artifacts)
            backup_root = os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME)

            original_replace, failing_replace = inject_promotion_failure(promote_count + 1)
            original_copy2, failing_copy2 = inject_restore_failure()

            os.replace = failing_replace
            shutil.copy2 = failing_copy2
            raised = None
            try:
                update_schemas.promote(artifacts, staging, target_dir, temp_root)
            except Exception as exc:
                raised = exc
            finally:
                os.replace = original_replace
                shutil.copy2 = original_copy2

            if not isinstance(raised, update_schemas.RollbackError):
                failures.append(
                    f"schema refresh: a failure while restoring {label} did not raise "
                    f"RollbackError, got {raised!r}"
                )
            elif update_schemas.BACKUP_DIR_NAME not in str(raised):
                failures.append(
                    f"schema refresh: the recovery location was not reported for {label}: {raised}"
                )
            # The critical assertion: a backup that could not be restored is
            # never deleted, because it is the only recoverable copy.
            survivors = []
            for name in artifacts:
                for dirpath, _dirnames, filenames in os.walk(backup_root):
                    if name in filenames:
                        survivors.append((name, os.path.join(dirpath, name)))
                        break
            if not survivors:
                failures.append(
                    "schema refresh: the recoverable copies were destroyed after a failed "
                    f"rollback of {label}"
                )
            for name, backup in survivors:
                with open(backup, "rb") as handle:
                    content = handle.read()
                if content != b'{"original": true}\n':
                    failures.append(
                        f"schema refresh: the surviving backup for {name} is not the original file"
                    )
            # Recovery after a failed rollback: the surviving backup restores
            # the original file.
            if survivors:
                name, backup = survivors[0]
                target = os.path.join(target_dir, name)
                with open(backup, "rb") as handle:
                    original_bytes = handle.read()
                with open(target, "wb") as handle:
                    handle.write(original_bytes)
                with open(target, "rb") as handle:
                    if handle.read() != b'{"original": true}\n':
                        failures.append(
                            "schema refresh: recovery after a failed rollback did not "
                            f"restore {name}"
                        )
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    # A rollback failure for an artifact that had no original backup.
    #
    # The artifact that the update created has no original copy, so there is
    # no backup for it and nothing to restore. The failure must be reported
    # as a residual file that is left in place, and never as a recoverable
    # copy, and no reported path may end in "None".
    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {
            "new.json": b'{"v": 0}\n',
            "backed-up.json": b'{"v": 1}\n',
            "failing.json": b'{"v": 2}\n',
        }
        target_dir = os.path.join(temp_root, "target")
        os.makedirs(target_dir, exist_ok=True)
        # "new.json" is deliberately absent from the target directory.
        for name in ("backed-up.json", "failing.json"):
            with open(os.path.join(target_dir, name), "wb") as handle:
                handle.write(b'{"original": true}\n')
        staging = stage_for(temp_root, artifacts)
        backup_root = os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME)

        original_replace = os.replace
        original_copy2 = shutil.copy2
        original_remove = os.remove
        state = {"promotions": 0}

        def failing_replace(source, destination, *args, **kwargs):
            state["promotions"] += 1
            # The third promotion fails, after the new file and the file that
            # has an original copy have both been promoted.
            if state["promotions"] == 3:
                raise OSError("injected promotion failure")
            return original_replace(source, destination, *args, **kwargs)

        def failing_copy2(source, destination, *args, **kwargs):
            # The restore of the original copy fails.
            if update_schemas.BACKUP_DIR_NAME in str(source):
                raise OSError("injected restore failure")
            return original_copy2(source, destination, *args, **kwargs)

        def failing_remove(path, *args, **kwargs):
            # The removal of the newly created file fails.
            if os.path.basename(str(path)) == "new.json":
                raise OSError("injected removal failure")
            return original_remove(path, *args, **kwargs)

        os.replace = failing_replace
        shutil.copy2 = failing_copy2
        os.remove = failing_remove
        raised = None
        stderr_buffer = _io.StringIO()
        try:
            with contextlib.redirect_stderr(stderr_buffer):
                update_schemas.promote(artifacts, staging, target_dir, temp_root)
        except Exception as exc:
            raised = exc
        finally:
            os.replace = original_replace
            shutil.copy2 = original_copy2
            os.remove = original_remove

        stderr_text = stderr_buffer.getvalue()
        new_target = os.path.join(target_dir, "new.json")

        if not isinstance(raised, update_schemas.RollbackError):
            failures.append(
                "schema refresh: a rollback failure without an original backup did not "
                f"raise RollbackError, got {raised!r}"
            )
        else:
            message = str(raised)
            # No recovery path may be reported as "None".
            if "None" in message or "None" in stderr_text:
                failures.append(
                    "schema refresh: the rollback report named a recovery path of None: "
                    f"{message!r} / {stderr_text!r}"
                )
            # The newly created artifact is a residual file, not a backed-up
            # one, and that has to be said explicitly.
            if "did not exist before the update" not in message:
                failures.append(
                    "schema refresh: the rollback report did not say that the newly created "
                    f"file had no original backup: {message!r}"
                )
            if "no original backup for them" not in message:
                failures.append(
                    "schema refresh: the rollback report did not separate the residual files "
                    f"from the recoverable ones: {message!r}"
                )
            # The residual file is named with its exact path.
            if f"new.json at {new_target}" not in message:
                failures.append(
                    "schema refresh: the rollback report did not name the newly created file "
                    f"that was left behind: {message!r}"
                )
            # No backup path may be reported for an artifact that had none.
            if f"new.json at {backup_root}" in message:
                failures.append(
                    "schema refresh: the rollback report named a backup for an artifact that "
                    f"had no original copy: {message!r}"
                )
            # The line that reports the new artifact must not call it a
            # recoverable copy.
            for line in stderr_text.splitlines():
                if "new.json" in line and "recoverable copy" in line:
                    failures.append(
                        "schema refresh: the newly created artifact was reported as a "
                        f"recoverable copy: {line!r}"
                    )
            if "no original backup for it" not in stderr_text:
                failures.append(
                    "schema refresh: the report did not say that the newly created artifact "
                    f"has no original backup: {stderr_text!r}"
                )
            # The genuine recoverable backup is reported with its exact path.
            surviving = []
            for dirpath, _dirnames, filenames in os.walk(backup_root):
                for name in filenames:
                    if name == "backed-up.json":
                        surviving.append(os.path.join(dirpath, name))
            if not surviving:
                failures.append(
                    "schema refresh: the original backup of an existing artifact was "
                    "destroyed after a failed rollback"
                )
            else:
                backup_path = surviving[0]
                with open(backup_path, "rb") as handle:
                    if handle.read() != b'{"original": true}\n':
                        failures.append(
                            "schema refresh: the surviving backup is not the original file"
                        )
                if backup_path not in message:
                    failures.append(
                        "schema refresh: the exact path of the recoverable backup was not "
                        f"reported: {message!r}"
                    )
                if backup_path not in stderr_text:
                    failures.append(
                        "schema refresh: the exact path of the recoverable backup was not "
                        f"reported: {stderr_text!r}"
                    )
            # The residual file is still there, so that it can be found and
            # removed by hand.
            if not os.path.exists(new_target):
                failures.append(
                    "schema refresh: the newly created artifact was reported as a residual "
                    "file, but it is no longer there"
                )

            # The command line has to describe the same mixed situation.
            original_refresh = update_schemas.refresh

            def failing_refresh():
                raise raised

            cli_buffer = _io.StringIO()
            orig_argv = sys.argv
            try:
                sys.argv = ["update_schemas.py"]
                update_schemas.refresh = failing_refresh
                with contextlib.redirect_stderr(cli_buffer):
                    exit_code = update_schemas.main()
            finally:
                sys.argv = orig_argv
                update_schemas.refresh = original_refresh
            cli_text = cli_buffer.getvalue()
            if exit_code == 0:
                failures.append(
                    "schema refresh: an incomplete rollback did not fail the command"
                )
            if "INCOMPLETE" not in cli_text:
                failures.append(
                    f"schema refresh: an incomplete rollback was not reported as such: {cli_text!r}"
                )
            if "nothing was changed" in cli_text:
                failures.append(
                    "schema refresh: an incomplete rollback claimed that nothing "
                    f"changed: {cli_text!r}"
                )
            # The command line must not claim that every affected file can be
            # restored from the recovery directory.
            if "Restore the" in cli_text:
                failures.append(
                    "schema refresh: the command line still claims that every affected file "
                    f"can be restored from the recovery directory: {cli_text!r}"
                )
            if "inspected and removed by hand" not in cli_text:
                failures.append(
                    "schema refresh: the command line does not mention the files that were "
                    f"left behind: {cli_text!r}"
                )
            if "no original backup" not in cli_text:
                failures.append(
                    "schema refresh: the command line does not report that an affected file "
                    f"has no original backup: {cli_text!r}"
                )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # A rollback failure for an artifact whose original backup has
    # disappeared.
    #
    # The artifact existed before the promotion and its backup was created,
    # but the backup is gone by the time the rollback starts. The original
    # content cannot be restored, and removing the promoted file would not
    # restore it either, so the promoted file must be left in place.
    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {
            "missing-backup.json": b'{"v": 0}\n',
            "kept-backup.json": b'{"v": 1}\n',
            "failing.json": b'{"v": 2}\n',
        }
        target_dir = os.path.join(temp_root, "target")
        os.makedirs(target_dir, exist_ok=True)
        for name in artifacts:
            with open(os.path.join(target_dir, name), "wb") as handle:
                handle.write(b'{"original": true}\n')
        staging = stage_for(temp_root, artifacts)
        backup_root = os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME)

        original_replace = os.replace
        original_copy2 = shutil.copy2
        state = {"promotions": 0, "backup_existed": False, "backup_bytes": b""}
        recorded_backups = {}

        def patched_copy2(source, destination, *args, **kwargs):
            source_text = str(source)
            destination_text = str(destination)
            if update_schemas.BACKUP_DIR_NAME in source_text:
                # A restore: the original copy cannot be put back in place.
                raise OSError("injected restore failure")
            if update_schemas.BACKUP_DIR_NAME in destination_text:
                # A backup: the original content is being copied aside.
                recorded_backups[os.path.basename(destination_text)] = destination_text
            return original_copy2(source, destination, *args, **kwargs)

        def patched_replace(source, destination, *args, **kwargs):
            state["promotions"] += 1
            if state["promotions"] == 3:
                # The third promotion fails, after the first two succeeded.
                raise OSError("injected promotion failure")
            result = original_replace(source, destination, *args, **kwargs)
            if state["promotions"] == 1:
                # The first artifact has been promoted and its backup has
                # been created. The backup then disappears, before the
                # rollback begins.
                backup_path = recorded_backups.get("missing-backup.json")
                if backup_path and os.path.exists(backup_path):
                    with open(backup_path, "rb") as handle:
                        state["backup_bytes"] = handle.read()
                    state["backup_existed"] = True
                    os.remove(backup_path)
            return result

        os.replace = patched_replace
        shutil.copy2 = patched_copy2
        raised = None
        stderr_buffer = _io.StringIO()
        try:
            with contextlib.redirect_stderr(stderr_buffer):
                update_schemas.promote(artifacts, staging, target_dir, temp_root)
        except Exception as exc:
            raised = exc
        finally:
            os.replace = original_replace
            shutil.copy2 = original_copy2

        stderr_text = stderr_buffer.getvalue()
        missing_target = os.path.join(target_dir, "missing-backup.json")

        # The test has to prove that the backup existed before it vanished.
        if not state["backup_existed"]:
            failures.append(
                "schema refresh: the backup of the missing-backup artifact did not exist "
                "before it disappeared"
            )
        if state["backup_bytes"] != b'{"original": true}\n':
            failures.append(
                "schema refresh: the backup that disappeared was not the original file"
            )

        if not isinstance(raised, update_schemas.RollbackError):
            failures.append(
                "schema refresh: a rollback with a missing original backup did not raise "
                f"RollbackError, got {raised!r}"
            )
        else:
            message = str(raised)
            recoverable_sentence = ""
            missing_sentence = ""
            new_sentence = ""
            for sentence in message.split(". "):
                if "the original copies are recoverable" in sentence:
                    recoverable_sentence = sentence
                elif "the original backup of these files is missing" in sentence:
                    missing_sentence = sentence
                elif "did not exist before the update" in sentence:
                    new_sentence = sentence
            # The artifact is classified as missing, not as recoverable and
            # not as a newly created file.
            if "missing-backup.json" not in missing_sentence:
                failures.append(
                    "schema refresh: the artifact whose original backup disappeared was not "
                    f"reported as missing: {message!r}"
                )
            if "missing-backup.json" in recoverable_sentence:
                failures.append(
                    "schema refresh: the artifact whose original backup disappeared was "
                    f"reported as recoverable: {message!r}"
                )
            if "missing-backup.json" in new_sentence:
                failures.append(
                    "schema refresh: the artifact whose original backup disappeared was "
                    f"reported as a newly created file: {message!r}"
                )
            # The original content must not be claimed to be recoverable.
            if "cannot be restored" not in missing_sentence:
                failures.append(
                    "schema refresh: the report does not say that the original content "
                    f"cannot be restored: {message!r}"
                )
            # No recovery path may be reported as "None".
            if "None" in message or "None" in stderr_text:
                failures.append(
                    "schema refresh: the rollback report named a recovery path of None: "
                    f"{message!r} / {stderr_text!r}"
                )
            # The promoted file is left in place, because deleting it would
            # not restore the original.
            if not os.path.exists(missing_target):
                failures.append(
                    "schema refresh: the promoted file was deleted although its original "
                    "backup was missing"
                )
            else:
                with open(missing_target, "rb") as handle:
                    if handle.read() != b'{"v": 0}\n':
                        failures.append(
                            "schema refresh: the promoted file was changed although its "
                            "original backup was missing"
                        )
            # The exact target path is reported.
            if f"missing-backup.json at {missing_target}" not in message:
                failures.append(
                    "schema refresh: the exact target path of the artifact whose original "
                    f"backup disappeared was not reported: {message!r}"
                )
            # The report says that the original backup is missing.
            if "the original backup of missing-backup.json is missing" not in stderr_text:
                failures.append(
                    "schema refresh: the report did not say that the original backup is "
                    f"missing: {stderr_text!r}"
                )
            if "cannot be restored" not in stderr_text:
                failures.append(
                    "schema refresh: the report did not say that the original content "
                    f"cannot be restored: {stderr_text!r}"
                )
            # The other original backup survives, unchanged, and is reported.
            surviving = []
            for dirpath, _dirnames, filenames in os.walk(backup_root):
                for name in filenames:
                    if name == "kept-backup.json":
                        surviving.append(os.path.join(dirpath, name))
            if not surviving:
                failures.append(
                    "schema refresh: the original backup of the other artifact was destroyed "
                    "after a failed rollback"
                )
            else:
                backup_path = surviving[0]
                with open(backup_path, "rb") as handle:
                    if handle.read() != b'{"original": true}\n':
                        failures.append(
                            "schema refresh: the surviving backup is not the original file"
                        )
                if backup_path not in message:
                    failures.append(
                        "schema refresh: the exact path of the recoverable backup was not "
                        f"reported: {message!r}"
                    )
            # The transaction directory must not be cleaned up while the
            # rollback is incomplete.
            transaction_dirs = [
                os.path.join(dirpath, name)
                for dirpath, dirnames, _files in os.walk(backup_root)
                for name in dirnames
            ]
            if not transaction_dirs:
                failures.append(
                    "schema refresh: the transaction recovery directory was cleaned up "
                    "although the rollback was incomplete"
                )

            # The command line has to describe the missing backup as well.
            original_refresh = update_schemas.refresh

            def failing_refresh():
                raise raised

            cli_buffer = _io.StringIO()
            orig_argv = sys.argv
            try:
                sys.argv = ["update_schemas.py"]
                update_schemas.refresh = failing_refresh
                with contextlib.redirect_stderr(cli_buffer):
                    exit_code = update_schemas.main()
            finally:
                sys.argv = orig_argv
                update_schemas.refresh = original_refresh
            cli_text = cli_buffer.getvalue()
            if exit_code == 0:
                failures.append(
                    "schema refresh: an incomplete rollback did not fail the command"
                )
            if "INCOMPLETE" not in cli_text:
                failures.append(
                    f"schema refresh: an incomplete rollback was not reported as such: {cli_text!r}"
                )
            if "nothing was changed" in cli_text:
                failures.append(
                    "schema refresh: an incomplete rollback claimed that nothing "
                    f"changed: {cli_text!r}"
                )
            if "original backup is missing" not in cli_text:
                failures.append(
                    "schema refresh: the command line does not describe the missing original "
                    f"backup: {cli_text!r}"
                )
            if "cannot be restored" not in cli_text:
                failures.append(
                    "schema refresh: the command line does not say that the original content "
                    f"cannot be restored: {cli_text!r}"
                )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # A failure while removing the backups after a successful promotion is
    # reported but does not fail the promotion.
    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {f"f{i}.json": f'{{"v": {i}}}\n'.encode() for i in range(3)}
        target_dir = seed_target(temp_root, artifacts)
        staging = stage_for(temp_root, artifacts)
        original_remove = os.remove

        def failing_remove(path, *args, **kwargs):
            if update_schemas.BACKUP_DIR_NAME in str(path):
                raise OSError("injected cleanup failure")
            return original_remove(path, *args, **kwargs)

        os.remove = failing_remove
        try:
            update_schemas.promote(artifacts, staging, target_dir, temp_root)
        except Exception as exc:
            failures.append(f"schema refresh: a backup cleanup failure failed the promotion: {exc}")
        finally:
            os.remove = original_remove
        for index, name in enumerate(sorted(artifacts)):
            with open(os.path.join(target_dir, name), "rb") as handle:
                content = handle.read()
            if content != f'{{"v": {index}}}\n'.encode():
                failures.append(f"schema refresh: the promotion did not write {name}")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # A completely successful refresh leaves no temporary or backup files.
    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {f"f{i}.json": f'{{"v": {i}}}\n'.encode() for i in range(3)}
        target_dir = seed_target(temp_root, artifacts)
        staging = stage_for(temp_root, artifacts)
        update_schemas.promote(artifacts, staging, target_dir, temp_root)
        leftovers = []
        for dirpath, _dirnames, filenames in os.walk(target_dir):
            for name in filenames:
                if update_schemas.BACKUP_DIR_NAME in dirpath or name.endswith(".naabtech-restore"):
                    leftovers.append(os.path.join(dirpath, name))
        if leftovers:
            failures.append(
                f"schema refresh: a successful refresh left files behind: {leftovers}"
            )
        if os.path.exists(os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME)):
            failures.append(
                "schema refresh: the backup directory survived a completely successful refresh"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # ------------------------------------------------------------------
    # Behavior cases: a preserved recovery copy survives a later update.
    # ------------------------------------------------------------------
    def transaction_dirs(target_dir):
        root = os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME)
        if not os.path.isdir(root):
            return []
        return sorted(
            os.path.join(root, name)
            for name in os.listdir(root)
            if name.startswith(update_schemas.TRANSACTION_PREFIX)
        )

    def failed_transaction(temp_root, artifacts, target_dir, original):
        """Run a promotion whose rollback also fails, and return the backups."""
        staging = stage_for(temp_root, artifacts)
        original_replace, failing_replace = inject_promotion_failure(2)
        original_copy2 = shutil.copy2

        def failing_copy2(source, destination, *args, **kwargs):
            if update_schemas.BACKUP_DIR_NAME in str(source):
                raise OSError("injected restore failure")
            return original_copy2(source, destination, *args, **kwargs)

        os.replace = failing_replace
        shutil.copy2 = failing_copy2
        try:
            update_schemas.promote(artifacts, staging, target_dir, temp_root)
        except Exception:
            pass
        finally:
            os.replace = original_replace
            shutil.copy2 = original_copy2
        preserved = {}
        for directory in transaction_dirs(target_dir):
            for name in artifacts:
                candidate = os.path.join(directory, name)
                if os.path.exists(candidate):
                    preserved[candidate] = read_bytes(candidate)
        return preserved

    behavior += 1
    # A failed rollback leaves a recovery copy, and a later transaction must not
    # overwrite it.
    temp_root = make_temp_repo()
    try:
        artifacts = {"f0.json": b'{"v": 0}\n', "f1.json": b'{"v": 1}\n'}
        target_dir = seed_target(temp_root, artifacts, original=b"ORIGINAL-CONTENT\n")

        first_backups = failed_transaction(temp_root, artifacts, target_dir, b"ORIGINAL-CONTENT\n")
        if not first_backups:
            failures.append("schema refresh: the recovery copy was not preserved")
        first_dirs = transaction_dirs(target_dir)
        if len(first_dirs) != 1:
            failures.append(
                f"schema refresh: expected one transaction directory, got {first_dirs}"
            )

        # A second failed transaction gets its own directory and leaves the
        # earlier recovery copy alone.
        second_backups = failed_transaction(temp_root, artifacts, target_dir, b"ORIGINAL-CONTENT\n")
        second_dirs = transaction_dirs(target_dir)
        if len(second_dirs) < 2:
            failures.append(
                f"schema refresh: two failed transactions left {len(second_dirs)} directories"
            )
        if len(second_dirs) <= len(first_dirs):
            failures.append(
                "schema refresh: the second transaction did not create its own directory"
            )
        for path, content in first_backups.items():
            if not os.path.exists(path):
                failures.append(
                    f"schema refresh: the earlier recovery copy {path} was deleted"
                )
                continue
            with open(path, "rb") as handle:
                if handle.read() != content:
                    failures.append(
                        f"schema refresh: the earlier recovery copy {path} was overwritten"
                    )
        for path, content in second_backups.items():
            with open(path, "rb") as handle:
                if handle.read() != content:
                    failures.append(
                        f"schema refresh: the recovery copy {path} is not the original"
                    )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    # Two failed transactions keep two independent recovery copies.
    temp_root = make_temp_repo()
    try:
        artifacts = {"f0.json": b'{"v": 0}\n', "f1.json": b'{"v": 1}\n'}
        target_dir = seed_target(temp_root, artifacts, original=b"ORIGINAL-CONTENT\n")
        first_backups = failed_transaction(
            temp_root, artifacts, target_dir, b"ORIGINAL-CONTENT\n")
        second_backups = failed_transaction(
            temp_root, artifacts, target_dir, b"ORIGINAL-CONTENT\n")
        directories = transaction_dirs(target_dir)
        if len(directories) < 2:
            failures.append(
                f"schema refresh: two failed transactions left {len(directories)} directories"
            )
        for mapping in (first_backups, second_backups):
            for path, content in mapping.items():
                if not os.path.exists(path):
                    failures.append(
                        f"schema refresh: the recovery copy {path} was deleted"
                    )
                    continue
                with open(path, "rb") as handle:
                    if handle.read() != content:
                        failures.append(
                            f"schema refresh: the recovery copy {path} was overwritten"
                        )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    # A successful transaction after an earlier failed one leaves the earlier
    # recovery copy alone.
    temp_root = make_temp_repo()
    try:
        artifacts = {"f0.json": b'{"v": 0}\n', "f1.json": b'{"v": 1}\n'}
        target_dir = seed_target(temp_root, artifacts, original=b"ORIGINAL-CONTENT\n")
        failed_transaction(temp_root, artifacts, target_dir, b"ORIGINAL-CONTENT\n")

        earlier = transaction_dirs(target_dir)
        preserved = {}
        for directory in earlier:
            candidate = os.path.join(directory, "f0.json")
            if os.path.exists(candidate):
                preserved[candidate] = read_bytes(candidate)
        if not preserved:
            failures.append(
                "schema refresh: the earlier failed transaction left no recovery copy"
            )

        second_artifacts = {"f0.json": b'{"v": 7}\n'}
        second_staging = stage_for(temp_root, second_artifacts)
        update_schemas.promote(second_artifacts, second_staging, target_dir, temp_root)
        for path, content in preserved.items():
            if not os.path.exists(path):
                failures.append(
                    f"schema refresh: a successful transaction deleted the recovery copy {path}"
                )
                continue
            with open(path, "rb") as handle:
                if handle.read() != content:
                    failures.append(
                        "schema refresh: a successful transaction overwrote the "
                        f"recovery copy {path}"
                    )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    # A concurrent refresh is refused while the lock is held.
    temp_root = make_temp_repo()
    try:
        lock_path = update_schemas.acquire_update_lock(temp_root, temp_root)
        try:
            update_schemas.acquire_update_lock(temp_root, temp_root)
        except update_schemas.UpdateError:
            pass
        else:
            failures.append("schema refresh: a concurrent refresh was not refused")
        finally:
            update_schemas.release_update_lock(lock_path)
        if os.path.exists(lock_path):
            failures.append("schema refresh: the lock file was not released")
        # The lock can be taken again once it has been released.
        again = update_schemas.acquire_update_lock(temp_root, temp_root)
        update_schemas.release_update_lock(again)
        # Releasing a lock whose file now belongs to another refresh (the
        # stale-lock remedy, taken by a second refresh) must not delete it.
        owned = update_schemas.acquire_update_lock(temp_root, temp_root)
        with open(owned, "w", encoding="utf-8") as handle:
            handle.write("pid=999999\ntoken=someone-else\n")
        update_schemas.release_update_lock(owned)
        if not os.path.exists(owned):
            failures.append(
                "schema refresh: releasing a replaced lock deleted another refresh's lock"
            )
        else:
            os.remove(owned)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    # A successful promotion with the real nested artifact layout leaves no
    # staging file, restore file, backup file, or empty transaction directory.
    temp_root = make_temp_repo()
    try:
        artifacts = {
            "github-issue-forms.json": b'{"v": 1}\n',
            "third-party/LICENSE-Apache-2.0.txt": b"license\n",
            "third-party/NOTICE-SchemaStore.txt": b"notice\n",
        }
        target_dir = seed_target(temp_root, artifacts, original=b"ORIGINAL\n")
        staging = stage_for(temp_root, artifacts)
        update_schemas.promote(artifacts, staging, target_dir, temp_root)

        leftovers = []
        for dirpath, dirnames, filenames in os.walk(target_dir):
            for name in filenames:
                if (update_schemas.BACKUP_DIR_NAME in dirpath
                        or name.endswith(".naabtech-restore")
                        or name.endswith(".tmp")):
                    leftovers.append(os.path.join(dirpath, name))
            for name in dirnames:
                if name.startswith(update_schemas.TRANSACTION_PREFIX):
                    leftovers.append(os.path.join(dirpath, name))
        if leftovers:
            failures.append(
                f"schema refresh: a successful nested promotion left files behind: {leftovers}"
            )
        backup_root = os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME)
        if os.path.exists(backup_root):
            failures.append(
                "schema refresh: the backup root survived a completely successful promotion"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


    # ------------------------------------------------------------------
    # Behavior cases: the layout tree in the README stays accurate.
    # ------------------------------------------------------------------
    behavior += 1
    temp_root = make_temp_repo()
    try:

        def layout_tree_for(root):
            """Build a tree that lists every file and directory under root."""
            lines = []

            def walk(directory, depth):
                entries = sorted(os.listdir(directory))
                directories = [
                    name for name in entries
                    if os.path.isdir(os.path.join(directory, name))
                    and name not in ("__pycache__", ".git", "node_modules")
                    and not name.startswith(".staging-")
                    and not name.startswith(".naabtech-")
                ]
                files = [name for name in entries if name not in directories]
                everything = sorted(directories) + sorted(files)
                for index, name in enumerate(everything):
                    last = index == len(everything) - 1
                    marker = "\u2514\u2500\u2500 " if last else "\u251c\u2500\u2500 "
                    path = os.path.join(directory, name)
                    if os.path.isdir(path):
                        lines.append("    " * depth + marker + name + "/")
                        walk(path, depth + 1)
                    else:
                        lines.append("    " * depth + marker + name)

            walk(root, 0)
            return "```text\n" + "\n".join(lines) + "\n```\n"

        os.makedirs(os.path.join(temp_root, "docs"), exist_ok=True)
        with open(os.path.join(temp_root, "docs", "guide.md"), "w", encoding="utf-8") as handle:
            handle.write("A guide.\n")
        with open(os.path.join(temp_root, "README.md"), "w", encoding="utf-8") as handle:
            handle.write("# Test\n\n" + layout_tree_for(temp_root))
        errors, _warnings = run_checks(temp_root)
        tree_errors = [message for message in errors if "layout tree" in message]
        if tree_errors:
            failures.append(
                f"layout tree: an accurate tree was reported as wrong: {tree_errors}"
            )

        # A file that is not in the tree is reported.
        with open(os.path.join(temp_root, "docs", "extra.md"), "w", encoding="utf-8") as handle:
            handle.write("An extra file.\n")
        errors, _warnings = run_checks(temp_root)
        if not any("does not list docs/extra.md" in message for message in errors):
            failures.append(
                "layout tree: a file that is not in the tree was not reported"
            )

        # A path in the tree that does not exist is reported.
        tree = layout_tree_for(temp_root)
        tree = tree.replace(
            "\u2514\u2500\u2500 guide.md", "\u2514\u2500\u2500 missing.md"
        )
        with open(os.path.join(temp_root, "README.md"), "w", encoding="utf-8") as handle:
            handle.write("# Test\n\n" + tree)
        errors, _warnings = run_checks(temp_root)
        if not any("lists docs/missing.md" in message for message in errors):
            failures.append(
                "layout tree: a path in the tree that does not exist was not reported"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # ------------------------------------------------------------------
    # Behavior cases: the schema updater stays inside the repository.
    # ------------------------------------------------------------------
    updater_symlinks = True
    updater_symlink_reason = ""
    try:
        updater_probe = tempfile.mkdtemp()
        os.symlink(os.path.join(updater_probe, "target"), os.path.join(updater_probe, "link"))
        shutil.rmtree(updater_probe, ignore_errors=True)
    except (OSError, NotImplementedError, AttributeError) as exc:
        updater_symlinks = False
        updater_symlink_reason = f"{type(exc).__name__}: {exc}"

    if updater_symlinks:
        sentinel_bytes = b"EXTERNAL-SENTINEL-CONTENT\n"

        def sentinel_tree():
            """A directory outside the repository holding a sentinel file."""
            outside = tempfile.mkdtemp()
            with open(os.path.join(outside, "sentinel.bin"), "wb") as handle:
                handle.write(sentinel_bytes)
            return outside

        def outside_is_untouched(outside):
            """The sentinel must be byte-for-byte unchanged."""
            path = os.path.join(outside, "sentinel.bin")
            if not os.path.exists(path):
                return False, "sentinel.bin was removed"
            with open(path, "rb") as handle:
                if handle.read() != sentinel_bytes:
                    return False, "sentinel.bin was overwritten"
            return True, ""

        def schema_repo():
            """A repository-shaped tree with a real schemas directory."""
            root = make_temp_repo()
            for name in (
                "github-issue-forms.json",
                "github-vulnerability-report-form.json",
                "github-issue-config.json",
            ):
                shutil.copy(
                    os.path.join(SCHEMA_SOURCE_DIR, name),
                    os.path.join(root, "schemas", name),
                )
            os.makedirs(os.path.join(root, "schemas", "third-party"), exist_ok=True)
            return root

        def updater_artifacts():
            return {
                "github-issue-forms.json": b'{"v": 1}\n',
                "third-party/NOTICE-SchemaStore.txt": b"notice\n",
            }

        def no_external_content_copied(root):
            """No file inside the repository may hold the sentinel content.

            A symbolic link is not followed. A link still points at the
            external file; it is not a copy of it, and the file behind it is
            not part of the repository.
            """
            stray = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [
                    name
                    for name in dirnames
                    if not os.path.islink(os.path.join(dirpath, name))
                ]
                for name in filenames:
                    path = os.path.join(dirpath, name)
                    if os.path.islink(path):
                        continue
                    try:
                        with open(path, "rb") as handle:
                            if handle.read() == sentinel_bytes:
                                stray.append(path)
                    except OSError:
                        continue
            return stray

        def outside_entries(outside):
            """The names that exist in the external directory."""
            return sorted(os.listdir(outside))

        # 1. A schemas directory that points outside the repository.
        behavior += 1
        outside = sentinel_tree()
        root = schema_repo()
        try:
            shutil.rmtree(os.path.join(root, "schemas"))
            os.symlink(outside, os.path.join(root, "schemas"))
            try:
                update_schemas.canonical_schema_dir(root)
            except update_schemas.UpdateError:
                pass
            else:
                failures.append(
                    "schema updater: a schemas directory pointing outside the "
                    "repository was accepted"
                )
            # Even if the first check were bypassed, the lock must not be
            # created in the external directory either.
            try:
                update_schemas.acquire_update_lock(os.path.join(root, "schemas"), root)
            except update_schemas.UpdateError:
                pass
            else:
                failures.append(
                    "schema updater: an update lock was taken in a schemas directory "
                    "pointing outside the repository"
                )
            ok, detail = outside_is_untouched(outside)
            if not ok:
                failures.append(f"schema updater: the external sentinel was touched: {detail}")
            # No lock, staging, backup or restore file may appear outside.
            entries = outside_entries(outside)
            if entries != ["sentinel.bin"]:
                failures.append(
                    f"schema updater: files were written outside the repository: {entries}"
                )
            stray = no_external_content_copied(root)
            if stray:
                failures.append(
                    f"schema updater: external content was copied into the repository: {stray}"
                )
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # 2. A schemas/third-party directory that points outside the repository.
        behavior += 1
        outside = sentinel_tree()
        root = schema_repo()
        try:
            shutil.rmtree(os.path.join(root, "schemas", "third-party"))
            os.symlink(outside, os.path.join(root, "schemas", "third-party"))
            target_dir = os.path.join(root, "schemas")
            staging = os.path.join(root, "staging")
            os.makedirs(staging, exist_ok=True)
            artifacts = updater_artifacts()
            update_schemas.stage_artifacts(artifacts, staging)
            try:
                update_schemas.promote(artifacts, staging, target_dir, root)
            except update_schemas.UpdateError:
                pass
            else:
                failures.append(
                    "schema updater: a third-party directory pointing outside the repository "
                    "was accepted"
                )
            ok, detail = outside_is_untouched(outside)
            if not ok:
                failures.append(f"schema updater: the external sentinel was touched: {detail}")
            stray = no_external_content_copied(root)
            if stray:
                failures.append(
                    f"schema updater: external content was copied into the repository: {stray}"
                )
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # 3. A backup directory that points outside the repository.
        behavior += 1
        outside = sentinel_tree()
        root = schema_repo()
        try:
            target_dir = os.path.join(root, "schemas")
            staging = os.path.join(root, "staging")
            os.makedirs(staging, exist_ok=True)
            artifacts = updater_artifacts()
            update_schemas.stage_artifacts(artifacts, staging)
            os.symlink(outside, os.path.join(target_dir, update_schemas.BACKUP_DIR_NAME))
            try:
                update_schemas.promote(artifacts, staging, target_dir, root)
            except update_schemas.UpdateError:
                pass
            else:
                failures.append(
                    "schema updater: a backup directory pointing outside the "
                    "repository was accepted"
                )
            ok, detail = outside_is_untouched(outside)
            if not ok:
                failures.append(f"schema updater: the external sentinel was touched: {detail}")
            stray = no_external_content_copied(root)
            if stray:
                failures.append(
                    f"schema updater: external content was copied into the repository: {stray}"
                )
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # 4. An artifact target that is itself a symbolic link pointing outside.
        behavior += 1
        outside = sentinel_tree()
        root = schema_repo()
        try:
            target_dir = os.path.join(root, "schemas")
            staging = os.path.join(root, "staging")
            os.makedirs(staging, exist_ok=True)
            artifacts = updater_artifacts()
            update_schemas.stage_artifacts(artifacts, staging)
            os.remove(os.path.join(target_dir, "github-issue-forms.json"))
            os.symlink(
                os.path.join(outside, "sentinel.bin"),
                os.path.join(target_dir, "github-issue-forms.json"),
            )
            try:
                update_schemas.promote(artifacts, staging, target_dir, root)
            except update_schemas.UpdateError:
                pass
            else:
                failures.append(
                    "schema updater: an artifact target pointing outside the "
                    "repository was accepted"
                )
            ok, detail = outside_is_untouched(outside)
            if not ok:
                failures.append(f"schema updater: the external sentinel was touched: {detail}")
            stray = no_external_content_copied(root)
            if stray:
                failures.append(
                    f"schema updater: external content was copied into the repository: {stray}"
                )
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # 5. An internal symbolic link is still handled consistently.
        behavior += 1
        root = schema_repo()
        try:
            target_dir = os.path.join(root, "schemas")
            staging = os.path.join(root, "staging")
            os.makedirs(staging, exist_ok=True)
            artifacts = updater_artifacts()
            update_schemas.stage_artifacts(artifacts, staging)
            internal = os.path.join(target_dir, "internal-copy.json")
            shutil.copy(os.path.join(target_dir, "github-issue-config.json"), internal)
            os.remove(os.path.join(target_dir, "github-issue-forms.json"))
            os.symlink(internal, os.path.join(target_dir, "github-issue-forms.json"))
            update_schemas.promote(artifacts, staging, target_dir, root)
            with open(os.path.join(target_dir, "github-issue-forms.json"), "rb") as handle:
                if handle.read() != b'{"v": 1}\n':
                    failures.append(
                        "schema updater: an internal symbolic link target was not replaced"
                    )
        except update_schemas.UpdateError as exc:
            failures.append(f"schema updater: an internal symbolic link was rejected: {exc}")
        finally:
            shutil.rmtree(root, ignore_errors=True)
    else:
        skipped += 5
        print(f"  skipped 5 updater containment case(s): symbolic links are not available here "
              f"({updater_symlink_reason})")

    # ------------------------------------------------------------------
    # Behavior case: a failed rollback is reported as such.
    # ------------------------------------------------------------------
    behavior += 1
    original_refresh = update_schemas.refresh

    def failing_refresh():
        raise update_schemas.RollbackError(
            "promotion failed (injected) and 1 file(s) could not be restored: f0.json. "
            "Recoverable copies are kept in /tmp/transaction-abc123"
        )

    update_schemas.refresh = failing_refresh
    orig_argv = sys.argv
    try:
        sys.argv = ["update_schemas.py"]
        buffer = _io.StringIO()
        with contextlib.redirect_stderr(buffer):
            exit_code = update_schemas.main()
    finally:
        sys.argv = orig_argv
        update_schemas.refresh = original_refresh
    stderr_text = buffer.getvalue()
    if exit_code == 0:
        failures.append("schema updater: an incomplete rollback did not fail the command")
    if "INCOMPLETE" not in stderr_text:
        failures.append(
            f"schema updater: an incomplete rollback was not reported as such: {stderr_text!r}"
        )
    if "transaction-abc123" not in stderr_text:
        failures.append(
            f"schema updater: the recovery directory was not reported: {stderr_text!r}"
        )
    if "f0.json" not in stderr_text:
        failures.append(
            f"schema updater: the affected artifact was not reported: {stderr_text!r}"
        )
    if "nothing was changed" in stderr_text:
        failures.append(
            f"schema updater: an incomplete rollback claimed that nothing changed: {stderr_text!r}"
        )

    # The generic failure handler must not claim anything about the state of
    # the filesystem either.
    def failing_refresh_generic():
        raise update_schemas.UpdateError("injected generic failure")

    update_schemas.refresh = failing_refresh_generic
    orig_argv = sys.argv
    try:
        sys.argv = ["update_schemas.py"]
        buffer = _io.StringIO()
        with contextlib.redirect_stderr(buffer):
            exit_code = update_schemas.main()
    finally:
        sys.argv = orig_argv
        update_schemas.refresh = original_refresh
    stderr_text = buffer.getvalue()
    if exit_code == 0:
        failures.append("schema updater: a generic failure did not fail the command")
    if "nothing was changed" in stderr_text:
        failures.append(
            f"schema updater: the generic handler claimed that nothing changed: {stderr_text!r}"
        )

    # The schema updater CLI must reject unknown arguments without starting a
    # refresh, and --help must not start one either.
    behavior += 1
    refresh_calls = []
    original_refresh = update_schemas.refresh

    def recording_refresh(root=None):
        refresh_calls.append(root)
        return {}

    orig_argv = sys.argv
    try:
        update_schemas.refresh = recording_refresh
        for bad_argv in (["update_schemas.py", "--bogus"], ["update_schemas.py", "--dry-run"],
                         ["update_schemas.py", "-h", "extra"]):
            sys.argv = bad_argv
            err_buf = _io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                bad_exit = update_schemas.main()
            if bad_exit != 2 or "usage:" not in err_buf.getvalue():
                failures.append(
                    f"schema updater CLI: arguments {bad_argv} gave exit={bad_exit} "
                    f"stderr={err_buf.getvalue()!r}, expected usage with exit 2"
                )
        sys.argv = ["update_schemas.py", "--help"]
        out_buf = _io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            help_exit = update_schemas.main()
        if help_exit != 0 or "usage:" not in out_buf.getvalue():
            failures.append("schema updater CLI: --help did not print usage with exit 0")
    finally:
        sys.argv = orig_argv
        update_schemas.refresh = original_refresh
    if refresh_calls:
        failures.append("schema updater CLI: a refresh ran for rejected or help arguments")

    # Releasing a lock must never delete a lock this process does not own:
    # neither a planted foreign lock nor its own lock after the file was
    # truncated (a second refresh may have created it but not written yet).
    behavior += 1
    temp_root = make_temp_repo()
    try:
        owned = update_schemas.acquire_update_lock(temp_root, temp_root)
        with open(owned, "w", encoding="utf-8") as handle:
            handle.write("")
        update_schemas.release_update_lock(owned)
        if not os.path.exists(owned):
            failures.append("schema refresh: releasing a truncated lock deleted the file")
        else:
            os.remove(owned)
        planted = os.path.join(temp_root, update_schemas.LOCK_FILE_NAME)
        with open(planted, "w", encoding="utf-8") as handle:
            handle.write("pid=999999\ntoken=someone-else\n")
        update_schemas.release_update_lock(planted)
        if not os.path.exists(planted):
            failures.append("schema refresh: releasing an unacquired lock deleted it")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # Malformed redirect and download URLs are refused as UpdateError, never
    # as a bare ValueError from URL parsing.
    behavior += 1
    handler = update_schemas._ConfinedRedirectHandler()
    probe_request = _urllib_request.Request("https://www.schemastore.org/start.json")
    for bad_url in ("https://[::1/bad", "https://www.schemastore.org:bad/x.json",
                    "https://www.schemastore.org:99999/x.json"):
        try:
            handler.redirect_request(probe_request, None, 302, "Found", {}, bad_url)
        except update_schemas.UpdateError:
            pass
        except Exception as exc:  # noqa: BLE001
            failures.append(f"schema refresh: redirect to {bad_url} raised {exc!r}")
        else:
            failures.append(f"schema refresh: redirect to {bad_url} was accepted")
    try:
        update_schemas.download("https://[::1/bad")
    except update_schemas.UpdateError:
        pass
    except Exception as exc:  # noqa: BLE001
        failures.append(f"schema refresh: malformed download URL raised {exc!r}")
    else:
        failures.append("schema refresh: malformed download URL was accepted")

    # The patch and derivation steps fail loudly when the upstream schema loses
    # the structures they depend on, instead of inventing replacements.
    behavior += 1
    try:
        update_schemas.apply_min_length_patch(
            {"definitions": {"form_item": {"allOf": []}}}
        )
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: a missing validations definition was accepted")
    minimal_schema = {
        "definitions": {
            "type": {
                "enum": ["checkboxes", "dropdown", "input", "markdown", "textarea"]
            },
            "form_item": {
                "allOf": [
                    {"if": {"properties": {"type": {"const": kind}}}}
                    for kind in (
                        "checkboxes", "dropdown", "input", "markdown", "textarea")
                ]
            },
        },
        "properties": {"name": {}, "description": {}, "body": {}},
    }
    try:
        update_schemas.derive_vulnerability_schema(minimal_schema)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append(
            "schema refresh: a schema without additionalProperties=false was accepted"
        )

    # A backup copy that fails part way leaves no partial file behind.
    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {"f0.json": b'{"v": 0}\n', "f1.json": b'{"v": 1}\n'}
        target_dir = seed_target(temp_root, artifacts)
        staging = stage_for(temp_root, artifacts)
        original_copy2 = shutil.copy2

        def partial_copy2(source, destination, *args, **kwargs):
            if update_schemas.BACKUP_DIR_NAME in str(destination):
                with open(destination, "wb") as handle:
                    handle.write(b"PARTIAL")
                raise OSError("injected partial backup failure")
            return original_copy2(source, destination, *args, **kwargs)

        shutil.copy2 = partial_copy2
        try:
            update_schemas.promote(artifacts, staging, target_dir, temp_root)
        except OSError:
            pass
        else:
            failures.append("schema refresh: a partial backup failure did not raise")
        finally:
            shutil.copy2 = original_copy2
        leftovers = []
        for dirpath, _dirnames, filenames in os.walk(target_dir):
            if update_schemas.BACKUP_DIR_NAME in dirpath:
                leftovers.extend(os.path.join(dirpath, name) for name in filenames)
        if leftovers:
            failures.append(f"schema refresh: a partial backup was left behind: {leftovers}")
        for name in artifacts:
            with open(os.path.join(target_dir, name), "rb") as handle:
                if handle.read() != b'{"original": true}\n':
                    failures.append(f"schema refresh: {name} changed after a partial backup")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # A rollback restore must not clobber a pre-existing file that happens
    # to sit at the old predictable restore path.
    behavior += 1
    temp_root = make_temp_repo()
    try:
        artifacts = {"f0.json": b'{"v": 0}\n', "f1.json": b'{"v": 1}\n'}
        target_dir = seed_target(temp_root, artifacts)
        staging = stage_for(temp_root, artifacts)
        sentinel = os.path.join(target_dir, "f0.json.naabtech-restore")
        with open(sentinel, "wb") as handle:
            handle.write(b"SENTINEL\n")
        original_replace, failing_replace = inject_promotion_failure(2)
        os.replace = failing_replace
        try:
            update_schemas.promote(artifacts, staging, target_dir, temp_root)
        except OSError:
            pass
        else:
            failures.append("schema refresh: the injected promotion failure did not raise")
        finally:
            os.replace = original_replace
        with open(sentinel, "rb") as handle:
            if handle.read() != b"SENTINEL\n":
                failures.append("schema refresh: a rollback clobbered a pre-existing file")
        with open(os.path.join(target_dir, "f0.json"), "rb") as handle:
            if handle.read() != b'{"original": true}\n':
                failures.append("schema refresh: rollback did not restore f0.json")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # Test anchor errors report the actual target path (not literal '{target}').
    behavior += 1
    temp_root = make_temp_repo(files={
        "README.md": "# Root\n\n[x](LICENSE#sec)\n[y](other.md#missing)\n",
        "LICENSE": "MIT\n",
        "other.md": "# Other\n",
    })
    try:
        errors, _warnings = run_checks(temp_root)
        non_md = [m for m in errors if "is not a Markdown file" in m]
        missing_anc = [m for m in errors if "does not exist in" in m]
        if not non_md or "LICENSE" not in non_md[0] or "{target}" in non_md[0]:
            failures.append(f"markdown anchors: non-Markdown target error malformed: {non_md}")
        if not missing_anc or "other.md" not in missing_anc[0] or "{target}" in missing_anc[0]:
            failures.append(
                f"markdown anchors: missing anchor target error malformed: {missing_anc}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # Test .pytest_cache is excluded identically to .ruff_cache.
    behavior += 1
    temp_root = make_temp_repo(files={"README.md": "# Root\n"})
    try:
        cache_dir = os.path.join(temp_root, ".pytest_cache")
        os.makedirs(cache_dir, exist_ok=True)
        with open(os.path.join(cache_dir, "README.md"), "w", encoding="utf-8") as h:
            h.write("# pytest cache\n")
        _files, _rej = repo_files(temp_root, (".md",))
        names = {display for _p, display in _files}
        if any(".pytest_cache" in n for n in names):
            failures.append(f"file discovery: .pytest_cache was not excluded: {names}")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # Test sync_labels CLI, API network error handling, and env-var fallback.
    behavior += 1
    gh_cmds = sync_labels.export_gh_commands("NaaBTech/test-repo")
    if "--repo NaaBTech/test-repo" not in gh_cmds or "gh label create" not in gh_cmds:
        failures.append("sync_labels: export_gh_commands did not include the repo or command")

    behavior += 1
    buffer = _io.StringIO()
    with contextlib.redirect_stdout(buffer):
        dry_run_exit = sync_labels.sync_api("NaaBTech/test-repo", token=None, dry_run=True)
    if dry_run_exit != 0 or "[dry-run]" not in buffer.getvalue():
        failures.append("sync_labels: dry-run mode did not exit with 0 or print dry-run notice")

    behavior += 1
    err_buf = _io.StringIO()
    with contextlib.redirect_stderr(err_buf):
        no_token_exit = sync_labels.sync_api("NaaBTech/test-repo", token=None, dry_run=False)
    if no_token_exit != 1 or "GITHUB_TOKEN" not in err_buf.getvalue():
        failures.append("sync_labels: sync_api without token did not exit with 1")

    behavior += 1
    orig_open = sync_labels._open

    def failing_open(*_args, **_kwargs):
        raise _urllib_error.URLError("simulated network timeout")

    sync_labels._open = failing_open
    net_err_buf = _io.StringIO()
    try:
        with contextlib.redirect_stderr(net_err_buf), contextlib.redirect_stdout(_io.StringIO()):
            net_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy", dry_run=False)
    finally:
        sync_labels._open = orig_open
    if net_exit != 1 or "simulated network timeout" not in net_err_buf.getvalue():
        failures.append(
            f"sync_labels: network error was not handled cleanly: {net_err_buf.getvalue()!r}"
        )

    behavior += 1
    orig_argv = sys.argv
    orig_gh_token = os.environ.get("GITHUB_TOKEN")
    orig_gh_cli_token = os.environ.get("GH_TOKEN")
    os.environ["GITHUB_TOKEN"] = "env-dummy-token"
    sys.argv = ["sync_labels.py", "--repo", "NaaBTech/test-repo"]
    sync_labels._open = failing_open
    env_err_buf = _io.StringIO()
    try:
        with contextlib.redirect_stderr(env_err_buf), contextlib.redirect_stdout(_io.StringIO()):
            env_exit = sync_labels.main()
    finally:
        sync_labels._open = orig_open
        sys.argv = orig_argv
        if orig_gh_token is None:
            os.environ.pop("GITHUB_TOKEN", None)
        else:
            os.environ["GITHUB_TOKEN"] = orig_gh_token
        if orig_gh_cli_token is None:
            os.environ.pop("GH_TOKEN", None)
        else:
            os.environ["GH_TOKEN"] = orig_gh_cli_token
    if env_exit != 1 or "simulated network timeout" not in env_err_buf.getvalue():
        failures.append(
            f"sync_labels: main() did not pick up GITHUB_TOKEN env var: {env_err_buf.getvalue()!r}"
        )

    behavior += 1
    orig_argv = sys.argv
    orig_gh_token = os.environ.pop("GITHUB_TOKEN", None)
    orig_gh_cli_token = os.environ.pop("GH_TOKEN", None)
    sys.argv = ["sync_labels.py", "--repo", "NaaBTech/test-repo"]
    missing_tok_buf = _io.StringIO()
    try:
        with contextlib.redirect_stderr(missing_tok_buf):
            missing_tok_exit = sync_labels.main()
    finally:
        sys.argv = orig_argv
        if orig_gh_token is not None:
            os.environ["GITHUB_TOKEN"] = orig_gh_token
        if orig_gh_cli_token is not None:
            os.environ["GH_TOKEN"] = orig_gh_cli_token
    if missing_tok_exit != 1 or "GITHUB_TOKEN" not in missing_tok_buf.getvalue():
        failures.append(
            "sync_labels: main() without token or --dry-run did not fail cleanly: "
            f"exit={missing_tok_exit} stderr={missing_tok_buf.getvalue()!r}"
        )

    behavior += 1
    bad_repo_buf = _io.StringIO()
    with contextlib.redirect_stderr(bad_repo_buf):
        bad_repo_exit = sync_labels.sync_api("NaaBTech/bad/repo", token="dummy", dry_run=False)
    if bad_repo_exit != 1 or "invalid repository" not in bad_repo_buf.getvalue():
        failures.append(
            f"sync_labels: invalid repo format was not rejected: {bad_repo_buf.getvalue()!r}"
        )

    behavior += 1

    class _FakeResponse:
        def __init__(self, status, body=b""):
            self.status = status
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _size=-1):
            return self._body

    captured_requests = []

    def patch_fallback_open(request, **_kwargs):
        captured_requests.append(request)
        if request.get_method() == "POST":
            body = json.dumps(
                {
                    "message": "Validation Failed",
                    "errors": [{"field": "name", "code": "already_exists"}],
                }
            ).encode("utf-8")
            raise _urllib_error.HTTPError(
                request.full_url, 422, "Unprocessable Entity", {}, _io.BytesIO(body)
            )
        payload = json.loads(request.data.decode("utf-8"))
        echo = {
            "name": payload.get("new_name") or payload.get("name"),
            "color": payload.get("color"),
            "description": payload.get("description"),
        }
        return _FakeResponse(200, json.dumps(echo).encode("utf-8"))

    sync_labels._open = patch_fallback_open
    patch_out = _io.StringIO()
    try:
        with contextlib.redirect_stdout(patch_out):
            patch_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy", dry_run=False)
    finally:
        sync_labels._open = orig_open
    if patch_exit != 0 or "updated: bug" not in patch_out.getvalue():
        failures.append(
            "sync_labels: 422 PATCH fallback failed: "
            f"exit={patch_exit} out={patch_out.getvalue()!r}"
        )
    patch_requests = [req for req in captured_requests if req.get_method() == "PATCH"]
    if len(patch_requests) != len(sync_labels.STANDARD_LABELS):
        failures.append(
            "sync_labels: expected one PATCH per existing label, got "
            f"{len(patch_requests)} request(s)"
        )
    elif patch_requests:
        first_patch = patch_requests[0]
        patch_body = json.loads(first_patch.data.decode("utf-8"))
        if not first_patch.full_url.endswith("/repos/NaaBTech/test-repo/labels/bug"):
            failures.append(f"sync_labels: PATCH targeted the wrong URL: {first_patch.full_url}")
        if patch_body.get("new_name") != "bug" or "name" in patch_body:
            failures.append(f"sync_labels: PATCH payload does not use new_name: {patch_body}")
        if first_patch.get_header("Authorization") != "Bearer dummy":
            failures.append("sync_labels: PATCH did not carry the Authorization header")

    # A fatal API error (for example 403) must stop the loop at once instead
    # of issuing one doomed request per label, and the repository must be
    # confined to this organization.
    behavior += 1
    forbidden_calls = []

    def forbidden_open(request, **_kwargs):
        forbidden_calls.append(request)
        body = b'{"message": "Forbidden"}'
        raise _urllib_error.HTTPError(
            request.full_url, 403, "Forbidden", {}, _io.BytesIO(body)
        )

    sync_labels._open = forbidden_open
    forbidden_err = _io.StringIO()
    try:
        with contextlib.redirect_stderr(forbidden_err), contextlib.redirect_stdout(_io.StringIO()):
            forbidden_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy")
    finally:
        sync_labels._open = orig_open
    forbidden_text = forbidden_err.getvalue()
    if forbidden_exit != 1 or len(forbidden_calls) != 1 or "HTTP 403" not in forbidden_text:
        failures.append(
            "sync_labels: a 403 did not abort after one request: "
            f"exit={forbidden_exit} calls={len(forbidden_calls)} err={forbidden_err.getvalue()!r}"
        )

    behavior += 1
    for repo, expected in (
        ("NaaBTech/test-repo", True),
        ("naabtech/test-repo", True),
        ("OtherOrg/test-repo", False),
        ("NaaBTech/..", False),
        ("NaaBTech/.", False),
        ("NaaBTech/test-repo\n", False),
        ("NaaBTech/test-repo.git", False),
    ):
        if sync_labels.is_valid_repo(repo) != expected:
            failures.append(f"sync_labels: is_valid_repo({repo!r}) should be {expected}")
    multiline_err = _urllib_error.HTTPError(
        "https://api.github.com/repos/NaaBTech/test-repo/labels",
        422,
        "Unprocessable Entity",
        {},
        _io.BytesIO(b"line one\nline two\r\n"),
    )
    if "\n" in sync_labels._error_detail(multiline_err):
        failures.append("sync_labels: _error_detail did not collapse newlines to one line")

    # ------------------------------------------------------------------
    # Behavior cases: YAML alias expansion and merge keys.
    # ------------------------------------------------------------------
    behavior += 1
    alias_lines = ["a: &a", "  - x", "  - y"]
    previous = "a"
    for level in range(1, 9):
        alias_lines.append(f"b{level}: &b{level}")
        alias_lines.extend([f"  - *{previous}"] * 8)
        previous = f"b{level}"
    _data, alias_err = parse_yaml_text("\n".join(alias_lines) + "\n")
    if _data is not None or not alias_err or "expands to more than" not in alias_err:
        failures.append(f"yaml aliases: expansion bomb was not rejected: {alias_err!r}")
    _data, small_err = parse_yaml_text("base: &b\n  x: 1\nref: *b\n")
    if small_err or _data is None or _data.get("ref") != {"x": 1}:
        failures.append(f"yaml aliases: a small alias was rejected: {small_err!r}")

    behavior += 1
    merge_data, merge_err = parse_yaml_text(
        "defaults: &def\n  label: Shared\n  required: true\n"
        "body:\n  - type: input\n    id: x\n    attributes:\n"
        "      <<: *def\n      label: Explicit wins\n"
    )
    if merge_err or merge_data["body"][0]["attributes"] != {
        "label": "Explicit wins",
        "required": True,
    }:
        failures.append(f"yaml merge keys: merged mapping wrong: {merge_err!r} {merge_data!r}")
    _data, merge_dup_err = parse_yaml_text(
        "a: &a\n  x: 1\nb:\n  <<: *a\n  x: 1\n  x: 2\n"
    )
    if _data is not None or not merge_dup_err or "duplicate key" not in merge_dup_err:
        failures.append(
            f"yaml merge keys: explicit duplicate after merge accepted: {merge_dup_err!r}"
        )
    seq_data, seq_err = parse_yaml_text(
        "a: &a {x: 1, y: 1}\nb: &b {y: 2, z: 2}\nc:\n  <<: [*a, *b]\n  z: 3\n"
    )
    if seq_err or not seq_data or seq_data.get("c") != {"x": 1, "y": 1, "z": 3}:
        failures.append(
            f"yaml merge keys: sequence merge wrong: {seq_err!r} {seq_data!r}"
        )

    # ------------------------------------------------------------------
    # Behavior cases: discussion schema derivation fails closed.
    # ------------------------------------------------------------------
    behavior += 1
    discussion_types = ["checkboxes", "dropdown", "input", "markdown", "textarea"]
    good_branches = [
        {"if": {"properties": {"type": {"const": kind}}}}
        for kind in discussion_types
    ]
    bad_schemas = {
        "boolean schema": True,
        "missing enum": {
            "definitions": {"form_item": {"allOf": good_branches}},
            "properties": {"body": {}},
        },
        "enum-form branches": {
            "definitions": {
                "type": {"enum": discussion_types + ["upload"]},
                "form_item": {
                    "allOf": [
                        {"if": {"properties": {"type": {"enum": ["input"]}}}}
                    ]
                },
            },
            "properties": {"body": {}},
        },
        "missing branch": {
            "definitions": {
                "type": {"enum": discussion_types},
                "form_item": {"allOf": good_branches[:2]},
            },
            "properties": {"body": {}},
        },
        "duplicated branch": {
            "definitions": {
                "type": {"enum": discussion_types},
                "form_item": {"allOf": good_branches + [good_branches[0]]},
            },
            "properties": {"body": {}},
        },
    }
    for bad_label, bad_schema in bad_schemas.items():
        try:
            derive_discussion_schema(bad_schema)
        except ValueError:
            pass
        else:
            failures.append(f"discussion schema: a {bad_label} was accepted")

    # ------------------------------------------------------------------
    # Behavior cases: heading anchors match GitHub slugger rules.
    # ------------------------------------------------------------------
    behavior += 1
    heading_cases = (
        ("## Usage\n\n## Usage\n\n## Usage 1\n", {"usage", "usage-1", "usage-1-1"}),
        ("## Usage 1\n\n## Usage\n\n## Usage\n", {"usage", "usage-1", "usage-2"}),
        ("## _foo_\n\n## foo <br>\n\n## a < b > c\n", {"foo", "foo-1", "a--b--c"}),
        ("Line one\nLine two\n===\n", {"line-one-line-two"}),
        (">  ## Two\n", {"two"}),
        ("## See <https://example.com>\n", {"see-httpsexamplecom"}),
    )
    for heading_text, expected_anchors in heading_cases:
        temp_root = make_temp_repo(files={"doc.md": heading_text})
        try:
            got_anchors = headings(os.path.join(temp_root, "doc.md"))
            if got_anchors != expected_anchors:
                failures.append(
                    f"heading anchors: {heading_text!r} gave {sorted(got_anchors)}, "
                    f"expected {sorted(expected_anchors)}"
                )
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo()
    try:
        bom_path = os.path.join(temp_root, "bom.md")
        with open(bom_path, "wb") as handle:
            handle.write(b"\xef\xbb\xbf# Title Here\n")
        bom_anchors = headings(bom_path)
        if bom_anchors != {"title-here"}:
            failures.append(f"heading anchors: BOM file anchors wrong: {sorted(bom_anchors)}")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # ------------------------------------------------------------------
    # Behavior cases: Markdown link scanner semantics and scale.
    # ------------------------------------------------------------------
    behavior += 1
    scanner_cases = (
        ("[foo\n\nbar](MISSING.md)\n", []),
        ("[foo\nbar](OK.md)\n", ["OK.md"]),
        ("[r]:\n  MISSING.md\n", ["MISSING.md"]),
        ("[r]: FIRST.md\n[r]: SECOND.md\n", ["FIRST.md"]),
        ("> [r]: QUOTED.md\n", ["QUOTED.md"]),
        ("# T\n\n    - [x](CODE.md)\n\n[y](OK.md)\n", ["OK.md"]),
        ("- item\n\n    - [x](NESTED.md)\n", ["NESTED.md"]),
        ("- item\n\n    1.2.3 [x](CODE.md)\n\n[y](OK.md)\n", ["OK.md"]),
        ("- item\n\n    --flag [x](CODE.md)\n\n[y](OK.md)\n", ["OK.md"]),
        ("[x](MISSING.md\n", []),
        ("<a href=MISSING.md>x</a>\n", ["MISSING.md"]),
        ('<a href="a&amp;b.md">x</a>\n', ["a&b.md"]),
    )
    for scanner_text, expected_targets in scanner_cases:
        got_targets = extract_link_targets(scanner_text)
        if got_targets != expected_targets:
            failures.append(
                f"markdown scanner: {scanner_text!r} gave {got_targets}, "
                f"expected {expected_targets}"
            )

    behavior += 1
    if extract_link_targets("](" * 6000 + "x.md)\n") != []:
        failures.append("markdown scanner: repeated '](' without '[' produced targets")
    many_links = extract_link_targets("[x](a.md)\n" * 3000)
    if many_links != ["a.md"] * 3000:
        failures.append("markdown scanner: repeated valid links were not all extracted")

    # ------------------------------------------------------------------
    # Behavior cases: contact URL validation and malformed form types.
    # ------------------------------------------------------------------
    behavior += 1
    for bad_url in ("https://example.com:bad/x", "https://example.com:99999/x",
                    "https://[::1/bad", "https://example.com:0x/x"):
        try:
            valid = _is_valid_contact_url(bad_url)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"contact url: {bad_url!r} raised {exc!r}")
            continue
        if valid:
            failures.append(f"contact url: invalid URL accepted: {bad_url!r}")
    if not _is_valid_contact_url("https://example.com:8443/x"):
        failures.append("contact url: a valid URL with a port was rejected")

    behavior += 1
    malformed_data, malformed_err = parse_yaml_text(
        "name: Malformed type\ndescription: Type is a list.\n"
        "body:\n  - type: [input]\n    id: x\n    attributes:\n      label: X\n"
    )
    try:
        malformed_errors = (
            []
            if malformed_err
            else validate_form_document("bad.yml", malformed_data, ISSUE_FORM_SCHEMA)
        )
    except Exception as exc:  # noqa: BLE001
        failures.append(f"form validation: a list element type raised {exc!r}")
    else:
        if malformed_err or not malformed_errors:
            failures.append("form validation: a list element type produced no error")
    dated_data, dated_err = parse_yaml_text(
        "name: Dated key\ndescription: Has a date key.\n2026-01-01: value\n"
        "body:\n  - type: input\n    id: x\n    attributes:\n      label: X\n"
    )
    try:
        dated_errors = (
            []
            if dated_err
            else validate_form_document("dated.yml", dated_data, ISSUE_FORM_SCHEMA)
        )
    except Exception as exc:  # noqa: BLE001
        failures.append(f"form validation: a date key raised {exc!r}")
    else:
        if dated_err or not dated_errors:
            failures.append("form validation: a date key produced no error")

    # ------------------------------------------------------------------
    # Behavior cases: filename case, backslash targets, empty directories.
    # ------------------------------------------------------------------
    behavior += 1
    temp_root = make_temp_repo(files={
        "README.md": "# Root\n",
        ".github/ISSUE_TEMPLATE/EXTRA.YML": (
            "name: Extra form\ndescription: An uppercase-extension form.\n"
            "body:\n  - type: input\n    id: x\n    attributes:\n      label: X\n"
        ),
    })
    try:
        _errors, warnings = run_checks(temp_root)
        if not any(
            ".github/ISSUE_TEMPLATE/EXTRA.YML" in message and "FORM_FILES" in message
            for message in warnings
        ):
            failures.append(
                "file discovery: an uppercase-extension form was not validated "
                f"as a form (warnings were {warnings})"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo(files={
        "README.md": "# Root\n\n[x](docs\\guide.md)\n",
        "docs/guide.md": "# Guide\n",
    })
    try:
        errors, _warnings = run_checks(temp_root)
        if not any("does not exist" in message for message in errors):
            failures.append(
                f"markdown links: a backslash target was accepted: {errors}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo(files={"README.md": "# Root\n"})
    try:
        os.makedirs(os.path.join(temp_root, "empty-dir"))
        with open(os.path.join(temp_root, "README.md"), "w", encoding="utf-8") as handle:
            handle.write("# Test\n\n" + layout_tree_for(temp_root))
        errors, _warnings = run_checks(temp_root)
        layout_msgs = [m for m in errors if "layout tree" in m]
        if layout_msgs:
            failures.append(
                f"layout tree: an empty directory was reported as missing: {layout_msgs}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    behavior += 1
    temp_root = make_temp_repo(files={"README.md": "# Root\n", "a.md": "# A\n"})
    try:
        original_isfile = os.path.isfile

        def fake_isfile(path):
            if os.path.basename(str(path)) == "a.md":
                return False
            return original_isfile(path)

        os.path.isfile = fake_isfile
        try:
            _files, rejected = repo_files(temp_root, (".md",))
        finally:
            os.path.isfile = original_isfile
        if not any(
            name == "a.md" and "not a regular file" in reason
            for name, reason in rejected
        ):
            failures.append(f"file discovery: a non-regular file was not rejected: {rejected}")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # ------------------------------------------------------------------
    # Behavior cases: validator CLI arguments.
    # ------------------------------------------------------------------
    behavior += 1
    orig_argv = sys.argv
    try:
        for argv, expected_exit in (
            (["validate_docs.py", ""], 2),
            (["validate_docs.py", "-h"], 0),
            (["validate_docs.py", "--bogus"], 2),
            (["validate_docs.py", "a", "b"], 2),
            (["validate_docs.py", "definitely-not-a-directory-xyz"], 2),
        ):
            sys.argv = argv
            out_buf = _io.StringIO()
            err_buf = _io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                cli_exit = validate_docs.main()
            if cli_exit != expected_exit:
                failures.append(
                    f"validator CLI: {argv} gave exit={cli_exit}, expected {expected_exit}"
                )
    finally:
        sys.argv = orig_argv

    # ------------------------------------------------------------------
    # Behavior cases: sync_labels error detail and request headers.
    # ------------------------------------------------------------------
    behavior += 1
    truncated_err = _urllib_error.HTTPError(
        "https://api.github.com/repos/NaaBTech/test-repo/labels",
        502,
        "Bad Gateway",
        {},
        _io.BytesIO(b'{"message": "x"}'),
    )

    def exploding_read(_size=-1):
        raise _http_client.IncompleteRead(b'{"message": "x"}')

    truncated_err.read = exploding_read
    try:
        detail = sync_labels._error_detail(truncated_err)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"sync_labels: _error_detail raised on a truncated body: {exc!r}")
    else:
        if "502" not in detail:
            failures.append(f"sync_labels: _error_detail lost the status: {detail!r}")

    behavior += 1
    captured = []

    class _CreatedResponse:
        status = 201

        def __init__(self, body):
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _size=-1):
            return self._body

    def recording_open(request, **_kwargs):
        captured.append(request)
        return _CreatedResponse(request.data)

    orig_open = sync_labels._open
    sync_labels._open = recording_open
    try:
        with contextlib.redirect_stdout(_io.StringIO()):
            header_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy")
    finally:
        sync_labels._open = orig_open
    if header_exit != 0 or not captured:
        failures.append("sync_labels: header probe did not create labels cleanly")
    elif captured[0].get_header("Content-type") != "application/json":
        failures.append(
            "sync_labels: request did not send Content-Type: application/json "
            f"(got {captured[0].get_header('Content-type')!r})"
        )

    behavior += 1
    quoted = sync_labels._double_quote('a"b$c`d\\e')
    if quoted != '"a\\"b\\$c\\`d\\\\e"':
        failures.append(f"sync_labels: shell quoting wrong: {quoted!r}")
    exported = sync_labels.export_gh_commands("NaaBTech/test-repo")
    if 'gh label create "bug" --color "d73a4a"' not in exported:
        failures.append("sync_labels: exported commands lost their quoting shape")

    # HTTPException (such as RemoteDisconnected) must be caught cleanly on both
    # POST and PATCH, and a 404 on POST must stop after the first request.
    behavior += 1

    def remote_disconnect_open(*_args, **_kwargs):
        raise _http_client.RemoteDisconnected("simulated disconnect")

    orig_open = sync_labels._open
    sync_labels._open = remote_disconnect_open
    disc_err = _io.StringIO()
    try:
        with contextlib.redirect_stderr(disc_err), contextlib.redirect_stdout(_io.StringIO()):
            disc_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy")
    finally:
        sync_labels._open = orig_open
    if disc_exit != 1 or "simulated disconnect" not in disc_err.getvalue():
        failures.append(
            f"sync_labels: HTTPException on POST was not handled cleanly: {disc_err.getvalue()!r}"
        )

    def patch_disconnect_open(request, **_kwargs):
        if request.get_method() == "POST":
            body = json.dumps(
                {"errors": [{"field": "name", "code": "already_exists"}]}
            ).encode("utf-8")
            raise _urllib_error.HTTPError(
                request.full_url, 422, "Unprocessable Entity", {}, _io.BytesIO(body)
            )
        raise _http_client.RemoteDisconnected("simulated patch disconnect")

    sync_labels._open = patch_disconnect_open
    patch_disc_err = _io.StringIO()
    try:
        with (
            contextlib.redirect_stderr(patch_disc_err),
            contextlib.redirect_stdout(_io.StringIO()),
        ):
            patch_disc_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy")
    finally:
        sync_labels._open = orig_open
    if patch_disc_exit != 1 or "simulated patch disconnect" not in patch_disc_err.getvalue():
        failures.append(
            "sync_labels: HTTPException on PATCH was not handled cleanly: "
            f"{patch_disc_err.getvalue()!r}"
        )

    not_found_calls = []

    def not_found_open(request, **_kwargs):
        not_found_calls.append(request)
        raise _urllib_error.HTTPError(
            request.full_url, 404, "Not Found", {}, _io.BytesIO(b'{"message": "Not Found"}')
        )

    sync_labels._open = not_found_open
    nf_err = _io.StringIO()
    try:
        with contextlib.redirect_stderr(nf_err), contextlib.redirect_stdout(_io.StringIO()):
            nf_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy")
    finally:
        sync_labels._open = orig_open
    if nf_exit != 1 or len(not_found_calls) != 1 or "HTTP 404" not in nf_err.getvalue():
        failures.append(
            "sync_labels: a 404 did not abort after one request: "
            f"exit={nf_exit} calls={len(not_found_calls)} err={nf_err.getvalue()!r}"
        )

    # Duplicate input branches in apply_min_length_patch must fail instead of
    # passing the count check while leaving textarea unpatched.
    behavior += 1
    dup_branch_schema = {
        "definitions": {
            "validations": {"properties": {}},
            "form_item": {
                "allOf": [
                    {
                        "if": {"properties": {"type": {"const": "input"}}},
                        "then": {"properties": {"validations": {}}},
                    },
                    {
                        "if": {"properties": {"type": {"const": "input"}}},
                        "then": {"properties": {"validations": {}}},
                    },
                ]
            },
        }
    }
    try:
        update_schemas.apply_min_length_patch(dup_branch_schema)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refresh: duplicate input branches were accepted")

    # Root-relative links must be rejected, and missing discussion templates
    # must be reported as required files.
    behavior += 1
    temp_root = make_temp_repo(
        files={
            "README.md": "# Root\n\n[bad](/CONTRIBUTING.md)\n",
            "CONTRIBUTING.md": "# Contributing\n",
        }
    )
    try:
        errors, _warnings = run_checks(temp_root)
        if not any("/CONTRIBUTING.md" in msg and "outside the repository" in msg for msg in errors):
            failures.append(f"markdown links: root-relative link was accepted: {errors}")
        if not any(".github/DISCUSSION_TEMPLATE/general.yml" in msg for msg in errors):
            failures.append(f"required files: missing discussion template not reported: {errors}")
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # HTML comments must not emit links, code spans containing `<!--` must
    # still protect following links, paragraph breaks must terminate unclosed
    # inline targets, and empty link targets must be rejected.
    behavior += 1
    comment_cases = (
        ("<!-- [old](OLD.md) -->\n[real](OK.md)\n", ["OK.md"]),
        ("`<!--` [real](OK.md) `-->`\n", ["OK.md"]),
        ("<!-- `unclosed --> [real](OK.md)\n", ["OK.md"]),
        ("[broken](MISSING.md\n\n(aside)\n", []),
        ("[broken](<MISSING.md\n> quote)\n", []),
        ("[broken](<MISSING.md>\n\n(aside)\n", []),
        ("[ok](<my file.md>)\n", ["my file.md"]),
        ('[ok](OK.md "title (1)")\n', ["OK.md"]),
    )
    for text_case, expected_targets in comment_cases:
        actual = extract_link_targets(text_case)
        if actual != expected_targets:
            failures.append(
                f"markdown scanner: {text_case!r} produced {actual}, expected {expected_targets}"
            )

    temp_root = make_temp_repo(files={"README.md": "# Root\n\n[empty]() [hash](#)\n"})
    try:
        errors, _warnings = run_checks(temp_root)
        # '()' is an empty target; a bare '#' is GitHub's top-of-page
        # link and is accepted.
        empty_errors = [msg for msg in errors if "has an empty target" in msg]
        if len(empty_errors) != 1:
            failures.append(
                f"markdown links: empty link targets were not rejected: {errors}"
            )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    # A whitespace-only token must be rejected by sync_labels.sync_api.
    behavior += 1
    ws_buf = _io.StringIO()
    with contextlib.redirect_stderr(ws_buf):
        ws_exit = sync_labels.sync_api("NaaBTech/test-repo", token="   \t\n")
    if ws_exit != 1 or "GITHUB_TOKEN" not in ws_buf.getvalue():
        failures.append(
            f"sync_labels: whitespace token was accepted: exit={ws_exit} err={ws_buf.getvalue()!r}"
        )

    # A vendored schema whose bytes no longer match PROVENANCE.json must
    # fail validation: the provenance record is an integrity check, not
    # documentation. The matching record must produce no such error.
    behavior += 1
    import hashlib as _hashlib

    prov_root = make_temp_repo()
    try:
        schema_path = os.path.join(prov_root, "schemas", "github-issue-forms.json")
        digest = _hashlib.sha256(read_bytes(schema_path)).hexdigest()
        provenance = {
            "schemas": {"github-issue-forms.json": {"vendored_sha256": digest}},
            "third_party": {
                "third-party/NOTICE-SchemaStore.txt": {"vendored_sha256": "0" * 64}
            },
        }
        os.makedirs(os.path.join(prov_root, "schemas", "third-party"))
        with open(
            os.path.join(prov_root, "schemas", "third-party", "NOTICE-SchemaStore.txt"),
            "w",
            encoding="utf-8",
        ) as handle:
            handle.write("notice\n")
        with open(
            os.path.join(prov_root, "schemas", "PROVENANCE.json"), "w", encoding="utf-8"
        ) as handle:
            json.dump(provenance, handle)
        prov_errors, _warnings = run_checks(prov_root)
        if any("github-issue-forms.json: SHA-256" in msg for msg in prov_errors):
            failures.append(
                f"provenance: matching vendored hash was rejected: {prov_errors}"
            )
        if not any(
            "NOTICE-SchemaStore.txt: SHA-256" in msg and "does not match" in msg
            for msg in prov_errors
        ):
            failures.append(
                f"provenance: mismatched vendored hash was accepted: {prov_errors}"
            )
    finally:
        shutil.rmtree(prov_root, ignore_errors=True)

    # already_exists must survive _error_detail truncation: sync_api
    # decides create-vs-update on it, and a long 422 body must not turn
    # an update into a reported create failure.
    behavior += 1
    long_body = (
        b'{"message":"Validation Failed","errors":[{"resource":"Label",'
        b'"field":"name","code":"custom","message":"'
        + b"x" * 400
        + b'"},{"code":"already_exists"}]}'
    )
    long_err = _urllib_error.HTTPError(
        "https://api.github.com/x", 422, "Unprocessable", {}, _io.BytesIO(long_body)
    )
    if "already_exists" not in sync_labels._error_detail(long_err).lower():
        failures.append("sync_labels: already_exists was lost to _error_detail truncation")

    # Download confinement is origin-deep: userinfo and a non-standard
    # port on an otherwise confined host are refused before any request.
    behavior += 1
    for bad_url in (
        "https://user:pass@www.schemastore.org/schema.json",
        "https://www.schemastore.org:8443/schema.json",
    ):
        try:
            update_schemas.download(bad_url)
        except update_schemas.UpdateError:
            pass
        else:
            failures.append(f"schema refresh: unconfined download URL was accepted: {bad_url}")

    # Deleting a provenance entry must not exempt a vendored file from
    # its hash check, and a name escaping schemas/ must be rejected.
    behavior += 1
    prov2_root = make_temp_repo()
    try:
        with open(
            os.path.join(prov2_root, "schemas", "PROVENANCE.json"),
            "w",
            encoding="utf-8",
        ) as handle:
            json.dump(
                {
                    "schemas": {"../secret.txt": {"vendored_sha256": "0" * 64}},
                    "third_party": {},
                },
                handle,
            )
        prov2_errors = provenance_errors(prov2_root)
        if not any("does not record" in msg for msg in prov2_errors):
            failures.append(
                f"provenance: deleted entries were accepted: {prov2_errors}"
            )
        if not any("unexpected entry" in msg for msg in prov2_errors):
            failures.append(
                f"provenance: escaping entry name was accepted: {prov2_errors}"
            )
    finally:
        shutil.rmtree(prov2_root, ignore_errors=True)

    # A malformed token must be refused without echoing it: an embedded
    # newline otherwise lands the token itself in a traceback/log line.
    behavior += 1
    bad_buf = _io.StringIO()
    with contextlib.redirect_stderr(bad_buf):
        bad_exit = sync_labels.sync_api(
            "NaaBTech/test-repo", token="ghp_secretvalue\ninjected"
        )
    if bad_exit != 1 or "secretvalue" in bad_buf.getvalue():
        failures.append(
            "sync_labels: malformed token was accepted or echoed: "
            f"exit={bad_exit} err={bad_buf.getvalue()!r}"
        )

    # already_exists is decided from the structured errors[] code: a
    # message merely mentioning it is not the code, and a unicode-escaped
    # code still counts.
    behavior += 1
    mention_body = (
        b'{"message":"Validation Failed","errors":[{"code":"custom",'
        b'"message":"this already_exists in prose"}]}'
    )
    if sync_labels._body_reports_already_exists(mention_body):
        failures.append("sync_labels: prose mention treated as already_exists code")
    if sync_labels._body_reports_already_exists(b'{"message":"already_exists"}'):
        failures.append("sync_labels: JSON message without errors[] treated as already_exists")
    escaped_body = b'{"errors":[{"code":"\\u0061lready_exists"}]}'
    if not sync_labels._body_reports_already_exists(escaped_body):
        failures.append("sync_labels: escaped already_exists code was missed")

    # A 422 response that only mentions already_exists in prose must not
    # trigger the PATCH fallback in sync_api.
    behavior += 1
    prose_methods = []

    def prose_422_open(request, **_kwargs):
        prose_methods.append(request.get_method())
        raise _urllib_error.HTTPError(
            request.full_url,
            422,
            "Unprocessable Entity",
            {},
            _io.BytesIO(mention_body),
        )

    orig_open = sync_labels._open
    sync_labels._open = prose_422_open
    try:
        with contextlib.redirect_stderr(_io.StringIO()), contextlib.redirect_stdout(_io.StringIO()):
            prose_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy")
    finally:
        sync_labels._open = orig_open
    if prose_exit != 1 or "PATCH" in prose_methods:
        failures.append(
            "sync_labels: prose mention of already_exists triggered PATCH fallback: "
            f"exit={prose_exit} methods={prose_methods}"
        )

    # Explicit HTML anchors inside code blocks, inline code spans, or
    # HTML comments must not become anchors, while real ones must.
    behavior += 1
    html_anchor_root = make_temp_repo(
        files={
            "doc.md": (
                '<a id="real-anchor"></a>\n\n'
                '```html\n<div id="code-block-anchor"></div>\n```\n\n'
                '`<span id="inline-anchor"></span>`\n\n'
                '<!-- <a id="comment-anchor"></a> -->\n'
            )
        }
    )
    try:
        got_html_anchors = headings(os.path.join(html_anchor_root, "doc.md"))
        if "real-anchor" not in got_html_anchors:
            failures.append(f"heading anchors: real HTML anchor missing: {got_html_anchors}")
        for bogus in ("code-block-anchor", "inline-anchor", "comment-anchor"):
            if bogus in got_html_anchors:
                failures.append(
                    f"heading anchors: non-rendered HTML anchor '{bogus}' leaked: "
                    f"{got_html_anchors}"
                )
    finally:
        shutil.rmtree(html_anchor_root, ignore_errors=True)


    # ------------------------------------------------------------------
    # Behavior cases: 2026-12-28 fresh-eyes round.
    # ------------------------------------------------------------------
    behavior += 1
    import time as _time

    _start = _time.monotonic()
    _targets = extract_link_targets("<a " * 20000)
    if _targets or _time.monotonic() - _start > 5:
        failures.append("html scanner: repeated '<a ' was slow or produced targets")
    if extract_link_targets('<a href="x.md">y</a> <img src="i.png">') != ["x.md", "i.png"]:
        failures.append("html scanner: ordinary href/src targets were missed")
    if extract_link_targets("<a data-href=\"no.md\">y</a>") != []:
        failures.append("html scanner: data-href was treated as href")

    behavior += 1
    if validate_docs.external_ref_errors({"$ref": "file:///etc/passwd"}):
        pass
    else:
        failures.append("schema refs: file:// $ref was accepted")
    if validate_docs.external_ref_errors({"$ref": "#/definitions/x"}):
        failures.append("schema refs: fragment $ref was rejected")
    try:
        validate_docs.schema_validator({"$schema": "https://example.invalid/dialect"})
    except ValueError:
        pass
    else:
        failures.append("schema dialect: unknown dialect was silently downgraded")
    try:
        update_schemas.check_is_schema("x", {"$ref": "https://example.invalid/x.json"})
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("schema refs: updater accepted a remote $ref")

    behavior += 1
    _data, _err = parse_yaml_text("true: a\n1: b\n")
    if _data is not None or not _err or "duplicate" not in _err:
        failures.append(f"yaml keys: true/1 collision accepted: {_err!r} {_data!r}")
    _data, _err = parse_yaml_text("a: 1\nb: 2\n")
    if _err or _data != {"a": 1, "b": 2}:
        failures.append("yaml keys: ordinary mapping rejected")

    behavior += 1
    for _url, _ok in (
        ("https://github.com/orgs/NaaBTech/discussions", True),
        ("http://example.com/", False),
        ("https://user:pass@example.com/", False),
        ("https://example.com\\@evil.example/", False),
        ("https://[::1]/", False),
        ("https://127.0.0.1/", False),
    ):
        if _is_valid_contact_url(_url) != _ok:
            failures.append(f"contact url: {_url!r} validity should be {_ok}")
    if split_link_target("C:/Windows/win.ini")[0] is None:
        failures.append("links: Windows drive path treated as external")
    if split_link_target("file:///etc/passwd")[0] is None:
        failures.append("links: file: URL treated as external")

    behavior += 1
    _form = {
        "name": "Test form",
        "description": "d",
        "body": [
            {
                "type": "input",
                "id": "abc\n",
                "attributes": {"label": "Subject"},
            }
        ],
    }
    if not validate_docs.form_rule_errors("f", _form):
        failures.append("form id: trailing-newline id was accepted")

    behavior += 1
    _root = make_temp_repo(
        files={
            "SECURITY.md": "",
            "LICENSE": "Apache License Version 2.0",
            "CODE_OF_CONDUCT.md": "conduct",
            "CONTRIBUTING.md": "contributing",
            "SUPPORT.md": "support",
            ".github/ISSUE_TEMPLATE/legacy.md": "---\nname: Legacy\n---\n",
        }
    )
    try:
        _errors, _warnings = run_checks(_root)
    finally:
        shutil.rmtree(_root, ignore_errors=True)
    if not any("SECURITY.md" in m and "empty" in m for m in _errors):
        failures.append(f"health files: empty SECURITY.md accepted: {_errors}")
    if not any("legacy Markdown" in m for m in _errors):
        failures.append("templates: legacy .md issue template accepted")
    # Case-insensitive filesystems (Windows, default macOS) cannot hold
    # Readme2.md beside README2.md, so verify collision detection via a
    # synthetic inventory returned by repo_files().
    _orig_repo_files = validate_docs.repo_files
    validate_docs.repo_files = lambda _root, _suffixes=None: (
        [("/fake/Readme2.md", "Readme2.md"), ("/fake/README2.md", "README2.md")],
        [],
    )
    try:
        _collision_errors = validate_docs.case_collision_errors("/fake")
    finally:
        validate_docs.repo_files = _orig_repo_files
    if not any("collides" in m for m in _collision_errors):
        failures.append("case collision: Readme2.md/README2.md accepted")
    if _is_valid_contact_url("https://@example.com/"):
        failures.append("contact url: empty username https://@example.com/ was accepted")

    behavior += 1
    _prov_root = make_temp_repo()
    try:
        os.makedirs(os.path.join(_prov_root, "schemas", "third-party"), exist_ok=True)
        shutil.copy(
            os.path.join(SCHEMA_SOURCE_DIR, "PROVENANCE.json"),
            os.path.join(_prov_root, "schemas", "PROVENANCE.json"),
        )
        for _name in ("LICENSE-Apache-2.0.txt", "NOTICE-SchemaStore.txt"):
            shutil.copy(
                os.path.join(SCHEMA_SOURCE_DIR, "third-party", _name),
                os.path.join(_prov_root, "schemas", "third-party", _name),
            )
        if provenance_errors(_prov_root):
            failures.append("provenance: genuine record reported errors")
        _prov_path = os.path.join(_prov_root, "schemas", "PROVENANCE.json")
        with open(_prov_path, encoding="utf-8") as _handle:
            _prov = json.load(_handle)
        _prov["source"] = "https://evil.example/"
        with open(_prov_path, "w", encoding="utf-8") as _handle:
            json.dump(_prov, _handle)
        if not provenance_errors(_prov_root):
            failures.append("provenance: tampered source was accepted")
    finally:
        shutil.rmtree(_prov_root, ignore_errors=True)

    behavior += 1
    # A bare sync invocation must refuse instead of mutating a default repo,
    # and a 201 whose body does not echo the label must not count as synced.
    _argv = sys.argv
    sys.argv = ["sync_labels.py"]
    try:
        with contextlib.redirect_stderr(_io.StringIO()):
            _bare_exit = sync_labels.main()
    finally:
        sys.argv = _argv
    if _bare_exit != 2:
        failures.append(f"sync_labels: bare invocation exit was {_bare_exit}, not 2")

    def _wrong_body_open(request, **_kwargs):
        return _FakeResponse(201, b'{"name":"other","color":"000000","description":"x"}')

    sync_labels._open = _wrong_body_open
    try:
        with contextlib.redirect_stderr(_io.StringIO()), contextlib.redirect_stdout(_io.StringIO()):
            _wrong_exit = sync_labels.sync_api("NaaBTech/test-repo", token="dummy-token")
    finally:
        sync_labels._open = orig_open
    if _wrong_exit != 1:
        failures.append("sync_labels: wrong-body 201 counted as synced")

    behavior += 1
    # Weakened chooser schema / fake license must not be promoted.
    _downloads = {}
    for _name in list(update_schemas.UPSTREAM_SCHEMAS) + list(
        update_schemas.UPSTREAM_THIRD_PARTY
    ):
        with open(os.path.join(SCHEMA_SOURCE_DIR, _name.replace("/", os.sep)), "rb") as _h:
            _downloads[_name] = _h.read()
    _weak = dict(_downloads)
    _weak["github-issue-config.json"] = b'{"type": "object", "properties": {"x": {}}}'
    try:
        update_schemas.build_artifacts(_weak)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("updater: weakened chooser schema was promoted")
    _fake = dict(_downloads)
    _fake["third-party/LICENSE-Apache-2.0.txt"] = b"Apache License (fake)"
    try:
        update_schemas.build_artifacts(_fake)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("updater: fake LICENSE was promoted")
    _nan = dict(_downloads)
    _nan["github-issue-config.json"] = (
        b'{"type":"object","minimum":NaN,"properties":'
        b'{"blank_issues_enabled":{},"contact_links":{}},'
        b'"additionalProperties":false}'
    )
    try:
        update_schemas.build_artifacts(_nan)
    except update_schemas.UpdateError:
        pass
    else:
        failures.append("updater: NaN schema constant was promoted")

    checked = negative + positive + behavior
    applicable = checked + skipped
    print(
        f"validate_docs tests: {negative} negative case(s), {positive} positive control(s), "
        f"and {behavior} behavior case(s) checked ({checked} checked, {skipped} skipped, "
        f"{applicable} applicable)"
    )
    if failures:
        for failure in failures:
            print(f"  FAIL {failure}")
        print(f"\n{len(failures)} failure(s)")
        return 1
    print("  all cases behaved as expected")
    return 0


def test_validate_docs_suite():
    """pytest entry point: the suite is one aggregate run() by design."""
    assert run() == 0


if __name__ == "__main__":
    raise SystemExit(run())
