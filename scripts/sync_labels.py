#!/usr/bin/env python3
"""Synchronize standard labels across NaaB Tech repositories.

The default issue forms in NaaBTech/.github apply 'bug', 'enhancement',
and 'question'. GitHub applies a label only if it already exists in the
destination repository.

This tool helps organization maintainers audit or create the standard label
set in any NaaB Tech repository through the GitHub API, and can export the
equivalent GitHub CLI (gh) commands instead of calling the API.

Usage:
    python scripts/sync_labels.py --dry-run
    GITHUB_TOKEN=... python scripts/sync_labels.py --repo NaaBTech/<repository>
    (pass the token through the environment, never on the command line,
    where it would be visible in process listings and shell history;
    there is deliberately no --token option)
    python scripts/sync_labels.py --export-gh --repo NaaBTech/<repository>
"""

import argparse
import http.client
import json
import os
import re
import shlex
import sys
import urllib.error
import urllib.parse
import urllib.request

EXPECTED_OWNER = "naabtech"
REPO_NAME_PATTERN = re.compile(r"[A-Za-z0-9._-]+")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects, so the Authorization header is never forwarded.

    The default redirect handler copies request headers -- including the
    bearer token -- to the redirect target and can turn a POST into a GET
    that answers 200 without creating anything. The labels endpoint never
    needs a redirect, so a 3xx is surfaced as an error instead.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# ProxyHandler({}) disables proxy environment variables: a stray
# HTTPS_PROXY must not reroute requests carrying the bearer token.
_API_OPENER = urllib.request.build_opener(
    _NoRedirectHandler(), urllib.request.ProxyHandler({})
)


def _open(request, timeout=30):
    """Open one API request without following redirects."""
    return _API_OPENER.open(request, timeout=timeout)

# The standard NaaB Tech label set: (name, color, description)
STANDARD_LABELS = [
    {
        "name": "bug",
        "color": "d73a4a",
        "description": "Something is not working or behaving as documented.",
    },
    {
        "name": "enhancement",
        "color": "a2eeef",
        "description": "New feature request or improvement to existing functionality.",
    },
    {
        "name": "question",
        "color": "d876e3",
        "description": "Usage questions, configuration help, or general inquiry.",
    },
    {
        "name": "documentation",
        "color": "0075ca",
        "description": "Improvements or additions to documentation and guides.",
    },
    {
        "name": "security",
        "color": "e11d48",
        "description": "Security improvement, hardening, or advisory remediation.",
    },
    {
        "name": "dependencies",
        "color": "0366d6",
        "description": "Pull requests that update dependency files or tooling.",
    },
    {
        "name": "major",
        "color": "d93f0b",
        "description": "Breaking change; the next release is a major version bump.",
    },
    {
        "name": "breaking-change",
        "color": "b60205",
        "description": "Contains a breaking API or behavior change.",
    },
    {
        "name": "minor",
        "color": "fbca04",
        "description": "Backward-compatible feature; the next release is a minor version bump.",
    },
    {
        "name": "good first issue",
        "color": "7057ff",
        "description": "Scoped, well-described issue suitable for a first contribution.",
    },
    {
        "name": "help wanted",
        "color": "008672",
        "description": "Maintainers welcome outside help on this issue.",
    },
    {
        "name": "patch",
        "color": "0e8a16",
        "description": "Bug fix or small change; the next release is a patch version bump.",
    },
]


def is_valid_repo(repo):
    """Return True when repo is an 'owner/repository' of this organization.

    The owner must be the NaaB Tech organization (in any letter case): this
    tool holds an organization-scoped token and must never be pointed at
    another owner's repository. The name must be one a GitHub repository can
    actually have -- in particular not '.' or '..', which would turn the
    API URL into a dot-segment traversal instead of a clean rejection.
    """
    if not isinstance(repo, str):
        return False
    parts = repo.split("/")
    if len(parts) != 2:
        return False
    owner, name = parts
    if owner.casefold() != EXPECTED_OWNER:
        return False
    if not 1 <= len(name) <= 100:
        return False
    if name in (".", "..") or name.endswith(".") or name.lower().endswith(".git"):
        return False
    return REPO_NAME_PATTERN.fullmatch(name) is not None


