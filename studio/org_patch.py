"""Local, disposable Git snapshots and bounded literal edits. Never run project code."""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile

from . import org_engineering as engineering
from .org_engineering import Refused


_MAX_FILE = 2 * 1024 * 1024
_MAX_EDITS = 64
_PROTECTED = (".git", ".env", ".circleci", ".travis", ".buildkite", ".husky",
              ".pre-commit", ".vscode", ".idea", ".devcontainer", "jenkinsfile",
              "azure-pipelines", "appveyor", ".appveyor", "bitbucket-pipelines")
_AUTHOR = ("-c", "user.name=Studio Engineering", "-c", "user.email=studio@example.invalid")


def _git(work, *args, data=None, source=None, output=None, objects=None, index=None):
    env = engineering._environment()
    env.update(GIT_ATTR_NOSYSTEM="1", GIT_LITERAL_PATHSPECS="1")
    if args and args[0]=="commit-tree":
        env["TZ"]="UTC"
    if objects:
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = objects
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        return subprocess.run(["git", "-C", str(work), "-c", "core.hooksPath="+os.devnull,
                               "-c", "core.fsmonitor=false", *_AUTHOR, *args],
                              stdin=source if source is not None else (subprocess.DEVNULL if data is None else None),
                              input=data, stdout=output or subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=env, check=True, timeout=90).stdout
    except (OSError, subprocess.SubprocessError):
        raise Refused("Could not prepare the local Git snapshot.") from None


def _pin(base):
    if not isinstance(base, str) or not engineering._SHA.fullmatch(base):
        raise Refused("Pin a full local commit.")


def _snapshot(work, objects, base):
    # Run object reads in the empty repository. No clone, borrowed config,
    # writable links, pack negotiation, source hooks or checkout filters.
    algorithm = "sha1" if len(base) == 40 else "sha256"
    _git(work, "init", "-q", "--template=", "--object-format="+algorithm)
    if _git(work, "cat-file", "-t", base, objects=objects).strip() != b"commit":
        raise Refused("Pin a commit, not a tag or a tree.")
    tree = _git(work, "rev-parse", "--verify", base+"^{tree}", objects=objects).strip()
    needed = {base.encode(), tree}
    size = files = 0
    for record in _git(work, "ls-tree", "-rzlt", base, objects=objects).split(b"\0"):
        if not record:
            continue
        mode, kind, oid, length = record.split(b"\t", 1)[0].split()
        if kind == b"blob" and mode in (b"100644", b"100755"):
            files += 1
            size += int(length)
            if files > 50000 or size > engineering._MAX_TREE:
                raise Refused("Choose a smaller tracked tree.")
        elif kind != b"tree":
            raise Refused("Only ordinary files can enter a patch workspace.")
        needed.add(oid)
    # Pack this commit, its trees and blobs only, even for a deep history.
    # The source's object directory is visible to read operations only.
    with TemporaryFile() as pack:
        _git(work, "pack-objects", "--stdout", "--window=0", "--no-reuse-delta",
             data=b"\n".join(needed)+b"\n", output=pack, objects=objects)
        pack.seek(0)
        _git(work, "index-pack", "--stdin", source=pack)
    (work/".git"/"shallow").write_text(base+"\n", encoding="ascii")
    _git(work, "update-ref", "--no-deref", "HEAD", base)
    _git(work, "read-tree", base)
    engineering._checkout(work, base, work, raw_tree=True)
    # Distinguish this workspace from an owner's checkout, and reject any
    # later local configuration changes before running further Git commands.
    meta = work/".git"
    (meta/"studio-patch").write_bytes(sha256((meta/"config").read_bytes()).digest())


def checkout(repo: Path, base: str, dest: Path):
    """Create a detached, independent workspace at the exact approved commit."""
    _pin(base)
    try:
        repo = Path(repo).resolve(strict=True)
        engineering._repository(repo)
        dest = Path(dest)
        if dest.is_symlink():
            raise Refused("Use an empty, separate destination.")
        dest = dest.resolve()
        if dest.is_relative_to(repo) or (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))):
            raise Refused("Use an empty, separate destination.")
        objects = os.fsdecode(_git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects")
                              .removesuffix(b"\n"))
        if not os.path.isabs(objects) or os.pathsep in objects:
            raise Refused("Use a single local object store.")
        with TemporaryDirectory(dir=dest.parent, prefix=".patch-") as folder:
            work = Path(folder)
            _snapshot(work, objects, base)
            work.rename(dest)
    except (OSError, UnicodeError):
        raise Refused("Cannot create this disposable checkout.") from None


def _path(name):
    if not isinstance(name, str) or not 0 < len(name) <= 400:
        raise Refused("Use a relative file path.")
    for part in name.split("/"):
        if (not re.fullmatch(r"[A-Za-z0-9_.+][A-Za-z0-9_.+ -]{0,199}", part)
                or part.endswith((" ", ".")) or part.lower().startswith(_PROTECTED)
                or part.lower() in ("ci", "codeowners", "workflows")):
            raise Refused("Only ordinary source and test paths may change.")


