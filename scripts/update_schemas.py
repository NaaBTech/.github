#!/usr/bin/env python3
"""Refresh the vendored JSON Schemas used to validate GitHub forms.

This script is a MAINTENANCE tool. It is not run by CI, because CI must not
depend on network access. Run it manually when the upstream schemas change:

    python scripts/update_schemas.py

The refresh is transactional. Everything is downloaded, parsed, validated,
patched and hashed in memory first. The complete new artifact set is written to
a staging directory, verified there, and only then promoted over the existing
files. If any step fails, the previous schemas and provenance are left
untouched, and the staging directory is removed.

It downloads the upstream schemas from SchemaStore, applies the documented
patch described in schemas/README.md, regenerates the private vulnerability
reporting form schema from the patched issue forms schema, refreshes the
Apache-2.0 license and NOTICE files for the vendored material, and rewrites
schemas/PROVENANCE.json.
"""

import contextlib
import datetime
import hashlib
import http.client
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from jsonschema.validators import validator_for
except ImportError as exc:  # pragma: no cover
    sys.stderr.write("jsonschema is required: pip install -r requirements-docs.txt\n")
    raise SystemExit(2) from exc

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMA_DIR = os.path.join(ROOT, "schemas")

# The upstream schema files, and where they live in the SchemaStore repository.
UPSTREAM_SCHEMAS = {
    "github-issue-forms.json": {
        "url": "https://www.schemastore.org/github-issue-forms.json",
        "repository_path": "src/schemas/json/github-issue-forms.json",
    },
    "github-issue-config.json": {
        "url": "https://www.schemastore.org/github-issue-config.json",
        "repository_path": "src/schemas/json/github-issue-config.json",
    },
}

# The license and notice that cover the vendored material. They are refreshed
# with the schemas so that the attribution cannot drift away from them.
UPSTREAM_THIRD_PARTY = {
    "third-party/LICENSE-Apache-2.0.txt": "https://raw.githubusercontent.com/SchemaStore/schemastore/master/LICENSE",
    "third-party/NOTICE-SchemaStore.txt": "https://raw.githubusercontent.com/SchemaStore/schemastore/master/NOTICE",
}

# The SchemaStore repository distributes these files under its own license.
UPSTREAM_LICENSE = "Apache-2.0"
UPSTREAM_REPOSITORY = "https://github.com/SchemaStore/schemastore"

# Element types GitHub supports in a private vulnerability reporting form.
# https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository
VULNERABILITY_TYPES = ["checkboxes", "dropdown", "input", "markdown", "textarea"]

# Top-level keys GitHub accepts in a private vulnerability reporting form.
VULNERABILITY_TOP_LEVEL = ["name", "description", "body"]

# GitHub's documentation lists `min_length` as a valid validation for `input`
# and `textarea`. The upstream SchemaStore schema only lists `required`, so a
# documented, valid form would be rejected. schemas/README.md records this.
PATCH_NOTE = "min_length added for input and textarea per GitHub's form schema documentation"

# Apache License 2.0 section 4(b) requires modified files to carry a
# prominent notice that they were changed. This key is that notice.
MODIFICATION_KEY = "x-naabtech-modification"
MODIFICATION_NOTE = (
    "Modified by NaaB Tech. Change: added the 'min_length' validation to the "
    "'input' and 'textarea' elements, which GitHub's form schema documentation "
    "lists as supported but the upstream SchemaStore schema omits. No other "
    "part of the upstream schema was changed. Upstream file: "
    "src/schemas/json/github-issue-forms.json in https://github.com/SchemaStore/schemastore "
    "(Apache License 2.0). See schemas/README.md and schemas/PROVENANCE.json."
)

DERIVED_MODIFICATION_NOTE = (
    "Derived work created by NaaB Tech. This schema was generated from the "
    "vendored github-issue-forms.json by restricting the element types and the "
    "top-level keys that GitHub documents as supported for private "
    "vulnerability reporting forms. It is not a schema published by GitHub. "
    "See schemas/README.md and schemas/PROVENANCE.json."
)


class UpdateError(RuntimeError):
    """Raised when a refresh cannot be completed safely."""


class RollbackError(UpdateError):
    """Raised when a promotion failed and the rollback could not fully restore.

    The surviving backups are the only recoverable copies of the original
    files, and their location is reported in the message.
    """


# Where the original files are kept while a promotion is in progress. A
# backup that could not be restored is left here on purpose.
BACKUP_DIR_NAME = ".naabtech-backups"

# Every promotion transaction gets its own directory below the backup root, so
# a later transaction can never overwrite the recovery copy of an earlier one.
TRANSACTION_PREFIX = "transaction-"

# Held for the duration of a refresh so that two refreshes cannot interfere
# with each other's backup or promotion state.
LOCK_FILE_NAME = ".naabtech-update.lock"

# Ownership tokens of locks acquired by this process, keyed by lock path, so
# releasing one refresh can never delete another refresh's lock.
_LOCK_TOKENS = {}


# --------------------------------------------------------------------------
# Path containment
# --------------------------------------------------------------------------

def _is_within(root, path):
    """True when path is the root itself or sits underneath it."""
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:
        # Different drives on Windows, or a mix of absolute and relative paths.
        return False