def _read_error_body(exc):
    """Read up to 64 KiB of an HTTP error body without raising."""
    try:
        return exc.read(65536)
    except (AttributeError, OSError, ValueError, http.client.HTTPException):
        return b""


def _body_reports_already_exists(body):
    """True when an API error body carries the already_exists code."""
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return b"already_exists" in body.lower()
    if isinstance(parsed, dict):
        errors = parsed.get("errors")
        if not isinstance(errors, list):
            return False
        return any(
            isinstance(item, dict) and item.get("code") == "already_exists"
            for item in errors
        )
    return False


def _format_error_detail(exc, body):
    """One-line, token-free description of an HTTP error for stderr."""
    parts = [f"HTTP {exc.code} {exc.reason}".strip()]
    if body:
        text = " ".join(body.decode("utf-8", errors="replace").split())
        if text:
            parts.append(text[:300])
            # Preserve the structured already_exists signal even when a
            # long error body pushes it past the display limit.
            if _body_reports_already_exists(body):
                parts.append("already_exists")
    headers = getattr(exc, "headers", None) or {}
    for header in ("Retry-After", "X-RateLimit-Remaining", "X-RateLimit-Reset"):
        value = headers.get(header) if hasattr(headers, "get") else None
        if value:
            parts.append(f"{header}: {value}")
    return "; ".join(parts)


def _error_detail(exc):
    """One-line, token-free description of an HTTP error for stderr."""
    return _format_error_detail(exc, _read_error_body(exc))


def _double_quote(value):
    """Quote a value for a POSIX double-quoted shell context.

    The exported commands are meant to be pasted into a shell, so characters
    that stay special inside double quotes must be escaped even though the
    current label texts contain none of them.
    """
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
        .replace("!", "\\!")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def export_gh_commands(repo=None):
    """Output gh CLI commands to create the standard labels."""
    target = f" --repo {shlex.quote(repo)}" if repo else ""
    lines = [
        f"# Standard labels for NaaB Tech repositories{target}",
        "# --force creates each label or overwrites its color and",
        "# description if it already exists; review before pasting.",
    ]
    for label in STANDARD_LABELS:
        lines.append(
            f"gh label create {_double_quote(label['name'])} "
            f"--color {_double_quote(label['color'])} "
            f"--description {_double_quote(label['description'])} --force{target}"
        )
    return "\n".join(lines)


def _read_body(response):
    """Read a bounded response body, returning b'' on any failure."""
    try:
        return response.read(65536) or b""
    except Exception:  # noqa: BLE001 - a failed read is a failed sync
        return b""


def _response_matches(body, label):
    """True when an API response body carries the requested label fields.

    A bare 2xx is not proof the label now has the standard color and
    description; verify the returned object instead of trusting status.
    """
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(parsed, dict):
        return False
    return (
        isinstance(parsed.get("name"), str)
        and parsed["name"].casefold() == label["name"].casefold()
        and isinstance(parsed.get("color"), str)
        and parsed["color"].lower().lstrip("#") == label["color"].lower()
        and parsed.get("description") == label["description"]
    )


