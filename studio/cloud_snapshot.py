"""Private Studio source for the same deployment's hosted Engineering worker.

The Git build emits one private object pack. No refs, history, working files or
credentials enter the pack. Only the owner can import it into the workspace.
This module's build path requires only git and the Python standard library.
"""
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

REPO = "sidhujag/syscoin-education-studio"
PACK = Path(__file__).with_name("deployment.pack")
MAX_SIZE = 80 * 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{40}")
INVALID = "Studio’s verified source snapshot is unavailable for this deployment."


def build(root, base, destination):
    def git(*args, **kwargs):
        return subprocess.run(["git","-C",str(root), *args], check=True, timeout=100,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kwargs).stdout
    if (not _SHA.fullmatch(base) or git("rev-parse","--verify","HEAD^{commit}").strip()!=base.encode()
            or git("rev-parse","--verify",base+"^{commit}").strip()!=base.encode()):
        raise ValueError(INVALID)
    objects={base.encode(),git("rev-parse",base+"^{tree}").strip()}
    size=0
    listing=git("ls-tree","-rzlt",base)
    for entry in listing.rstrip(b"\x00").split(b"\x00"):
        metadata,name=entry.split(b"\t",1)
        mode,kind,oid,length=metadata.split()
        if kind==b"blob" and mode in (b"100644",b"100755"):
            size+=int(length)
            if any(part.lower() in (b".env",b".git") for part in name.split(b"/")):
                raise ValueError(INVALID)
        elif kind!=b"tree":
            raise ValueError(INVALID)
        if size>128*1024**2 or len(objects)>50000:
            raise ValueError(INVALID)
        objects.add(oid)
    payload=git("pack-objects","--stdout","--window=0","--no-reuse-delta",
                input=b"\n".join(sorted(objects))+b"\n")
    if not payload.startswith(b"PACK") or len(payload)>MAX_SIZE:
        raise ValueError(INVALID)
    # The 40-byte base is checked again during registration and unpack.
    destination.write_bytes(base.encode()+payload)


def package():
    env=os.environ
    repo=env.get("VERCEL_GIT_REPO_OWNER","")+"/"+env.get("VERCEL_GIT_REPO_SLUG","")
    PACK.unlink(missing_ok=True)
    target=env.get("VERCEL_ENV")
    if target not in ("production","preview") or repo.casefold()!=REPO:
        return
    try:
        build(Path.cwd(),env.get("VERCEL_GIT_COMMIT_SHA",""),PACK)
        print("Verified Studio Git snapshot.")
    except (OSError,ValueError,subprocess.SubprocessError):
        PACK.unlink(missing_ok=True)
        print("No verified Studio Git snapshot. Automatic Studio fixes are unavailable.")
    finally:
        if target=="preview":
            PACK.unlink(missing_ok=True)


def registration(deployment, base):
    if not deployment or not isinstance(base,str) or not _SHA.fullmatch(base):
        raise ValueError(INVALID)
    identity=sha256(f"studio-source-v1:{REPO}:{deployment}".encode()).hexdigest()
    key=sha256(f"{identity}:{base}".encode()).hexdigest()[:32]
    return dict(name=REPO,path="deployment",identity=identity,base=base,target=base,
                can_submit=0,registration=key,runner="")


def available(deployment):
    try:
        if not 44<PACK.stat().st_size<=MAX_SIZE+40:
            return
        with PACK.open("rb") as src:
            header=src.read(44)
        base=header[:40].decode("ascii")
        if header[40:]==b"PACK" and base==os.getenv("VERCEL_GIT_COMMIT_SHA"):
            return registration(deployment,base)
    except (OSError,ValueError):
        return


def allowed(repo, deployment=None):
    try:
        expected=registration(deployment or os.getenv("VERCEL_DEPLOYMENT_ID"),repo["base"])
        return all(repo[key]==value for key,value in expected.items())
    except (KeyError,IndexError,TypeError,ValueError):
        return False


def install(service, pg, repo):
    """Keep the compressed Git snapshot out of the frequently read workspace and secret vault."""
    if repo!=available(service.config.deployment):
        raise ValueError(INVALID)
    raw=PACK.read_bytes()
    if raw[:40]!=repo["base"].encode() or raw[40:44]!=b"PACK" or len(raw)>MAX_SIZE+40:
        raise ValueError(INVALID)
    key=repo["registration"]
    pg.execute("""CREATE TABLE IF NOT EXISTS studio_source(
        id INTEGER PRIMARY KEY CHECK(id=1), registration TEXT NOT NULL,
        objects BYTEA NOT NULL)""")
    pg.execute("""INSERT INTO studio_source(id,registration,objects) VALUES(1,%s,%s)
        ON CONFLICT(id) DO UPDATE SET registration=excluded.registration,
        objects=excluded.objects""",(key,raw[40:]))


def unpack(service, repo, folder):
    """Never expose the vault or a network credential in the Git environment."""
    from . import org_patch
    from .org_engineering import Refused
    key=repo["registration"]
    if not allowed(repo,service.config.deployment):
        raise Refused(INVALID)
    with service.pool.connection() as pg:
        row=pg.execute("SELECT objects FROM studio_source WHERE registration=%s AND octet_length(objects)<=%s",
                       (key,MAX_SIZE)).fetchone()
    if not row or not bytes(row[0][:4])==b"PACK":
        raise Refused(INVALID)
    raw=bytes(row[0])
    base=repo["base"]
    org_patch._git(folder,"init","-q","--template=","--object-format=sha1")
    org_patch._git(folder,"index-pack","--stdin",data=raw)
    if org_patch._git(folder,"cat-file","-t",base).strip()!=b"commit":
        raise Refused(INVALID)
    (folder/".git"/"shallow").write_text(base+"\n",encoding="ascii")
    org_patch._git(folder,"update-ref","--no-deref","HEAD",base)


if __name__=="__main__":
    package()