def contained_path(root, relative, description, allow_missing=False):
    """Return the path for a location under a trusted root, or raise UpdateError.

    The whole candidate path is canonicalized, so a symbolic link in any
    parent component is resolved as well. A path whose canonical destination
    lies outside the trusted root is rejected *before* it is read, created,
    written, overwritten or deleted.

    The returned path is the lexical location under the canonical root, so an
    operation never writes through a symbolic link.
    """
    canonical_root = os.path.realpath(root)
    candidate = os.path.join(canonical_root, relative.replace("/", os.sep))
    try:
        resolved = os.path.realpath(candidate)
    except (OSError, ValueError) as exc:
        raise UpdateError(f"{description} cannot be resolved: {candidate}") from exc
    if not _is_within(canonical_root, resolved):
        raise UpdateError(
            f"{description} is outside {canonical_root}: {candidate} resolves to {resolved}"
        )
    if not os.path.lexists(candidate):
        if not allow_missing:
            raise UpdateError(f"{description} does not exist: {candidate}")
        return candidate
    if not os.path.exists(resolved):
        raise UpdateError(f"{description} is a broken symbolic link: {candidate}")
    return candidate


def canonical_repository_root(root=None):
    """The canonical repository root that every path is checked against.

    ``root`` defaults to the repository that holds this script. The parameter
    exists so that the behavior can be exercised against a temporary
    directory without weakening the containment check.
    """
    return os.path.realpath(root) if root else os.path.realpath(ROOT)


def canonical_schema_dir(root=None):
    """The canonical schema directory, which must be inside the repository.

    A schemas directory that is a symbolic link to an internal directory is
    accepted, because it stays inside the repository. One that points outside
    is rejected before anything is read or written.

    ``root`` is the repository the schema directory must sit inside. It
    defaults to the repository that holds this script.
    """
    canonical_root = canonical_repository_root(root)
    try:
        return contained_path(canonical_root, "schemas", "the schemas directory")
    except UpdateError as exc:
        raise UpdateError(
            "the schemas directory is not usable: it must be a directory inside the "
            f"repository {canonical_root}. {exc}"
        ) from exc


# Downloads are confined to the upstream hosts that publish the vendored
# material, over HTTPS only, and to a size far above any real schema.
DOWNLOAD_HOSTS = {"www.schemastore.org", "json.schemastore.org", "raw.githubusercontent.com"}
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024
# Bound on the total time one download may take. The socket timeout passed to
# urlopen applies per operation, so without an overall deadline a server
# trickling bytes just under that timeout could hold a refresh open freely.
DOWNLOAD_DEADLINE_SECONDS = 180


def _is_confined_url(parts):
    """True for an HTTPS URL on a confined host, with no userinfo or port.

    The host alone is not the whole origin: userinfo
    (https://www.schemastore.org@evil.example/) is already excluded by
    checking the parsed hostname, but an explicit non-standard port or
    embedded credentials on the real host would still reach a different
    service than the one that publishes the schemas.
    """
    return (
        parts.scheme == "https"
        and parts.hostname in DOWNLOAD_HOSTS
        and parts.username is None
        and parts.password is None
        and parts.port in (None, 443)
    )


