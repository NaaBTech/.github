#!/usr/bin/env python3
"""Policy tests for the reusable Dependabot auto-merge workflow.

The eligibility gate lives inline in reusable-auto-merge.yml (a reusable
workflow cannot rely on a script in the calling repository), so these
tests extract that step's script and run it against fixture metadata:
patch/minor updates merge, major and 0.x minor updates do not,
github-actions updates merge only when the PR diff pins them to a full
commit SHA, and missing or inconsistent metadata fails closed. Static
assertions pin the surrounding contract: named required checks are
mandatory, native auto-merge is never queued, and required checks must
be present with a 'success' conclusion.

Usage:
    python scripts/test_auto_merge_policy.py
"""

import json
import os
import stat
import subprocess
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "reusable-auto-merge.yml")
PATCH = "version-update:semver-patch"
MINOR = "version-update:semver-minor"
MAJOR = "version-update:semver-major"
SHA = "0123456789abcdef0123456789abcdef01234567"

FAILURES = []


def check(label, condition, detail=""):
    if condition:
        print(f"ok   {label}")
    else:
        print(f"FAIL {label} {detail}")
        FAILURES.append(label)


def dependency(name="left-pad", ecosystem="npm_and_yarn", update_type=PATCH,
               previous="1.2.3", new="1.2.4"):
    return {
        "dependencyName": name,
        "dependencyType": "direct:production",
        "updateType": update_type,
        "directory": "/",
        "packageEcosystem": ecosystem,
        "targetBranch": "main",
        "prevVersion": previous,
        "newVersion": new,
    }


def gate_script(workflow):
    steps = workflow["jobs"]["auto-merge"]["steps"]
    for step in steps:
        if step.get("name") == "Verify update eligibility":
            return step["run"]
    raise AssertionError("gate step not found")


