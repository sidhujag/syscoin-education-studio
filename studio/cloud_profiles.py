"""Deployment-owned native profiles. A change to any option changes the source approval."""
import json
import os
from pathlib import PurePosixPath
import re

from .org_engineering import Refused

_REGRESSION = {
    "cpp": "src/test/studio_regression.cpp",
    "go": "studio_regression_test.go",
    "rust": "tests/studio_regression.rs",
    "typescript": "tests/studio_regression.test.ts",
}

_ERROR = "Set CLOUD_ENGINEERING_PROFILES to registered repositories with fixed native profiles and Sandbox snapshots."


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise Refused(_ERROR)
    return result


def parse(value):
    if not isinstance(value, dict) or set(value) - {"profile", "snapshot", "module", "build"}:
        raise Refused(_ERROR)
    if not all(isinstance(v, str) for v in value.values()):
        raise Refused(_ERROR)
    profile = value.get("profile")
    if (profile not in _REGRESSION
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{2,159}", value.get("snapshot",""))):
        raise Refused(_ERROR)
    module = value.get("module", "")
    if module and (len(module) > 180 or any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*",part)
                                            for part in module.split("/"))):
        raise Refused(_ERROR)
    if "build" in value and (profile != "cpp" or value["build"] not in ("cmake", "autotools")):
        raise Refused(_ERROR)
    return value


def configured(names):
    try:
        values = json.loads(os.getenv("CLOUD_ENGINEERING_PROFILES","{}"), object_pairs_hook=_unique)
        if not isinstance(values,dict) or set(values).difference(names):
            raise Refused(_ERROR)
        return {name:json.dumps(parse(value),sort_keys=True,separators=(",",":"))
                for name,value in values.items()}
    except (ValueError,TypeError,RecursionError):
        raise Refused(_ERROR) from None


def decode(runner):
    try:
        return parse(json.loads(runner, object_pairs_hook=_unique))
    except (ValueError,TypeError,RecursionError):
        raise Refused(_ERROR) from None


def guidance(profile):
    target = profile["profile"]
    guidance = {
        "cpp":"Write one standalone C++20 main using <cassert> assertions and the actual implementation. "
                   "Include the implementation if necessary. The compiler includes the project root and src.",
        "go":"Use the selected Go package. Define TestStudioRegression(t *testing.T), with "
                      "t.Errorf or t.Fatalf from that test file on mismatched output.",
        "rust":"Use one public-API Cargo integration test #[test] fn studio_regression() with assert_eq!.",
        "typescript":"Use a Vitest test named exactly 'studio regression', importing the actual implementation. "
                  "Use expect(...).toEqual(...) and deterministic fixtures.",
    }
    return dict(test_pattern=str(PurePosixPath(profile.get("module","")) / _REGRESSION[target]),
                guidance=guidance[target]+" The same single regression must run against base and head.")


def scope(profile):
    labels={"cpp":"C++20 regression and "+profile.get("build","cmake")+" build and tests",
            "go":"Go package regression, build and tests below the selected path",
            "rust":"Cargo integration regression, locked build and crate tests",
            "typescript":"TypeScript type check, Vitest regression and project suite"}
    return labels[profile["profile"]] + " · " + (profile.get("module") or "repository root")