class _ConfinedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to another confined HTTPS download host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            parts = urllib.parse.urlsplit(newurl)
            # Accessing .port validates it: a non-numeric or out-of-range port
            # raises ValueError, as does a malformed bracketed host.
            _port = parts.port
            _hostname = parts.hostname
        except ValueError as exc:
            raise UpdateError(f"refusing redirect to an untrusted URL: {newurl}") from exc
        if not _is_confined_url(parts):
            raise UpdateError(f"refusing redirect to an untrusted URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url):
    try:
        parts = urllib.parse.urlsplit(url)
        _port = parts.port
        _hostname = parts.hostname
    except ValueError as exc:
        raise UpdateError(f"refusing schema URL outside the confined HTTPS hosts: {url}") from exc
    if not _is_confined_url(parts):
        raise UpdateError(f"refusing schema URL outside the confined HTTPS hosts: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "naabtech-docs-audit"})
    # ProxyHandler({}) disables proxy environment variables, so a stray
    # HTTPS_PROXY cannot reroute schema downloads.
    opener = urllib.request.build_opener(
        _ConfinedRedirectHandler(), urllib.request.ProxyHandler({})
    )
    deadline = time.monotonic() + DOWNLOAD_DEADLINE_SECONDS
    try:
        # The deadline starts before connecting, so a server trickling
        # response headers cannot hold the refresh open past it either;
        # the per-operation socket timeout is the remaining budget.
        with opener.open(request, timeout=DOWNLOAD_DEADLINE_SECONDS) as response:
            try:
                final = urllib.parse.urlsplit(response.geturl())
                _final_port = final.port
                _final_hostname = final.hostname
            except ValueError as exc:
                raise UpdateError(
                    f"refusing response from an untrusted URL: {response.geturl()}"
                ) from exc
            if not _is_confined_url(final):
                raise UpdateError(f"refusing response from an untrusted URL: {response.geturl()}")
            try:
                declared_length = int(response.headers.get("Content-Length", ""))
            except ValueError:
                declared_length = None
            if declared_length is not None and declared_length > MAX_DOWNLOAD_BYTES:
                raise UpdateError(f"download exceeds the size limit: {url}")
            chunks = []
            total = 0
            while total <= MAX_DOWNLOAD_BYTES:
                if time.monotonic() >= deadline:
                    raise UpdateError(
                        f"download exceeded the time limit of "
                        f"{DOWNLOAD_DEADLINE_SECONDS}s: {url}"
                    )
                # read1 returns after a single socket read, so the deadline
                # is re-checked between arrivals rather than only after a
                # full buffer or the end of the body.
                read_once = getattr(response, "read1", response.read)
                chunk = read_once(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            payload = b"".join(chunks)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise UpdateError(f"downloading {url} failed: {exc}") from exc
    if len(payload) > MAX_DOWNLOAD_BYTES:
        raise UpdateError(f"download exceeds the size limit: {url}")
    return payload


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def encode_json(data):
    try:
        return (
            json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
        ).encode("utf-8")
    except (UnicodeEncodeError, ValueError) as exc:
        raise UpdateError(f"downloaded JSON cannot be re-encoded: {exc}") from exc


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


def apply_min_length_patch(schema):
    """Add `min_length` to the input and textarea validations, and a notice."""
    if not isinstance(schema, dict):
        raise UpdateError("the issue forms schema is not a JSON object")
    definitions = schema.setdefault("definitions", {})
    if not isinstance(definitions, dict):
        raise UpdateError("the issue forms schema has no usable definitions object")
    if "validations" not in definitions:
        raise UpdateError("the issue forms schema has no validations definition to extend")
    base = definitions["validations"]
    if not isinstance(base, dict):
        raise UpdateError("the issue forms schema has no usable validations definition")
    if not isinstance(base.get("properties"), dict):
        raise UpdateError("the issue forms schema has no usable validations properties")
    base_description = base.get("description", "")
    if not isinstance(base_description, str):
        base_description = ""
    extended = json.loads(json.dumps(base))
    extended["title"] = base.get("title", "validation options")
    extended["description"] = (
        f"{base_description}\n{PATCH_NOTE}" if base_description else PATCH_NOTE
    )
    extended["type"] = "object"
    extended["properties"] = dict(base.get("properties", {})) if isinstance(
        base.get("properties", {}), dict
    ) else {}
    extended["additionalProperties"] = False
    extended["properties"]["min_length"] = {
        "description": (
            "Prevents form submission until the response contains at least "
            "the specified number of characters."
        ),
        "type": "integer",
        "minimum": 0,
    }
    definitions["input_validations"] = extended
    definitions["textarea_validations"] = json.loads(json.dumps(extended))

    form_item = definitions.get("form_item", {})
    branches = form_item.get("allOf", []) if isinstance(form_item, dict) else []
    patched_types = set()
    for branch in branches:
        const = _branch_const(branch)
        if const in ("input", "textarea"):
            if const in patched_types:
                raise UpdateError(f"duplicate {const} branch in form_item")
            try:
                branch["then"]["properties"]["validations"]["$ref"] = (
                    f"#/definitions/{const}_validations"
                )
            except (KeyError, TypeError) as exc:
                raise UpdateError(
                    f"the {const} branch has no patchable validations block"
                ) from exc
            patched_types.add(const)
    if patched_types != {"input", "textarea"}:
        raise UpdateError(
            "expected to patch input and textarea validations blocks, "
            f"patched {sorted(patched_types)}"
        )

    schema[MODIFICATION_KEY] = MODIFICATION_NOTE
    return schema


def derive_vulnerability_schema(issue_forms_schema):
    """Restrict the issue forms schema to the vulnerability reporting form rules."""
    if not isinstance(issue_forms_schema, dict):
        raise UpdateError("the issue forms schema is not a JSON object")
    schema = json.loads(json.dumps(issue_forms_schema))
    # The identifier names this file. It is deliberately not an https URL:
    # nothing is published at such an address, and an identifier that looks
    # fetchable would invite tools to fetch a 404.
    schema["$id"] = "urn:naabtech:schemas:github-vulnerability-report-form"
    schema["title"] = (
        "NaaB Tech private vulnerability reporting form schema "
        "(derived, not an official GitHub schema)"
    )
    schema["$comment"] = (
        "Derived from github-issue-forms.json by restricting the element types and "
        "top-level keys that GitHub supports for private vulnerability reporting "
        "forms. This is not a schema published by GitHub. Regenerate with "
        "scripts/update_schemas.py. See schemas/README.md."
    )
    schema[MODIFICATION_KEY] = DERIVED_MODIFICATION_NOTE

    definitions = schema.get("definitions")
    if not isinstance(definitions, dict):
        raise UpdateError("the issue forms schema has no usable definitions object")
    type_definition = definitions.get("type")
    if not isinstance(type_definition, dict) or not isinstance(type_definition.get("enum"), list):
        raise UpdateError("the issue forms schema has no usable element-type enum")
    kept_types = [value for value in type_definition["enum"] if value in VULNERABILITY_TYPES]
    if set(kept_types) != set(VULNERABILITY_TYPES) or len(kept_types) != len(
        VULNERABILITY_TYPES
    ):
        raise UpdateError(
            "the element-type enum does not contain exactly the vulnerability types"
        )
    type_definition["enum"] = kept_types
    form_item = definitions.get("form_item")
    if not isinstance(form_item, dict) or not isinstance(form_item.get("allOf"), list):
        raise UpdateError("the issue forms schema has no usable form_item branches")
    kept = []
    kept_consts = []
    for branch in form_item["allOf"]:
        const = _branch_const(branch)
        if const in VULNERABILITY_TYPES:
            kept.append(branch)
            kept_consts.append(const)
    if set(kept_consts) != set(VULNERABILITY_TYPES) or len(kept) != len(VULNERABILITY_TYPES):
        raise UpdateError(
            f"expected exactly the element branches {sorted(VULNERABILITY_TYPES)}, "
            f"kept {sorted(kept_consts)}"
        )
    form_item["allOf"] = kept

    if not isinstance(schema.get("properties"), dict):
        raise UpdateError("the issue forms schema has no usable properties object")
    if schema.get("additionalProperties") is not False:
        raise UpdateError(
            "the issue forms schema does not forbid additional top-level properties"
        )
    schema["properties"] = {
        key: value
        for key, value in schema["properties"].items()
        if key in VULNERABILITY_TOP_LEVEL
    }
    schema["required"] = ["name", "description", "body"]
    return schema


KNOWN_SCHEMA_DIALECTS = {
    "http://json-schema.org/draft-04/schema#",
    "http://json-schema.org/draft-06/schema#",
    "http://json-schema.org/draft-07/schema#",
    "https://json-schema.org/draft/2019-09/schema",
    "https://json-schema.org/draft/2020-12/schema",
}


def check_is_schema(name, data):
    """Raise unless the document is a valid, self-contained JSON Schema.

    An unknown dialect fails closed instead of being silently downgraded,
    and a $ref that resolves outside the document (file://, https://)
    is refused: the vendored schemas must never make validation read a
    local file or fetch a URL.
    """
    if isinstance(data, dict):
        dialect = data.get("$schema")
        if dialect is not None and dialect not in KNOWN_SCHEMA_DIALECTS:
            raise UpdateError(f"{name} declares an unknown dialect {dialect!r}")
    seen = set()
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if id(node) in seen:
                continue
            seen.add(id(node))
            ref = node.get("$ref")
            if isinstance(ref, str) and not ref.startswith("#"):
                raise UpdateError(
                    f"{name} contains a $ref outside the document: {ref!r}"
                )
            stack.extend(node.values())
        elif isinstance(node, list):
            if id(node) in seen:
                continue
            seen.add(id(node))
            stack.extend(node)
    try:
        validator_for(data).check_schema(data)
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"{name} is not a valid JSON Schema: {exc}") from exc


def build_artifacts(downloads):
    """Build the complete artifact set in memory.

    ``downloads`` maps a file name to the bytes fetched for it. Nothing is
    written to disk here, so a failure leaves the repository untouched.
    """
    for name in UPSTREAM_SCHEMAS:
        if name not in downloads:
            raise UpdateError(f"missing download for {name}")
    for name in UPSTREAM_THIRD_PARTY:
        if name not in downloads:
            raise UpdateError(f"missing download for {name}")

    # Sanity anchors: an empty or wrong upstream file must not be
    # promoted as the license/notice the schemas are redistributed under.
    license_text = downloads.get("third-party/LICENSE-Apache-2.0.txt", b"")
    if (
        b"Apache License" not in license_text
        or b"Version 2.0, January 2004" not in license_text
        or b"TERMS AND CONDITIONS FOR USE" not in license_text
        or len(license_text) < 5000
    ):
        raise UpdateError("downloaded LICENSE does not look like the Apache License")
    notice_text = downloads.get("third-party/NOTICE-SchemaStore.txt", b"")
    if b"JSON Schema Store" not in notice_text:
        raise UpdateError("downloaded NOTICE does not mention SchemaStore")

    def reject_duplicate_keys(pairs):
        mapping = {}
        for key, value in pairs:
            if key in mapping:
                raise ValueError(f"duplicate key {key!r}")
            mapping[key] = value
        return mapping

    parsed = {}
    for name in UPSTREAM_SCHEMAS:
        try:
            parsed[name] = json.loads(
                downloads[name].decode("utf-8"),
                object_pairs_hook=reject_duplicate_keys,
                parse_constant=lambda value: (_ for _ in ()).throw(
                    ValueError(f"non-JSON constant {value!r}")
                ),
            )
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError,
                ValueError) as exc:
            raise UpdateError(f"{name} could not be parsed as JSON: {exc}") from exc
        if not isinstance(parsed[name], dict) or not parsed[name].get("properties"):
            raise UpdateError(f"{name} does not look like a form schema")
        check_is_schema(name, parsed[name])

    # Semantic anchor for the chooser schema: a weakened upstream schema
    # (for example {"type": "object"}) must not be promoted, because it
    # would silently stop validating the issue template configuration.
    config_schema = parsed["github-issue-config.json"]
    config_properties = config_schema.get("properties")
    if (
        not isinstance(config_properties, dict)
        or not {"blank_issues_enabled", "contact_links"} <= set(config_properties)
        or config_schema.get("additionalProperties") is not False
    ):
        raise UpdateError(
            "github-issue-config.json does not look like the chooser schema"
        )

    issue_forms = apply_min_length_patch(parsed["github-issue-forms.json"])
    check_is_schema("github-issue-forms.json", issue_forms)
    vulnerability = derive_vulnerability_schema(issue_forms)
    check_is_schema("github-vulnerability-report-form.json", vulnerability)

    artifacts = {
        "github-issue-forms.json": encode_json(issue_forms),
        "github-issue-config.json": encode_json(parsed["github-issue-config.json"]),
        "github-vulnerability-report-form.json": encode_json(vulnerability),
    }
    for name in UPSTREAM_THIRD_PARTY:
        artifacts[name] = downloads[name]

    provenance = {
        "retrieved_utc": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "https://www.schemastore.org/",
        "upstream_repository": UPSTREAM_REPOSITORY,
        "upstream_license": UPSTREAM_LICENSE,
        "upstream_license_note": (
            "The vendored schema files carry no individual license header. They are "
            "distributed as part of the SchemaStore repository, which is licensed "
            "under Apache-2.0. A copy of that license is at "
            "schemas/third-party/LICENSE-Apache-2.0.txt and the upstream notice is "
            "at schemas/third-party/NOTICE-SchemaStore.txt."
        ),
        "modification_notice": {
            "key": MODIFICATION_KEY,
            "github-issue-forms.json": MODIFICATION_NOTE,
            "github-vulnerability-report-form.json": DERIVED_MODIFICATION_NOTE,
        },
        "schemas": {},
        "third_party": {},
    }

    for name, meta in UPSTREAM_SCHEMAS.items():
        provenance["schemas"][name] = {
            "upstream_url": meta["url"],
            "upstream_repository_path": meta["repository_path"],
            "upstream_sha256": sha256_bytes(downloads[name]),
            "vendored_sha256": sha256_bytes(artifacts[name]),
            "upstream_license": UPSTREAM_LICENSE,
            "patched": name == "github-issue-forms.json",
            "derived": False,
            "modification_notice_key": (
                MODIFICATION_KEY if name == "github-issue-forms.json" else None
            ),
        }

    derived_name = "github-vulnerability-report-form.json"
    provenance["schemas"][derived_name] = {
        "derived_from": "github-issue-forms.json",
        "upstream_url": (
            "https://docs.github.com/en/code-security/how-tos/report-and-fix-"
            "vulnerabilities/configure-vulnerability-reporting/"
            "configure-for-a-repository"
        ),
        "vendored_sha256": sha256_bytes(artifacts[derived_name]),
        "upstream_license": UPSTREAM_LICENSE,
        "license_note": (
            "Derived in this repository from github-issue-forms.json. The restriction "
            "to the element types and top-level keys documented by GitHub is NaaB "
            "Tech's own work. This is not a schema published by GitHub."
        ),
        "patched": False,
        "derived": True,
        "modification_notice_key": MODIFICATION_KEY,
    }

    for name, url in UPSTREAM_THIRD_PARTY.items():
        provenance["third_party"][name] = {
            "upstream_url": url,
            "upstream_sha256": sha256_bytes(downloads[name]),
            "vendored_sha256": sha256_bytes(artifacts[name]),
            "upstream_license": UPSTREAM_LICENSE,
            "role": "license text" if "LICENSE" in name else "upstream notice attribution",
        }

    artifacts["PROVENANCE.json"] = encode_json(provenance)
    return artifacts


def stage_artifacts(artifacts, staging_dir):
    """Write the artifact set into a staging directory.

    Every artifact path is checked against the staging directory, so a
    symbolic link cannot redirect a write outside it.
    """
    staging_root = os.path.realpath(staging_dir)
    for name, payload in artifacts.items():
        path = contained_path(
            staging_root, name, f"the staged artifact {name}", allow_missing=True
        )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # O_EXCL|O_NOFOLLOW: a pre-planted symlink or hardlink in the
        # staging area must not redirect the write to another file.
        # Re-staging over our own earlier regular file is allowed by
        # unlinking it first; a link (symbolic, or hard with nlink > 1)
        # is refused instead.
        if os.path.lexists(path):
            info = os.lstat(path)
            import stat as _stat

            if not _stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise UpdateError(
                    f"refusing to stage {name} over a link or special file"
                )
            os.unlink(path)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(path, flags, 0o644)
        except OSError as exc:
            raise UpdateError(f"could not stage {name}: {exc}") from exc
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())