def sync_api(repo, token, dry_run=False):
    """Create or update labels via GitHub REST API."""
    if not is_valid_repo(repo):
        sys.stderr.write(
            f"error: invalid repository '{repo}'. Expected 'owner/repository'.\n"
        )
        return 1

    if dry_run:
        print(f"[dry-run] Would sync {len(STANDARD_LABELS)} standard labels to {repo}:")
        for label in STANDARD_LABELS:
            print(f"  - {label['name']} (#{label['color']}): {label['description']}")
        return 0

    if not isinstance(token, str) or not token.strip():
        sys.stderr.write(
            "error: a GitHub token in the GITHUB_TOKEN environment variable "
            "is required to apply labels.\n"
        )
        return 1
    token = token.strip()

    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", token):
        # Never echo the value: a malformed token (for example one with
        # an embedded newline from a copied secret) would otherwise end
        # up in a traceback or log line.
        sys.stderr.write(
            "error: the supplied token contains characters a GitHub token "
            "cannot contain; check for stray whitespace or a truncated copy.\n"
        )
        return 1

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "NaaBTech-Label-Sync",
    }

    owner, name = repo.split("/", 1)
    url = (
        f"https://api.github.com/repos/{urllib.parse.quote(owner, safe='')}/"
        f"{urllib.parse.quote(name, safe='')}/labels"
    )
    fatal_codes = (401, 403, 429)
    fatal_post_codes = (401, 403, 404, 429)
    success = 0
    for label in STANDARD_LABELS:
        payload = json.dumps(label).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with _open(req, timeout=30) as resp:
                status = resp.status
                response_body = _read_body(resp)
        except urllib.error.HTTPError as exc:
            error_body = _read_error_body(exc)
            detail = _format_error_detail(exc, error_body)
            if exc.code == 422 and _body_reports_already_exists(error_body):
                # The label already exists; update it via PATCH. The update
                # endpoint takes new_name/color/description, not name.
                patch_payload = json.dumps(
                    {
                        "new_name": label["name"],
                        "color": label["color"],
                        "description": label["description"],
                    }
                ).encode("utf-8")
                patch_url = f"{url}/{urllib.parse.quote(label['name'], safe='')}"
                patch_req = urllib.request.Request(
                    patch_url, data=patch_payload, headers=headers, method="PATCH"
                )
                try:
                    with _open(patch_req, timeout=30) as patch_resp:
                        patch_status = patch_resp.status
                        patch_body = _read_body(patch_resp)
                except urllib.error.HTTPError as patch_exc:
                    patch_detail = _error_detail(patch_exc)
                    sys.stderr.write(f"failed to update {label['name']}: {patch_detail}\n")
                    if patch_exc.code in fatal_codes:
                        break
                    continue
                except (urllib.error.URLError, OSError, http.client.HTTPException) as patch_exc:
                    sys.stderr.write(f"failed to update {label['name']}: {patch_exc}\n")
                    continue
                if patch_status == 200 and _response_matches(patch_body, label):
                    print(f"updated: {label['name']}")
                    success += 1
                elif patch_status == 200:
                    sys.stderr.write(
                        f"failed to update {label['name']}: the API response "
                        "does not carry the requested name/color/description\n"
                    )
                else:
                    sys.stderr.write(
                        f"failed to update {label['name']}: unexpected HTTP {patch_status}\n"
                    )
                continue
            sys.stderr.write(f"failed to create {label['name']}: {detail}\n")
            if exc.code in fatal_post_codes:
                sys.stderr.write("stopping: the error above affects every remaining label\n")
                break
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            sys.stderr.write(f"failed to create {label['name']}: {exc}\n")
        else:
            if status in (200, 201) and _response_matches(response_body, label):
                print(f"created: {label['name']}")
                success += 1
            elif status in (200, 201):
                sys.stderr.write(
                    f"failed to create {label['name']}: the API response "
                    "does not carry the requested name/color/description\n"
                )
            else:
                sys.stderr.write(
                    f"failed to create {label['name']}: unexpected HTTP {status}\n"
                )

    print(f"\nSynced {success}/{len(STANDARD_LABELS)} labels to {repo}.")
    return 0 if success == len(STANDARD_LABELS) else 1


def main():
    parser = argparse.ArgumentParser(
        description="Audit and synchronize standard labels across NaaB Tech repositories."
    )
    parser.add_argument(
        "--repo",
        default=None,
        help=(
            "Target repository (e.g. NaaBTech/my-project). Required when "
            "applying labels or exporting commands, so a bare invocation "
            "cannot mutate a default repository by accident."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview standard labels without making API calls.",
    )
    parser.add_argument(
        "--export-gh",
        action="store_true",
        help="Print equivalent 'gh label create' commands.",
    )

    args = parser.parse_args()

    if args.export_gh and args.dry_run:
        sys.stderr.write("error: --export-gh and --dry-run cannot be combined.\n")
        return 2
    if not args.repo:
        if args.dry_run:
            args.repo = "NaaBTech/.github"
        else:
            sys.stderr.write(
                "error: --repo is required when applying labels or "
                "exporting commands (for example --repo NaaBTech/my-project).\n"
            )
            return 2
    if args.export_gh:
        if not is_valid_repo(args.repo):
            sys.stderr.write(
                f"error: invalid repository '{args.repo}'. Expected 'owner/repository'.\n"
            )
            return 1
        print(export_gh_commands(args.repo))
        return 0

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    return sync_api(args.repo, token, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
