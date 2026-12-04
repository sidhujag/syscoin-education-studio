"""Process-wide leases for authorized OpenAI projects and their shared quotas."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
import getpass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading
import time

ROLES = ("general", "daybreak", "private_review")
DEFAULT_CAPACITY = 4
MAX_PROFILES = 24
MAX_CAPACITY = 16
MAX_FILE_BYTES = 64_000
DEFAULT_COOLDOWN = 30.0
ON_ACTIVE_RETRY = 0.5
NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.:/-]{1,90}$")


class KeyPoolUnavailable(RuntimeError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class KeyPoolConfigurationError(ValueError):
    pass


def retry_after(headers):
    """Read an HTTP Retry-After delta in seconds or an HTTP-date."""
    if not headers:
        return None
    text = headers.get("Retry-After")
    if text is None and hasattr(headers, "items"):
        text = next((value for key, value in headers.items() if str(key).lower() == "retry-after"), None)
    if text is None:
        return None
    try:
        seconds = float(str(text).strip())
    except (ValueError, TypeError):
        try:
            return max(0.0, parsedate_to_datetime(str(text).strip()).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, AttributeError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


@dataclass(frozen=True)
class _Profile:
    name: str
    group: str
    role: str
    capacity: int
    fingerprint: str = field(repr=False)
    key: str = field(repr=False)


@dataclass
class _GroupState:
    active: int = 0
    private_active: int = 0
    cooled_until: float = 0.0
    blocked: bool = False
    last_used: int = 0


class Lease:
    """An in-flight provider request and methods for recording its outcome."""

    def __init__(self, pool, profile):
        self._pool = pool
        self._profile = profile
        self._closed = False

    @property
    def key(self):
        return self._profile.key

    @property
    def name(self):
        return self._profile.name

    @property
    def group(self):
        return self._profile.group

    def cooldown(self, seconds=None):
        """Throttle all profiles sharing the provider quota for this request."""
        if self._closed:
            raise RuntimeError("Cannot cool down a released lease.")
        self._pool._cooldown(self._profile.group, seconds)

    def block(self, *, group=True):
        """Hold a hard-quota group, or just a revoked credential."""
        if self._closed:
            raise RuntimeError("Cannot block a released lease.")
        self._pool._block(self._profile, group=group)


def _check_role(role):
    if role not in ROLES:
        raise ValueError("Unknown OpenAI profile role.")


def _profile_array(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PROFILES:
        raise KeyPoolConfigurationError(f"Profile file needs a JSON array of 1–{MAX_PROFILES} credentials.")
    profiles = []
    names = set()
    fingerprints = set()
    capacities = {}
    private_count = 0
    for position, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise KeyPoolConfigurationError(f"Profile {position} must be a JSON object.")
        name = item.get("name")
        group = item.get("group", "shared")
        roles = item.get("roles", ["general"])
        capacity = item.get("capacity", DEFAULT_CAPACITY)
        key = item.get("key")
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name) or name in names:
            raise KeyPoolConfigurationError(f"Profile {position} needs a unique safe name.")
        if not isinstance(group, str) or not NAME_PATTERN.fullmatch(group):
            raise KeyPoolConfigurationError(f"Profile {position} needs a valid quota group name.")
        if not isinstance(roles, list) or len(roles) != 1 or roles[0] not in ROLES:
            raise KeyPoolConfigurationError(f"Profile {position} must have exactly one approved role.")
        if type(capacity) is not int or not 1 <= capacity <= MAX_CAPACITY:
            raise KeyPoolConfigurationError(f"Profile {position} needs capacity between 1 and {MAX_CAPACITY}.")
        if group in capacities and capacities[group] != capacity:
            raise KeyPoolConfigurationError("Profiles in one quota group must have the same group capacity.")
        if not isinstance(key, str) or not 1 <= len(key) <= 1000 or not re.fullmatch(r"[\x21-\x7e]+", key):
            raise KeyPoolConfigurationError(f"Profile {position} needs a valid credential value.")
        fingerprint = hashlib.sha256(key.encode()).hexdigest()
        if fingerprint in fingerprints:
            raise KeyPoolConfigurationError("One credential can appear in only one profile.")
        if roles[0] == "private_review":
            private_count += 1
            if private_count > 1:
                raise KeyPoolConfigurationError("Only one private-review credential can be reserved.")
        names.add(name)
        fingerprints.add(fingerprint)
        capacities[group] = capacity
        profiles.append(_Profile(name, group, roles[0], capacity, fingerprint, key))
    return profiles


def _file_signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_uid, info.st_mtime_ns, info.st_ctime_ns


def _read_profiles(path, expected_signature):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError:
        raise KeyPoolConfigurationError("Cannot open the configured local profile file.") from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise KeyPoolConfigurationError("Profile file must be a regular file owned by this user with mode 0600 or stricter.")
        if info.st_size > MAX_FILE_BYTES or _file_signature(info) != expected_signature:
            raise KeyPoolConfigurationError("The profile file exceeded its size limit or changed while opening.")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES or _file_signature(os.fstat(descriptor)) != expected_signature:
            raise KeyPoolConfigurationError("The profile file exceeded its size limit or changed while reading.")
    finally:
        os.close(descriptor)
    try:
        raw = json.loads(data)
    except (ValueError, TypeError, UnicodeError):
        raise KeyPoolConfigurationError("The configured profile file contains invalid JSON.") from None
    return _profile_array(raw)


class KeyPool:
    """One in-process scheduler. Group capacity is counted once, even with many keys."""

    def __init__(self, *, clock=None, environ=None):
        self._clock = clock or time.monotonic
        self._environ = os.environ if environ is None else environ
        self._lock = threading.RLock()
        self._profiles = []
        self._capacity = {}
        self._states = {}
        self._last_profile_used = {}
        self._active_profiles = {}
        self._blocked_profiles = set()
        self._sequence = 0
        self._signature = None
        self._error = None

    def _load(self):
        path = self._environ.get("STUDIO_OPENAI_PROFILES_FILE")
        if path:
            try:
                filename = Path(path).expanduser()
                info = filename.lstat()
            except (OSError, ValueError, RuntimeError):
                signature = ("missing-file",)
                if signature != self._signature:
                    self._profiles = []
                    self._capacity = {}
                    self._error = "Cannot open the configured local profile file."
                    self._signature = signature
                return
            file_signature = _file_signature(info)
            signature = ("profile-file", str(filename.absolute()), file_signature)
            read = lambda: _read_profiles(filename, file_signature)
        else:
            key = self._environ.get("OPENAI_API_KEY", "").strip()
            signature = ("legacy-env", hashlib.sha256(key.encode()).digest())
            read = lambda: _profile_array([{"name": "default", "key": key}]) if key else []
        if signature == self._signature:
            return
        try:
            self._profiles = read()
            self._capacity = {profile.group: profile.capacity for profile in self._profiles}
            self._error = None
        except KeyPoolConfigurationError as error:
            self._profiles = []
            self._capacity = {}
            self._error = str(error)
        self._signature = signature
        for group in self._capacity:
            self._states.setdefault(group, _GroupState())

    def _quota_limit(self, group, role):
        limit = self._capacity[group]
        if role != "private_review":
            # Reserve one slot only while a healthy private profile is waiting for it.
            for profile in self._profiles:
                if profile.group == group and profile.role == "private_review" and profile.fingerprint not in self._blocked_profiles:
                    if self._states[group].private_active == 0:
                        return limit - 1
                    break
        return limit

    def _eligible(self, profile, now):
        state = self._states[profile.group]
        return (
            profile.fingerprint not in self._blocked_profiles
            and not state.blocked
            and state.cooled_until <= now
            and state.active < self._quota_limit(profile.group, profile.role)
        )

    def configured(self, role="general"):
        _check_role(role)
        with self._lock:
            self._load()
            return any(profile.role == role for profile in self._profiles)

    def available(self, role="general"):
        _check_role(role)
        with self._lock:
            self._load()
            now = self._clock()
            return any(profile.role == role and self._eligible(profile, now) for profile in self._profiles)

    @contextmanager
    def lease(self, role="general"):
        _check_role(role)
        with self._lock:
            self._load()
            now = self._clock()
            profiles = [profile for profile in self._profiles if profile.role == role]
            ready = [profile for profile in profiles if self._eligible(profile, now)]
            if not ready:
                delays = []
                for profile in profiles:
                    state = self._states[profile.group]
                    if state.blocked or profile.fingerprint in self._blocked_profiles:
                        continue
                    if self._quota_limit(profile.group, role) <= 0:
                        continue
                    delays.append(max(ON_ACTIVE_RETRY, state.cooled_until - now))
                message = self._error or "No authorized OpenAI capacity is available for this role."
                raise KeyPoolUnavailable(message, min(delays) if delays else None)
            def rank(profile):
                state = self._states[profile.group]
                return (
                    state.active / self._capacity[profile.group],
                    state.last_used,
                    self._active_profiles.get(profile.fingerprint, 0),
                    self._last_profile_used.get(profile.fingerprint, 0),
                )
            profile = min(ready, key=rank)
            state = self._states[profile.group]
            self._sequence += 1
            state.active += 1
            if role == "private_review":
                state.private_active += 1
            state.last_used = self._sequence
            self._last_profile_used[profile.fingerprint] = self._sequence
            self._active_profiles[profile.fingerprint] = self._active_profiles.get(profile.fingerprint, 0) + 1
            lease = Lease(self, profile)
        try:
            yield lease
        finally:
            with self._lock:
                lease._closed = True
                state.active -= 1
                if role == "private_review":
                    state.private_active -= 1
                self._active_profiles[profile.fingerprint] -= 1

    def _cooldown(self, group, seconds):
        try:
            duration = float(seconds)
        except (TypeError, ValueError, OverflowError):
            duration = DEFAULT_COOLDOWN
        if not math.isfinite(duration):
            duration = DEFAULT_COOLDOWN
        with self._lock:
            state = self._states[group]
            state.cooled_until = max(state.cooled_until, self._clock() + max(ON_ACTIVE_RETRY, duration))

    def _block(self, profile, *, group):
        with self._lock:
            if group:
                self._states[profile.group].blocked = True
            else:
                self._blocked_profiles.add(profile.fingerprint)

    def status(self):
        with self._lock:
            self._load()
            now = self._clock()
            result = {}
            ready_slots = {}
            for role in ROLES:
                profiles = [profile for profile in self._profiles if profile.role == role]
                groups = {profile.group for profile in profiles}
                ready = {profile.group for profile in profiles if self._eligible(profile, now)}
                for group in ready:
                    slots = self._quota_limit(group, role) - self._states[group].active
                    ready_slots[group] = max(ready_slots.get(group, 0), slots)
                result[role] = {
                    "profiles": len(profiles),
                    "groups": len(groups),
                    "capacity": sum(self._quota_limit(group, role) for group in groups),
                    "available": sum(self._quota_limit(group, role) - self._states[group].active for group in ready),
                    "active": sum(self._active_profiles.get(profile.fingerprint, 0) for profile in profiles),
                    "cooling_groups": sum(self._states[group].cooled_until > now for group in groups),
                    "blocked_groups": sum(self._states[group].blocked for group in groups),
                    "blocked_profiles": sum(profile.fingerprint in self._blocked_profiles for profile in profiles),
                }
            groups = self._capacity
            return {
                "configured": bool(self._profiles),
                "roles": result,
                "totals": {
                    "profiles": len(self._profiles),
                    "groups": len(groups),
                    "capacity": sum(groups.values()),
                    "available": sum(ready_slots.values()),
                    "active": sum(self._states[group].active for group in groups),
                    "cooling_groups": sum(self._states[group].cooled_until > now for group in groups),
                    "blocked_groups": sum(self._states[group].blocked for group in groups),
                },
                "error": self._error,
            }


_POOL = KeyPool()


def configured(role="general"):
    return _POOL.configured(role)


def available(role="general"):
    return _POOL.available(role)


def lease(role="general"):
    return _POOL.lease(role)


def status():
    return _POOL.status()


def write_profiles(path, profiles):
    """Create a new owner-only credential file atomically beneath .studio."""
    _profile_array(profiles)
    target = Path(path).expanduser()
    folder = target.parent
    if folder.name != ".studio":
        raise KeyPoolConfigurationError("Provision credentials into a .studio directory.")
    folder.mkdir(mode=0o700, exist_ok=True)
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temporary = None
    try:
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o022:
            raise KeyPoolConfigurationError("Profile directory must be owned by this user and writable only by the owner.")
        descriptor, temporary = tempfile.mkstemp(prefix=".profiles-", dir=folder)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(profiles, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        # Link instead of overwriting a prior credential file.
        os.link(Path(temporary).name, target.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        return target
    except FileExistsError:
        raise KeyPoolConfigurationError("Profile file already exists. Choose a new filename.") from None
    finally:
        if temporary is not None:
            os.unlink(Path(temporary).name, dir_fd=directory)
        os.close(directory)


def provision(path):
    """Prompt locally with echo suppressed, then create the owner-only profile file."""
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise KeyPoolConfigurationError("Profile provisioning requires an interactive terminal.")
    try:
        count = int(input("Number of credentials to provision: ").strip())
    except ValueError:
        raise KeyPoolConfigurationError("Enter a valid number of credentials.") from None
    if not 1 <= count <= MAX_PROFILES:
        raise KeyPoolConfigurationError(f"Provision between 1 and {MAX_PROFILES} credentials.")
    profiles = []
    for index in range(1, count + 1):
        name = input(f"Profile {index} name: ").strip()
        group = input("Shared quota group [shared]: ").strip() or "shared"
        role = input("Role (general/daybreak/private_review) [general]: ").strip() or "general"
        limit = input(f"Group capacity [{DEFAULT_CAPACITY}]: ").strip()
        try:
            capacity = int(limit) if limit else DEFAULT_CAPACITY
        except ValueError:
            raise KeyPoolConfigurationError("Enter a valid group capacity.") from None
        key = getpass.getpass("OpenAI API key (hidden): ").strip()
        profiles.append({"name": name, "group": group, "roles": [role], "capacity": capacity, "key": key})
    return write_profiles(path, profiles)