def verify_staged(artifacts, staging_dir):
    """Verify that the staged files match what was built, before promotion."""
    staging_root = os.path.realpath(staging_dir)
    for name, payload in artifacts.items():
        path = contained_path(
            staging_root, name, f"the staged artifact {name}", allow_missing=True
        )
        if os.path.islink(path) or not os.path.isfile(path):
            raise UpdateError(f"staged file is missing or not regular: {name}")
        with open(path, "rb") as handle:
            staged = handle.read()
        if sha256_bytes(staged) != sha256_bytes(payload):
            raise UpdateError(f"staged file does not match the built artifact: {name}")
        if name.endswith(".json"):
            try:
                json.loads(
                    staged.decode("utf-8"),
                    parse_constant=lambda value: (_ for _ in ()).throw(
                        ValueError(f"non-JSON constant {value!r}")
                    ),
                )
            except (UnicodeDecodeError, ValueError) as exc:
                raise UpdateError(
                    f"staged file is not valid JSON: {name}: {exc}"
                ) from exc


def cleanup_transaction_dir(transaction_dir, backup_root):
    """Remove a transaction directory and the empty directories inside it.

    Directories are removed from the bottom up, so a nested artifact path such
    as ``third-party/NOTICE-SchemaStore.txt`` leaves no empty child directory
    behind. A directory that still holds a backup is never removed, and every
    path that could not be removed is returned.

    The transaction directory is checked against the backup root first, so a
    backup root that is a symbolic link pointing outside the repository cannot
    redirect the removal.
    """
    backup_root = os.path.realpath(backup_root)
    transaction_dir = contained_path(
        backup_root, os.path.basename(transaction_dir), "the transaction directory"
    )
    leftovers = []
    for dirpath, _dirnames, _filenames in os.walk(transaction_dir, topdown=False):
        try:
            os.rmdir(dirpath)
        except OSError:
            leftovers.append(dirpath)
    return leftovers


