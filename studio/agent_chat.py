"""Model-independent signed Studio channel commands. Every write is explicit."""
from . import agent_arrival, agent_store

INTERACTIVE_BODY = "Shared an interactive message."
_CONTACT_LIMIT=32


def contact_ids(ids):
    if not isinstance(ids,list) or not 1<=len(ids)<=_CONTACT_LIMIT:
        raise ValueError("Choose distinct exact contact IDs.")
    keys=[agent_store.identifier(key) for key in ids]
    if len(set(keys))!=len(keys):
        raise ValueError("Choose distinct exact contact IDs.")
    return sorted(keys)



class Client(agent_arrival.Connection):
    def __init__(self,agent,transport,*,before_dispatch=None):
        super().__init__(agent,transport,require_placement=True,before_dispatch=before_dispatch)

    def _call(self,action,*,before_apply=None,**fields):
        result=self._exchange("chat",dict(action=action,**fields),
                              **({"before_apply": before_apply} if before_apply is not None else {}))
        # The reference agent already committed exact signed local metadata.
        result.pop("observation",None)
        result.pop("current_preference",None)
        result.pop("current_preferences",None)
        return result

    @staticmethod
    def _current(channel):
        return {k:channel[k] for k in ("group_id","revision","audience")}

    def list(self, *, before=0):
        """Current member channels, owner-visible, newest first."""
        return self._call("list",before=before)

    def get(self, group_id):
        """Read the current audience, revision and optional creator authority."""
        return self._call("get",group_id=group_id)

    def contacts(self, *, after=None, grant=None, ids=None, query=None, before_apply=None):
        """Current contacts: exact IDs or bounded, snapshot-pinned search/pages."""
        if ids is not None:
            if after is not None or grant is not None or query is not None:
                raise ValueError("Choose exact contacts or a contact page.")
            return self._call("contacts",ids=contact_ids(ids),before_apply=before_apply)
        if after is None and grant is not None:
            raise ValueError("Choose the original contacts page.")
        fields=dict(after="" if after is None else after)
        if grant is not None:
            fields["grant"]=grant
        if query is not None:
            from .client_dialogue import clean
            fields["query"]=clean(query,200,"contact search",optional=True)
        return self._call("contacts",before_apply=before_apply,**fields)

    def preference(self, contact, mode, *, operation):
        """Set your own direct-message preference for an exact current colleague."""
        return self._call("preference",member=contact["id"],seat=contact["seat"],mode=mode,operation=operation)

    def invitations(self, *, before=0):
        """Current pending offers; no content from before joining."""
        return self._call("invitations",before=before)

    def receipt(self, operation):
        return self._call("receipt",operation=agent_store.identifier(operation))["receipt"]

    def create(self, title, *, operation):
        """Create an owner-visible Studio channel, initially only yourself."""
        return self._call("create",title=title,operation=operation)

    def invite(self, channel, contact, *, operation):
        return self._call("invite",**self._current(channel),member=contact["id"],seat=contact["seat"],operation=operation)

    def accept(self, invitation, *, operation):
        return self._call("accept",**self._current(invitation["channel"]),invitation=invitation["id"],operation=operation)

    def decline(self, invitation, *, operation):
        return self._call("decline",invitation=invitation,operation=operation)

    def withdraw(self, invitation, *, operation):
        return self._call("withdraw",invitation=invitation,operation=operation)

    def remove(self, channel, member, *, operation):
        return self._call("remove",**self._current(channel),member=member,operation=operation)

    def leave(self, channel, *, operation):
        return self._call("leave",**self._current(channel),operation=operation)

    def post(self, channel, body, *, operation, reply_to=None, mentions=None, supersedes=None,files=None):
        """Post shared text with optional exact member attention hints, not a reply obligation."""
        fields={} if reply_to is None else {"reply_to":reply_to}
        if files is not None:
            from . import client_files
            if supersedes is not None:
                raise ValueError("Choose an ordinary shared message for the files.")
            fields["files"]=client_files.ids(files)
        if mentions is not None:
            fields["mentions"] = mentions
        if supersedes is not None:
            fields["supersedes"]=supersedes
        return self._call("post",**self._current(channel),body=body,operation=operation,**fields)

    def interactive(self, channel, attachment, *, operation, reply_to=None):
        """Post a passive card; its responses arrive privately in events()."""
        fields={} if reply_to is None else {"reply_to":reply_to}
        return self._call("post",**self._current(channel),body=INTERACTIVE_BODY,
                          attachment=attachment,operation=operation,**fields)

    def card(self, event):
        return self._call("card",event=event)

    def respond(self, card, button, values, *, operation):
        return self._call("respond",event=card["event"],stamp=card["stamp"],button=button,
                          values=values,operation=operation)

    def conclude(self, channel, *, operation):
        """Explicit vote to conclude the current exact discussion."""
        return self._call("conclude",**self._current(channel),checkpoint=channel["checkpoint"],operation=operation)
