"""Check a proposed Studio Apps file without launching or contacting any provider."""
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(args):
    if len(args) != 1 or args[0].startswith("-"):
        help_requested = args in (["-h"], ["--help"])
        print("Usage: python -IB scripts/check_apps.py FILE", file=sys.stdout if help_requested else sys.stderr)
        return 0 if help_requested else 2
    try:
        from studio import app_native, app_mcp, org_apps
    except ImportError:
        print("Run this helper in the Studio API Python environment.", file=sys.stderr)
        return 2
    try:
        path = Path(args[0])
        if not path.is_file():
            raise OSError()
        with path.open("rb") as source:
            apps, _, _ = org_apps.Hub(native=app_native.registry()).parse(source, preflight=True)
        managed = sum(a.managed for a in apps.values())
        print(f"Valid Apps file. Installations {len(apps)}, managed {managed}. No provider or credential checks.")
        return 0
    except app_mcp.ConfigError as e:
        problem = str(e)
    except json.JSONDecodeError as e:
        problem = f"Check JSON at line {e.lineno}, column {e.colno}."
    except OSError:
        problem = "Choose a readable file."
    except (ValueError, TypeError, RecursionError, OverflowError):
        problem = "Check file encoding, JSON values and nesting."
    print("Invalid Apps file.", problem, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