def acquire_update_lock(target_dir, trusted_root=None):
    """Take the update lock so two refreshes cannot run at the same time.

    Returns the path of the lock file. Raises UpdateError when another
    refresh already holds it.

    The schema directory is checked against the trusted root before the lock
    is created, so a schema directory that points outside the repository
    cannot redirect the lock file.
    """
    root = os.path.realpath(trusted_root) if trusted_root else canonical_repository_root()
    target_root = os.path.realpath(target_dir)
    if not _is_within(root, target_root):
        raise UpdateError(
            f"the schema directory is outside the repository {root}: {target_dir}"
        )
    path = contained_path(
        os.path.realpath(target_dir), LOCK_FILE_NAME, "the update lock", allow_missing=True
    )
    try:
        handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise UpdateError(
            f"another schema refresh appears to be running: {path} exists. "
            "If no refresh is in progress, remove that file and try again."
        ) from exc
    token = secrets.token_hex(16)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(f"pid={os.getpid()}\ntoken={token}\n")
    _LOCK_TOKENS[os.path.normpath(path)] = token
    return path


def release_update_lock(path):
    """Release the update lock. A failure here is reported, not raised.

    Only the lock this process acquired is removed: if the lock file was
    replaced (for example after a manual stale-lock removal and a second
    refresh taking its place), the replacement is left alone.
    """
    token = _LOCK_TOKENS.pop(os.path.normpath(path), None)
    if token is None:
        # This process never acquired the lock, so it must not delete a file
        # that may belong to a refresh in progress elsewhere.
        sys.stderr.write(
            f"update_schemas: the lock {path} was not acquired by this process; "
            "leaving it in place\n"
        )
        return
    try:
        with open(path, "rb") as handle:
            # Invalid UTF-8 in a foreign lock file must not crash the
            # release path and mask the refresh result.
            current = handle.read(65536).decode("utf-8", errors="replace")
    except OSError:
        current = None
    if current is None or f"token={token}" not in current.splitlines():
        # Empty, unreadable, or replaced content does not prove ownership: a
        # second refresh may have created the file and not written its token
        # yet. Leaving the file in place is the safe outcome in every case.
        sys.stderr.write(
            f"update_schemas: the lock {path} no longer carries this process's token; "
            "leaving it in place\n"
        )
        return
    try:
        os.remove(path)
    except OSError as exc:
        sys.stderr.write(f"update_schemas: could not remove the lock {path}: {exc}\n")


