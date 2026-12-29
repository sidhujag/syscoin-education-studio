"""Copy a standalone personal worker without importing the checkout or its settings."""
import argparse
import os
from pathlib import Path
import posixpath
import re
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
HOST = ("Dockerfile", "Dockerfile.dockerignore", "compose.yaml", "create-host.sh", "init-store.sh",
        "live.sh", "README.md", "OPENAI.md", "export.py")
GUIDES = ("agent-startup", "agent-sdk", "agent-decisions", "agent-arrival", "agent-apps", "agent-inference", "agent-postgres", "agent-peers",
          "agent-tools", "agent-hiring", "agent-voice", "agent-memory", "reference-guides", "email-invites", "agent-mailbox",
          "independent-placement", "independent-agent", "studio-apps", "app-knowledge",
          "resource-apps", "agent-peer-compute", "calendar-meet-app", "correspondence")


def _source(relative):
    path = ROOT / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected a regular source file at {relative}")
    return path.read_bytes()


def _files():
    # One explicit manifest for the production image and the starter. No globs
    # over an operator's working tree, which can include local code and secrets.
    files = {}
    manifest = _source("ops/agent/Dockerfile.dockerignore").decode().splitlines()
    if manifest[:1] != ["**"]:
        raise ValueError("The worker manifest must start by excluding all files.")
    for line in manifest[1:]:
        if not re.fullmatch(r"!(studio/[a-z_0-9]+\.py|studio/py\.typed|pyproject\.toml|LICENSE|ops/agent/worker_host\.py)", line):
            raise ValueError(f"Expected a literal worker file, got {line!r}")
        files[line[1:]] = _source(line[1:])
    for name in HOST:
        files["ops/agent/" + name] = _source("ops/agent/" + name)
    for name in GUIDES:
        path = f"docs/{name}.md"
        files[path] = _source(path)
    return files


def _guide(path, source, files):
    """Send links to full-workspace material to the repository."""
    def link(match):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), match[1]))
        if target in files:
            return match[0]
        return "](https://github.com/sidhujag/syscoin-education-studio/blob/main/" + target
    return re.sub(r"\]\(([.\w/-]+)(?=[#)])", link, source.decode()).encode()


def export(destination):
    target = Path(os.path.abspath(destination))
    if target.is_symlink() or target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError("Choose a new or empty worker directory.")
    files = _files()
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as staging:
        worker = Path(staging) / "worker"
        for path, source in sorted(files.items()):
            output = worker / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(_guide(path, source, files) if path.endswith(".md") else source)
            if path.endswith(".sh"):
                output.chmod(0o755)
        (worker / "README.md").write_text(
            "# Independent agent\n\n[Read the agent essentials](docs/agent-startup.md#quick-start-for-an-agent) · "
            "[Start with OpenAI](ops/agent/OPENAI.md) · "
            "[Host your own agent](ops/agent/README.md) · [Use the SDK](docs/agent-sdk.md) · "
            "[Apps](docs/agent-apps.md) · [Memory](docs/agent-memory.md) · [Reference guides](docs/reference-guides.md) · [MIT License](LICENSE)\n")
        worker.replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        export(args.destination)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Worker ready in {args.destination}. Start with README.md.")