def _bytes(text):
    if not isinstance(text, str) or len(text) > _MAX_FILE or "\0" in text:
        raise Refused("Use a small text edit.")
    try:
        value = text.encode("utf-8")
    except UnicodeError:
        raise Refused("Use UTF-8 text.") from None
    if len(value) > _MAX_FILE:
        raise Refused("Use a smaller file.")
    return value


def _existing(work, name):
    _path(name)
    target = work
    for part in name.split("/"):
        target = target/part
        if target.is_symlink():
            raise Refused("Cannot change links or files inside them.")
        if target != work/name and target.exists() and not target.is_dir():
            raise Refused("A file blocks this directory.")
    if not target.exists():
        return None, 0o600
    info = target.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_FILE:
        raise Refused("Change only small ordinary files.")
    raw = target.read_bytes()
    try:
        raw.decode("utf-8")
    except UnicodeError:
        raise Refused("Binary files cannot be edited.") from None
    if b"\0" in raw:
        raise Refused("Binary files cannot be edited.")
    return raw, 0o700 if info.st_mode & stat.S_IXUSR else 0o600


def _plan(work, changes):
    if work.is_symlink() or not work.is_dir() or not isinstance(changes, list) or len(changes)>_MAX_EDITS:
        raise Refused("Use a disposable directory and at most 64 edits.")
    planned, whole, names = {}, set(), set()
    total = 0
    for edit in changes:
        if not isinstance(edit, dict) or edit.keys() - {"path", "before", "content"}:
            raise Refused("Use a path, optional original text and replacement text.")
        name = edit.get("path")
        _path(name)
        before, content = _bytes(edit.get("before", "")), _bytes(edit.get("content"))
        total += len(before) + len(content)
        if total > engineering._MAX_PATCH:
            raise Refused("The edits exceed the patch limit.")
        if name not in planned:
            key = name.lower()
            if any(key == p or key.startswith(p+"/") or p.startswith(key+"/") for p in names):
                raise Refused("Conflicting file paths.")
            names.add(key)
            original, mode = _existing(work, name)
            current = original
        else:
            if not before or name in whole:
                raise Refused("Use only unique literal replacements for multiple edits to a file.")
            original, current, mode = planned[name]
        if before:
            pos = current.find(before) if current is not None else -1
            if pos < 0 or current.find(before, pos+1) >= 0:
                raise Refused("The original text must match exactly once.")
            content = current[:pos] + content + current[pos+len(before):]
        else:
            whole.add(name)
        if len(content)>_MAX_FILE:
            raise Refused("The resulting file exceeds the size limit.")
        planned[name] = original, content, mode
    edits = {k:v for k,v in planned.items() if v[0] != v[1]}
    if sum(max(len(original or b""), len(content)) for original, content, _ in edits.values()) > engineering._MAX_PATCH:
        raise Refused("The changed files exceed the workspace limit.")
    return edits


def _write(work, planned):
    for name, (_, content, mode) in planned.items():
        path = work/name
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as folder:
            temp = Path(folder)/"file"
            engineering._write(temp, content)
            temp.chmod(mode)
            os.replace(temp, path)


def apply_files(work: Path, changes):
    """Apply a validated test overlay without requiring or modifying Git metadata."""
    work = Path(work)
    _write(work, _plan(work, changes))


def commit(work: Path, base: str, changes: list[dict], *, subject: str) -> str:
    """Commit only the requested edits to the independent, pinned checkout."""
    work = Path(work).absolute()
    meta = work/".git"
    _pin(base)
    if (not isinstance(subject, str) or not subject.strip() or len(subject)>200 or not subject.isprintable()):
        raise Refused("Use a short, single-line commit subject.")
    if (work.is_symlink() or meta.is_symlink() or not meta.is_dir()
            or engineering._read(meta/"studio-patch", 32) != sha256(engineering._read(meta/"config")).digest()
            or _git(work, "rev-parse", "--verify", "HEAD").strip() != base.encode()
            or _git(work, "status", "--porcelain", "--untracked-files=no")):
        raise Refused("Use the clean pinned workspace.")
    planned = _plan(work, changes)
    if not planned:
        raise Refused("Propose a nonempty change.")
    # Hash raw text, without invoking filters or staging any neighboring files.
    index = []
    for name, (_, content, mode) in planned.items():
        oid = _git(work, "hash-object", "-w", "--stdin", "--no-filters", data=content).strip()
        index.append((b"100755 " if mode == 0o700 else b"100644 ") + oid + b"\t" + name.encode() + b"\0")
    # Stage separately so a rejected patch leaves the worktree and index clean.
    with TemporaryDirectory(dir=meta) as folder:
        pending = Path(folder)/"index"
        _git(work, "read-tree", base, index=pending)
        _git(work, "update-index", "-z", "--index-info", data=b"".join(index), index=pending)
        tree = _git(work, "write-tree", index=pending).strip().decode("ascii")
        with TemporaryFile() as patch:
            _git(work, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                 base, tree, "--", output=patch)
            if not 0 < patch.tell() <= engineering._MAX_PATCH:
                raise Refused("Propose a nonempty patch up to 8 MiB.")
        head = _git(work, "commit-tree", tree, "-p", base, "-m", subject.strip()).strip().decode("ascii")
        _write(work, planned)
        os.replace(pending, meta/"index")
        _git(work, "update-ref", "--no-deref", "HEAD", head, base)
    return head