def rollback_summary(promotion_error, failures, transaction_dir):
    """Describe a rollback that did not fully succeed.

    A file whose original copy is recoverable is reported with the exact path
    of the backup that was kept. A file that the update created is reported as
    a residual file: it had no original copy, so there is no backup for it and
    nothing to restore. The two are never mixed up.
    """
    recoverable = [(name, path) for kind, name, path, _ in failures if kind == "backup"]
    residual = [(name, path) for kind, name, path, _ in failures if kind == "new"]
    missing = [(name, path) for kind, name, path, _ in failures if kind == "missing"]
    details = []
    if recoverable:
        details.append(
            "the original copies are recoverable and are kept in the transaction directory "
            f"{transaction_dir}: "
            + ", ".join(f"{name} at {path}" for name, path in recoverable)
        )
    if residual:
        details.append(
            "these files did not exist before the update, so there is no original backup "
            "for them; the files the update created could not be removed and are left in "
            "place, where they have to be inspected and removed by hand: "
            + ", ".join(f"{name} at {path}" for name, path in residual)
        )
    if missing:
        details.append(
            "the original backup of these files is missing, so the original content cannot "
            "be restored from the transaction; the promoted files are left in place, where "
            "they have to be inspected by hand: "
            + ", ".join(f"{name} at {path}" for name, path in missing)
        )
    summary = (
        f"promotion failed ({promotion_error}) and {len(failures)} file(s) could not "
        "be restored: " + ", ".join(name for _, name, _, _ in failures)
    )
    if details:
        summary = summary + ". " + ". ".join(details) + "."
    return summary