def run_gate(script, dependencies=None, update_type=PATCH, required="CI",
             author="dependabot[bot]", files=None, extra_env=None):
    """Run the extracted gate; return (exit_code, eligible, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        output_path = os.path.join(tmp, "github_output")
        env = dict(os.environ)
        env.update({
            "GITHUB_OUTPUT": output_path,
            "GH_TOKEN": "test-token",
            "PR_NUMBER": "7",
            "REPO": "NaaBTech/example",
            "PR_AUTHOR": author,
            "UPDATE_TYPE": update_type,
            "UPDATED_DEPENDENCIES_JSON": (
                "" if dependencies is None else json.dumps(dependencies)
            ),
            "REQUIRED_CHECKS": required,
            "ALLOW_NO_REQUIRED": "false",
            "ALLOW_NATIVE": "false",
        })
        if files is not None:
            # A fake `gh` that answers the PR-files query with the fixture.
            fixture = os.path.join(tmp, "files.json")
            with open(fixture, "w", encoding="utf-8") as handle:
                for item in files:
                    handle.write(json.dumps(item) + "\n")
            fake_gh = os.path.join(tmp, "gh")
            with open(fake_gh, "w", encoding="utf-8") as handle:
                handle.write('#!/bin/sh\ncat "$FAKE_GH_FILES"\n')
            os.chmod(fake_gh, os.stat(fake_gh).st_mode | stat.S_IEXEC)
            env["FAKE_GH_FILES"] = fixture
            env["PATH"] = tmp + os.pathsep + env["PATH"]
        if extra_env:
            env.update(extra_env)
        result = subprocess.run(
            ["bash", "-c", script], env=env, capture_output=True,
            text=True, timeout=60, check=False,
        )
        eligible = None
        if os.path.exists(output_path):
            with open(output_path, encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("eligible="):
                        eligible = line.strip().endswith("=true")
        return result.returncode, eligible, result.stdout + result.stderr


def actions_files(uses_value):
    patch = (
        "@@ -1,3 +1,3 @@\n"
        "-      - uses: actions/checkout@v4\n"
        f"+      - uses: {uses_value}  # v4.2.2\n"
    )
    return [{"filename": ".github/workflows/ci.yml", "patch": patch}]


def main():
    with open(WORKFLOW, encoding="utf-8") as handle:
        text = handle.read()
        workflow = yaml.safe_load(text)
    script = gate_script(workflow)

    cases = [
        ("patch update merges", [dependency()], PATCH, True),
        ("minor update from 1.x merges",
         [dependency(update_type=MINOR, new="1.3.0")], MINOR, True),
        ("minor update from 0.x never merges",
         [dependency(update_type=MINOR, previous="0.2.3", new="0.3.0")],
         MINOR, False),
        ("patch update of 0.x merges",
         [dependency(previous="0.2.3", new="0.2.4")], PATCH, True),
        ("major update never merges",
         [dependency(update_type=MAJOR, new="2.0.0")], MAJOR, False),
        ("a major entry in a group blocks the group",
         [dependency(), dependency(name="other", update_type=MAJOR,
                                   new="2.0.0")], MAJOR, False),
        ("missing metadata fails closed", None, PATCH, False),
        ("empty dependency list fails closed", [], PATCH, False),
        ("missing previous version fails closed",
         [dependency(previous="")], PATCH, False),
        ("unverifiable version fails closed",
         [dependency(previous="latest", new="1.2.4")], PATCH, False),
        ("patch label on a minor change fails closed",
         [dependency(new="1.3.0")], PATCH, False),
        ("minor label on a major change fails closed",
         [dependency(update_type=MINOR, new="2.0.0")], MINOR, False),
        ("unknown update type fails closed",
         [dependency()], "version-update:semver-unknown", False),
    ]
    for label, deps, update_type, expected in cases:
        code, eligible, output = run_gate(script, deps, update_type)
        check(label, code == 0 and eligible is expected,
              f"(exit={code} eligible={eligible} {output.strip()})")

    actions = [dependency(name="actions/checkout", ecosystem="github_actions",
                          update_type=MINOR, previous="4.1.0", new="4.2.0")]
    code, eligible, output = run_gate(
        script, actions, MINOR, files=actions_files(f"actions/checkout@{SHA}"))
    check("SHA-pinned github-actions minor merges",
          code == 0 and eligible is True, output.strip())
    code, eligible, output = run_gate(
        script, actions, MINOR, files=actions_files("actions/checkout@v4.2.2"))
    check("tag-pinned github-actions update never merges",
          code == 0 and eligible is False, output.strip())
    code, eligible, output = run_gate(
        script, actions, MINOR,
        files=[{"filename": ".github/workflows/ci.yml", "patch": None}])
    check("unverifiable actions diff fails closed",
          code == 0 and eligible is False, output.strip())
    code, eligible, output = run_gate(
        script, actions, MINOR, files=actions_files(f"other/action@{SHA}"))
    check("SHA pin for a different action does not verify the update",
          code == 0 and eligible is False, output.strip())

    code, eligible, _ = run_gate(script, [dependency()], PATCH, required="")
    check("empty required-checks fails the run closed",
          code != 0 and eligible is False)
    code, eligible, _ = run_gate(
        script, [dependency()], PATCH, required="",
        extra_env={"ALLOW_NO_REQUIRED": "true", "ALLOW_NATIVE": "true"})
    check("deprecated opt-outs cannot waive required checks",
          code != 0 and eligible is False)
    code, eligible, _ = run_gate(
        script, None, "", author="github-actions[bot]")
    check("automation-branch path needs no Dependabot metadata",
          code == 0 and eligible is True)

    inputs = workflow[True]["workflow_call"]["inputs"]
    check("required-checks input exists", "required-checks" in inputs)
    check("deprecated opt-outs default off",
          inputs["allow-no-required-checks"]["default"] is False
          and inputs["allow-native-auto-merge"]["default"] is False)
    check("native auto-merge is never queued",
          "--disable-auto" in text and " --auto " not in text
          and '"--auto"' not in text)
    check("queued native auto-merge is revoked",
          "revoke-stale-auto-merge" in workflow["jobs"])
    check("required checks must conclude success",
          '.conclusion == "success"' in text
          and "required_checks_satisfied" in text)
    check("merge is pinned to the vetted head SHA",
          'sha="${HEAD_SHA}"' in text)

    if FAILURES:
        print(f"\n{len(FAILURES)} auto-merge policy test(s) failed")
        return 1
    print("\nAll auto-merge policy tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
