"""The owner pairs a server. Only this transport sees the login or network address."""
import asyncio
import ipaddress
import json
from pathlib import Path
import re
import shlex

from . import cloud_machine


PORT = 22
_ALGORITHMS = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384",
               "ecdsa-sha2-nistp521", "rsa-sha2-512", "rsa-sha2-256")
COMMAND = "python3 -ISB -c " + shlex.quote(Path(cloud_machine.__file__).read_text(encoding="utf8"))


def address(host):
    try:
        ip = ipaddress.ip_address(host) if isinstance(host,str) and "%" not in host else None
    except ValueError:
        ip = None
    if (not ip or not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
            or ip.is_link_local or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
        raise ValueError("Use your server’s public IP address.")
    return str(ip)


def _library():
    import asyncssh
    return asyncssh


async def _identify(host):
    engine = _library()
    key = await engine.get_server_host_key(host, PORT, config=None, server_host_key_algs=_ALGORITHMS)
    if not key:
        raise ValueError()
    return key


def identity(host):
    """No login or stored key on first contact. The owner verifies this out of band."""
    host = address(host)
    try:
        key = asyncio.run(_bounded(_identify(host), 8))
        return {"fingerprint":key.get_fingerprint(), "host_key":key.export_public_key().decode().strip()}
    except Exception:
        raise ValueError("Couldn’t verify the SSH host. Check the address and port 22.") from None


async def _bounded(operation, seconds):
    async with asyncio.timeout(seconds):
        return await operation


def validate_options(username,unit,jobs):
    if (type(jobs) is not bool or not isinstance(username,str) or username=="root"
            or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}",username)):
        raise ValueError("Choose a non-root Linux account for Studio.")
    if not isinstance(unit,str) or unit and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_@.:-]{0,110}\.service",unit):
        raise ValueError("Choose one systemd service, such as example.service, or leave it empty.")


def profile(data):
    host = address(data["host"])
    username, unit, jobs = data["username"], data["unit"], data["jobs"]
    validate_options(username,unit,jobs)
    raw, phrase = data["key"], data["passphrase"]
    try:
        if (not isinstance(raw,str) or not raw.strip().startswith("-----BEGIN ") or len(raw)>16384
                or not isinstance(phrase,str) or len(phrase)>512):
            raise ValueError()
        ssh = _library()
        key = ssh.import_private_key(raw.strip()+"\n",phrase or None)
        if key.get_algorithm() not in ("ssh-ed25519","ssh-rsa",*_ALGORITHMS[1:4]):
            raise ValueError()
        if key.get_algorithm()=="ssh-rsa" and key.pyca_key.key_size<2048:
            raise ValueError()
        private = key.export_private_key("openssh").decode()
    except Exception:
        raise ValueError("Check the private key file and its passphrase. Use Ed25519, ECDSA or RSA (2048+).") from None
    try:
        public = ssh.import_public_key(data["host_key"])
        if public.get_fingerprint() != data["fingerprint"]:
            raise ValueError()
    except Exception:
        raise ValueError("Confirm the server fingerprint again.") from None
    return dict(host=host,username=username,unit=unit,jobs=jobs,private=private,
                host_key=public.export_public_key().decode().strip(),fingerprint=public.get_fingerprint())


async def _call(config, job, *, prepare_cpu=False, before_send=None):
    engine = _library()
    host_key = engine.import_public_key(config["host_key"])
    key = engine.import_private_key(config["private"])
    async with engine.connect(address(config["host"]), PORT, username=config["username"],
            known_hosts=([host_key],[],[]), config=None, client_keys=[key],
            agent_path=None, agent_forwarding=False, password_auth=False,
            kbdint_auth=False, preferred_auth="publickey", gss_kex=False, gss_auth=False,
            connect_timeout=6, login_timeout=9, encoding=None) as conn:
        # No shell text, paths or options from the model. Only an offline
        # Docker container ever interprets a member's submitted Python.
        async with conn.create_process(COMMAND, stderr=engine.DEVNULL) as proc:
            req = dict(unit=config["unit"], jobs=config["jobs"])
            if prepare_cpu:
                req["prepare_cpu"]=True
            elif job:
                req.update(program=job["program"],image=job["image"])
            payload = json.dumps(req,ensure_ascii=False).encode()
            # A connection can outlive a grant. Commit the exact operation
            # at the final boundary, before releasing any input.
            if before_send is not None:
                allowed = (before_send() if prepare_cpu and job is None else
                           not prepare_cpu and job and before_send(req["program"],req["image"]))
                if allowed is not True:
                    raise ValueError()
            proc.stdin.write(payload)
            proc.stdin.write_eof()
            response = bytearray()
            while chunk := await proc.stdout.read(4096):
                response.extend(chunk)
                if len(response)>4096:
                    raise ValueError()
            await proc.wait_closed()
            if proc.exit_status != 0:
                raise ValueError()
            return json.loads(response)


def call(config, job=None, *, timeout=21, before_send=None):
    return _exchange(config, job, 132 if job else timeout, before_send=before_send)


def prepare(config, *, before_send=None):
    """One owner request. No arbitrary commands, registry or image arguments."""
    if config.get("jobs") is not True:
        raise ValueError("Select a server that shares spare CPU.")
    return _exchange(config, None, 125, prepare_cpu=True, before_send=before_send)


def _exchange(config, job, timeout, *, prepare_cpu=False, before_send=None):
    """Bound the exchange and suppress remote errors, banners and untrusted output."""
    from .cloud_resources import _metrics
    try:
        options = {"prepare_cpu": True} if prepare_cpu else {}
        if before_send is not None:
            options["before_send"] = before_send
        request = _call(config, job, **options)
        result = asyncio.run(_bounded(request,timeout))
        if job:
            if isinstance(result["output"],str) and len(result["output"])<=2200:
                return result["output"]
            raise ValueError()
        sample = _metrics(result["metrics"])
        if not {"cores","disk_free_mib","disk_total_mib"} <= sample.keys():
            raise ValueError()
        status = result["status"]
        if ((status not in ("active","inactive","failed","unknown","activating","reloading","deactivating")
                if config["unit"] else status!="") or not isinstance(result["image"],str)
                or result["image"] and not re.fullmatch(r"sha256:[a-f0-9]{64}",result["image"])):
            raise ValueError()
        if config["jobs"] and not result["image"]:
            issue = result.get("image_issue")
            if prepare_cpu and result.get("attempted") is True:
                # A failed final check cannot tell us if the daemon finished.
                diagnostic=issue if isinstance(issue,str) and issue in cloud_machine.IMAGE_ISSUES else "image_verification_unavailable"
                return sample,status,"",diagnostic,True
            if isinstance(issue,str) and issue in cloud_machine.IMAGE_ISSUES:
                return sample,status,"",issue
        return sample, status, result["image"] if config["jobs"] else ""
    except Exception as e:
        if type(e).__name__=="HostKeyNotVerifiable":
            raise ValueError("Server identity changed. Verify its host key before reconnecting.") from None
        if type(e).__name__=="PermissionDenied":
            raise ValueError("Login declined. Check the server account and key.") from None
        raise ValueError("SSH check unavailable. Check access and Python 3 on the server.") from None