def promote(artifacts, staging_dir, target_dir, trusted_root=None):
    """Move the staged files into place, rolling back on failure.

    ``trusted_root`` is the directory that the schema directory and the
    staging directory must sit inside. It defaults to the repository root. The
    parameter exists so that the behavior can be exercised against a
    temporary directory without weakening the containment check.

    Each file is replaced individually, so a failure part way through can leave
    a mixture. The previous content of every file is kept in a backup
    directory until the promotion has fully succeeded.

    If the promotion fails, the backups are restored in reverse order and the
    original artifact set is left byte-for-byte unchanged. The restoration
    itself is failure-safe: a backup that cannot be restored is *not* deleted,
    because it is the only remaining recoverable copy of that file, and its
    location is reported instead.

    An artifact that did not exist before the promotion has no original copy
    and therefore no backup. If that file cannot be removed again during the
    rollback, it is reported as a residual file that is left in place, and it
    is never described as a recoverable copy.

    An artifact that did exist before the promotion, but whose backup is no
    longer on disk, is a third case. The original content cannot be restored,
    and removing the promoted file would not restore it either, so the
    promoted file is left in place. The rollback is recorded as incomplete,
    and the report says that the original backup is missing.

    This is an exception rollback, not a filesystem transaction. A crash or a
    power loss between two replacements can still leave a mixture, and the
    backup directory is what makes that recoverable by hand.
    """
    repository_root = (
        os.path.realpath(trusted_root) if trusted_root else canonical_repository_root()
    )
    target_root = os.path.realpath(target_dir)
    if not _is_within(repository_root, target_root):
        raise UpdateError(
            f"the schema directory is outside the repository {repository_root}: {target_dir}"
        )
    staging_root = os.path.realpath(staging_dir)
    if not _is_within(repository_root, staging_root):
        raise UpdateError(
            f"the staging directory is outside the repository {repository_root}: {staging_dir}"
        )
    # The backup root is checked before it is created, so a symbolic link
    # pointing outside the repository cannot redirect the backups.
    backup_root = contained_path(
        target_root, BACKUP_DIR_NAME, "the backup directory", allow_missing=True
    )
    os.makedirs(backup_root, exist_ok=True)
    # A unique directory per transaction. A later transaction can therefore
    # never overwrite the recovery copy of an earlier one.
    transaction_dir = tempfile.mkdtemp(prefix=TRANSACTION_PREFIX, dir=backup_root)
    backups = {}        # name -> backup path, or None when the file is new
    promoted = []        # names that were successfully replaced
    restored = set()     # names whose original content is back in place
    # Each entry is (kind, name, path, error). The kind says what the
    # failure means: "backup" when the original copy is recoverable and was
    # deliberately kept, "new" when the artifact did not exist before the
    # promotion and the file the promotion created could not be removed, and
    # "missing" when the original copy is recorded but no longer on disk.
    failures = []
    succeeded = False

    try:
        for name in artifacts:
            source = contained_path(
                staging_root, name, f"the staged artifact {name}", allow_missing=True
            )
            # The target is checked before it is read, backed up or replaced,
            # so an artifact that is a symbolic link pointing outside the
            # repository is rejected rather than followed.
            target = contained_path(
                target_root, name, f"the target for {name}", allow_missing=True
            )
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.exists(target):
                # The backup keeps the nested artifact layout.
                backup = contained_path(
                    transaction_dir, name, f"the backup for {name}", allow_missing=True
                )
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                # Record the intended backup path before copying, so that a
                # copy that fails part way leaves a tracked partial file the
                # cleanup below removes instead of an orphaned one.
                backups[name] = backup
                shutil.copy2(target, backup)
            else:
                backups[name] = None
            os.replace(source, target)
            promoted.append(name)
        succeeded = True
    except Exception as promotion_error:
        for name in reversed(promoted):
            backup = backups.get(name)
            # An artifact that did not exist before the promotion has no
            # original copy, and therefore no backup to restore from.
            has_original = backup is not None
            recoverable = has_original and os.path.exists(backup)
            target = None
            restore = None
            try:
                target = contained_path(
                    target_root, name, f"the target for {name}", allow_missing=True
                )
                if has_original and not recoverable:
                    # The artifact existed before the promotion, but its backup
                    # is no longer on disk. The original content cannot be
                    # restored, and removing the promoted file would not
                    # restore it either. The file is therefore left in place,
                    # to be inspected by hand, and the rollback is recorded
                    # as incomplete.
                    failures.append(("missing", name, target, None))
                    sys.stderr.write(
                        f"update_schemas: the original backup of {name} is missing, so the "
                        "original content cannot be restored\n"
                        f"update_schemas: the promoted file is left at {target} and has to be "
                        "inspected by hand\n"
                    )
                    continue
                if recoverable:
                    # Copy to a uniquely named temporary file in the target
                    # directory and move it into place, so the destination
                    # is never left partially overwritten and a pre-existing
                    # file is never clobbered through a predictable name.
                    restore_dir = os.path.dirname(target)
                    os.makedirs(restore_dir, exist_ok=True)
                    fd, restore = tempfile.mkstemp(
                        prefix=os.path.basename(name) + ".",
                        suffix=".naabtech-restore",
                        dir=restore_dir,
                    )
                    os.close(fd)
                    shutil.copy2(backup, restore)
                    os.replace(restore, target)
                    restored.add(name)
                elif os.path.lexists(target):
                    os.remove(target)
                    restored.add(name)
            except Exception as rollback_error:
                shown_target = target or os.path.join(
                    target_root, name.replace("/", os.sep)
                )
                # A restore that failed part way may leave its temporary
                # file behind; remove it best-effort so it is not mistaken
                # for repository content, and report it if it survives.
                if restore is not None and os.path.lexists(restore):
                    try:
                        os.remove(restore)
                    except OSError:
                        failures.append(("new", name, restore, rollback_error))
                        sys.stderr.write(
                            f"update_schemas: the restore file for {name} is left "
                            f"at {restore} and has to be removed by hand\n"
                        )
                if has_original and not recoverable:
                    failures.append(("missing", name, shown_target, rollback_error))
                    sys.stderr.write(
                        f"update_schemas: the original backup of {name} is missing, so the "
                        "original content cannot be restored\n"
                        f"update_schemas: the promoted file is left at {shown_target} and has "
                        "to be inspected by hand\n"
                    )
                elif recoverable:
                    failures.append(("backup", name, backup, rollback_error))
                    # The backup is the only recoverable copy of this file. It
                    # is deliberately kept, and its location is reported.
                    sys.stderr.write(
                        f"update_schemas: could not restore {name}: {rollback_error}\n"
                        f"update_schemas: the recoverable copy is kept at {backup}\n"
                    )
                else:
                    # The artifact did not exist before the promotion, so
                    # there is no original copy and no backup to keep. The
                    # file that the promotion created is left behind, and it
                    # has to be inspected and removed by hand.
                    failures.append(("new", name, shown_target, rollback_error))
                    sys.stderr.write(
                        f"update_schemas: could not remove the newly created {name}: "
                        f"{rollback_error}\n"
                        f"update_schemas: {name} did not exist before the update, so there is "
                        "no original backup for it\n"
                        f"update_schemas: the file the update created is left at {shown_target} "
                        "and has to be inspected and removed by hand\n"
                    )
        if failures:
            raise RollbackError(
                rollback_summary(promotion_error, failures, transaction_dir)
            ) from promotion_error
        raise
    finally:
        for name, backup in backups.items():
            if not backup or not os.path.exists(backup):
                continue
            # A backup is removed when the file was restored, when the file
            # was never replaced, or when the whole promotion succeeded. A
            # backup that was not restored is the only recoverable copy and
            # is never removed.
            if not (succeeded or name in restored or name not in promoted):
                continue
            try:
                os.remove(backup)
            except OSError as cleanup_error:
                sys.stderr.write(
                    f"update_schemas: could not remove the backup for {name}: {cleanup_error}\n"
                )
        if not failures:
            # Only this transaction's directory is cleaned, and only the empty
            # directories inside it. A recovery directory from an earlier
            # transaction, or one that still holds an un-restored backup, is
            # never removed.
            try:
                leftovers = cleanup_transaction_dir(transaction_dir, backup_root)
            except Exception as cleanup_error:  # noqa: BLE001 - reported, never masking
                sys.stderr.write(
                    f"update_schemas: could not clean the transaction directory "
                    f"{transaction_dir}: {cleanup_error}\n"
                )
                leftovers = []
            for leftover in leftovers:
                sys.stderr.write(
                    f"update_schemas: could not remove {leftover}\n"
                )
            # The backup root is removed only when it is empty, so an earlier
            # recovery directory is never destroyed.
            with contextlib.suppress(OSError):
                os.rmdir(backup_root)


