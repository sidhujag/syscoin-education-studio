"""Track one Meet owner in a single visit. No roster identities are persisted."""
import unicodedata


def _name(value):
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())
    return ""


def _account(event):
    value = event.get("participant_user_uuid")
    return value if isinstance(value, str) and value.strip() else None


class Attendance:
    """Use the unique host provisionally until Calendar identifies the organizer."""
    def __init__(self):
        self.device = self.account = None
        self.left = self.confirmed = self.ambiguous = False
        self.checked = None
        self.label = ""

    def update(self, events, organizer):
        if self.left:
            return
        # A label that never matched a host is only a hint. Reconcile a
        # correction against the full roster, even after a departure. Once
        # resolved, a new label cannot transfer this visit to someone else.
        unresolved = self.device is None and not self.ambiguous
        if (not self.label or unresolved) and (label := _name(organizer)):
            self.label = label
            self.device = self.account = None
            self.ambiguous = False
        if self.ambiguous:
            return
        # Captions retains the complete deduplicated history per connection.
        # Finish each snapshot before deciding, including a device handoff.
        self.confirmed = False
        active, hosts = {}, {}
        ordered = sorted((key for key in events if key[2] in ("join", "update", "leave")),
                         key=lambda key: (key[1], key[2] == "leave"))
        for key in ordered:
            device, _, kind = key
            row = events[key]
            if kind == "leave":
                active.pop(device, None)
            elif kind == "join" or device in active:
                active[device] = row
                if (self.device is None and row.get("participant_is_host") is True
                        and (not self.label or _name(row.get("participant_name")) == self.label)):
                    hosts[device] = row
        if self.device is None:
            if not hosts:
                return
            # A copied name is insufficient. When more than one host could
            # be the organizer, a later departure cannot resolve that doubt.
            accounts = {_account(row) for row in hosts.values()}
            if len(hosts) > 1 and (None in accounts or len(accounts) > 1):
                self.ambiguous = True
                return
            self.device = next(iter(hosts))
            self.account = _account(hosts[self.device])
        if self.account:
            # Prefer the host's current device, regardless of join order or name.
            devices = [(uid, row) for uid, row in active.items() if _account(row) == self.account]
            if devices:
                self.device, _ = max(devices, key=lambda pair: pair[1].get("participant_is_host") is True)
        row = active.get(self.device)
        if row is None or (self.account and _account(row) not in (None, self.account)):
            self.left = True
            return
        self.account = self.account or _account(row)
        self.confirmed = row.get("participant_is_host") is True