def refresh(root=None):
    """Run a complete refresh. Returns the artifact set that was promoted.

    ``root`` is the repository the schema directory must sit inside. It
    defaults to the repository that holds this script.
    """
    # The canonical schema directory is resolved first. If it is a symbolic
    # link pointing outside the repository, the refresh stops before anything
    # is read, created or written.
    repository_root = canonical_repository_root(root)
    # Containment is established before anything is created: a missing
    # schemas directory is created only at its checked location, and a
    # schemas path that resolves outside the repository is rejected here,
    # before the lock, staging, or any write exists.
    schema_dir = contained_path(
        repository_root, "schemas", "the schemas directory", allow_missing=True
    )
    if not os.path.lexists(schema_dir):
        try:
            os.makedirs(schema_dir)
        except OSError as exc:
            raise UpdateError(
                f"the schemas directory could not be created: {schema_dir}: {exc}"
            ) from exc
    lock_path = acquire_update_lock(schema_dir, repository_root)
    staging_dir = None
    try:
        downloads = {}
        for name, meta in UPSTREAM_SCHEMAS.items():
            print(f"fetching {meta['url']}")
            downloads[name] = download(meta["url"])
        for name, url in UPSTREAM_THIRD_PARTY.items():
            print(f"fetching {url}")
            downloads[name] = download(url)

        artifacts = build_artifacts(downloads)

        staging_dir = tempfile.mkdtemp(prefix=".staging-", dir=schema_dir)
        stage_artifacts(artifacts, staging_dir)
        verify_staged(artifacts, staging_dir)
        promote(artifacts, staging_dir, schema_dir, repository_root)
    finally:
        if staging_dir:
            shutil.rmtree(staging_dir, ignore_errors=True)
        release_update_lock(lock_path)

    for name in artifacts:
        print(f"promoted schemas/{name}")
    return artifacts


def main():
    args = sys.argv[1:]
    if args in (["-h"], ["--help"]):
        print("usage: python scripts/update_schemas.py  # refresh vendored schemas")
        return 0
    if args:
        # Unknown arguments must never be ignored: this script writes to the
        # repository, so a mistyped or unsupported flag (for example a hoped-
        # for --dry-run) has to stop here instead of starting a refresh.
        sys.stderr.write("usage: python scripts/update_schemas.py  # refresh vendored schemas\n")
        return 2
    try:
        refresh()
    except RollbackError as exc:
        # The rollback did not fully succeed, so the schema directory may hold
        # partially updated files. Saying otherwise would be wrong.
        sys.stderr.write(
            "schema refresh failed and the rollback was INCOMPLETE.\n"
            f"  {exc}\n"
            "  The schema directory may contain partially updated files. The files that\n"
            "  had an original copy can be restored from the recovery directory above.\n"
            "  The files that the update created could not be removed; they are named in\n"
            "  the message above, and they have to be inspected and removed by hand.\n"
            "  Where an original backup is missing, the original content cannot be restored,\n"
            "  and the promoted file is left in place for inspection.\n"
            "  Do not run the refresh again before the schema directory has been checked.\n"
        )
        return 1
    except UpdateError as exc:
        sys.stderr.write(
            f"schema refresh failed: {exc}\n"
            "  The refresh was stopped. The schema directory is only guaranteed to be\n"
            "  unchanged when the failure happened before the promotion step.\n"
        )
        return 1
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(
            f"schema refresh failed with an unexpected error: {type(exc).__name__}: {exc}\n"
            "  The state of the schema directory cannot be asserted. Check it before\n"
            "  running the refresh again.\n"
        )
        return 1
    print("\nSchemas updated. Review schemas/README.md and re-run the validation tests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
