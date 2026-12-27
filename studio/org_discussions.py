"""Indexes for group discussions. Posts, quotes and visibility remain with the event log."""
from itertools import islice

from . import org_store as store


def indexed(db, thread=None):
    if not db.table_exists("org_discussion_rooms"):
        return False
    return not db.execute("SELECT 1 FROM org_discussion_rooms WHERE dirty=1"
                          + (" AND thread=%s" if thread else "") + " LIMIT 1",
                          (thread,) if thread else ()).fetchone()


def upgrade(db):
    """Backfill once, in message order, under the same transaction as the next write."""
    # Both desktop open and the hosted workspace's first write pass here.
    from . import org_arrivals, org_spoken
    org_arrivals.index_placements(db)
    org_spoken.index_presence(db)
    # Native indexes include the exact event ID for the original ordered
    # visible activity scans; the final current source checks remain unchanged.
    shared = """kind IN ('progress','waiting','blocked','work','interruption')
        AND peer_id IS NULL AND reply_to IS NULL AND attention=0"""
    db.execute(f"CREATE INDEX IF NOT EXISTS org_activity_member ON org_events(member_id,id) WHERE {shared}")
    db.execute(f"CREATE INDEX IF NOT EXISTS org_activity_feed ON org_events(peer_id,id) WHERE {shared}")
    # The owner roster needs only the latest successful completion per member,
    # rather than aggregating every historical turn on each snapshot poll.
    db.execute("""CREATE INDEX IF NOT EXISTS org_last_member_turn
                  ON org_turns(member_id,finished_at DESC)
                  WHERE status IN ('completed','answered') AND finished_at IS NOT NULL""")
    # Older DM pages check for failed deliveries. Task links can run from
    # an answer to its question (the primary key) or in the other direction.
    db.execute("CREATE INDEX IF NOT EXISTS org_chat_returned ON org_events(member_id,id) WHERE kind='returned'")
    db.execute("CREATE INDEX IF NOT EXISTS org_chat_question ON org_chat_answers(message)")
    # Worklog detail resolves a direct reply in either direction. The route
    # table is optional and can first appear after this workspace upgrade.
    db.execute("""CREATE INDEX IF NOT EXISTS org_event_reply ON org_events(reply_to)
                  WHERE reply_to IS NOT NULL""")
    from . import org_replies
    org_replies.lookup_indexes(db)
    org_replies.pending_index(db)
    if db.table_exists("org_discussion_rooms"):
        dirty = db.execute("SELECT thread FROM org_discussion_rooms WHERE dirty=1").fetchall()
        for thread, in dirty:
            db.execute("DELETE FROM org_discussion_rooms WHERE thread=%s",(thread,))
            db.execute("DELETE FROM org_discussion_posts WHERE thread=%s",(thread,))
        for thread, in dirty:
            db.execute("""INSERT INTO org_discussion_posts(event,thread)
                SELECT event_id,thread FROM org_chat_log WHERE thread=%s ORDER BY event_id""",(thread,))
        return
    db.execute("""CREATE TABLE org_discussion_rooms(
        thread TEXT PRIMARY KEY,n BIGINT NOT NULL DEFAULT 0,last BIGINT NOT NULL DEFAULT 0,
        stamp BIGINT,owner INTEGER NOT NULL DEFAULT 0,dirty INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE INDEX org_discussion_dirty ON org_discussion_rooms(thread) WHERE dirty=1")
    db.execute("""CREATE TABLE org_discussion_posts(
        event BIGINT PRIMARY KEY,thread TEXT NOT NULL,root BIGINT,
        n BIGINT NOT NULL DEFAULT 0,latest BIGINT,a TEXT,b TEXT,c TEXT)""")
    db.execute("CREATE INDEX org_discussion_history ON org_discussion_posts(thread,root,event)")
    # Backfill and ordinary posts, including human posts, use the same path.
    # Only a real, earlier parent in this room can provide a root. This bounds
    # work per append even for replies nested many thousands of levels deep.
    db.execute("""CREATE FUNCTION org_discussion_add_row() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        INSERT INTO org_discussion_rooms(thread,n,last,stamp,owner)
          SELECT NEW.thread,1,id,created_at,(member_id='owner')::integer FROM org_events WHERE id=NEW.event
          ON CONFLICT(thread) DO UPDATE SET n=org_discussion_rooms.n+1,
            last=greatest(org_discussion_rooms.last,excluded.last),
            stamp=CASE WHEN org_discussion_rooms.stamp IS NULL THEN NULL
                       ELSE greatest(org_discussion_rooms.stamp,excluded.stamp) END,
            owner=greatest(org_discussion_rooms.owner,excluded.owner),
            dirty=greatest(org_discussion_rooms.dirty,(org_discussion_rooms.last>=excluded.last)::integer);
        UPDATE org_discussion_posts SET root=(
          SELECT CASE WHEN e.reply_to IS NULL THEN e.id ELSE p.root END
            FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
            LEFT JOIN org_discussion_posts p ON p.event=e.reply_to AND p.event<e.id AND p.thread=l.thread
            WHERE e.id=NEW.event AND e.kind='group' AND l.inferred=0
              AND NOT EXISTS(SELECT 1 FROM org_simulated_events s WHERE s.id=e.id))
          WHERE event=NEW.event;
        UPDATE org_discussion_posts SET n=n+1,latest=NEW.event,
            a=(SELECT member_id FROM org_events WHERE id=NEW.event),
            b=CASE WHEN a=(SELECT member_id FROM org_events WHERE id=NEW.event) THEN b ELSE a END,
            c=CASE WHEN (SELECT member_id FROM org_events WHERE id=NEW.event) IN (a,b) THEN c ELSE b END
          WHERE event=(SELECT root FROM org_discussion_posts WHERE event=NEW.event) AND event!=NEW.event;
        RETURN NEW;
      END
      $$""")
    db.execute("""CREATE TRIGGER org_discussion_add AFTER INSERT ON org_discussion_posts FOR EACH ROW
        EXECUTE FUNCTION org_discussion_add_row()""")
    # Recreating a removed chat link preserves the old dirty-room behavior;
    # the existing insert trigger reconstructs it and no stale root is used.
    db.execute("""CREATE FUNCTION org_discussion_link_row() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        DELETE FROM org_discussion_posts WHERE event=NEW.event_id;
        INSERT INTO org_discussion_posts(event,thread) VALUES(NEW.event_id,NEW.thread);
        RETURN NEW;
      END
      $$""")
    db.execute("""CREATE TRIGGER org_discussion_link AFTER INSERT ON org_chat_log FOR EACH ROW
        WHEN (starts_with(NEW.thread,'group:')) EXECUTE FUNCTION org_discussion_link_row()""")
    # Uncommon changes, including Trash and Restore from an older deployment,
    # must never expose stale ancestry. Read the affected room directly until
    # the next write can repair it. Body and source changes need no invalidation.
    changes = (
        ("move","UPDATE OF event_id,thread,inferred ON org_chat_log","OLD.thread","NEW.thread"),
        ("remove","DELETE ON org_chat_log","OLD.thread"),
        ("edit","UPDATE OF reply_to,kind,member_id,created_at ON org_events",
         "(SELECT thread FROM org_chat_log WHERE event_id=OLD.id)"),
        ("simulate","INSERT ON org_simulated_events","(SELECT thread FROM org_chat_log WHERE event_id=NEW.id)"),
        ("restore","DELETE ON org_simulated_events","(SELECT thread FROM org_chat_log WHERE event_id=OLD.id)"),
    )
    for name, event, *rooms in changes:
        invalidate = "".join(f"""INSERT INTO org_discussion_rooms(thread,dirty)
            SELECT {room},1 WHERE starts_with({room},'group:')
            ON CONFLICT(thread) DO UPDATE SET dirty=1;""" for room in rooms)
        db.execute(f"""CREATE FUNCTION org_discussion_{name}_row() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN {invalidate} RETURN NULL; END $$""")
        db.execute(f"""CREATE TRIGGER org_discussion_{name} AFTER {event} FOR EACH ROW
          EXECUTE FUNCTION org_discussion_{name}_row()""")
    db.execute("""INSERT INTO org_discussion_posts(event,thread)
        SELECT event_id,thread FROM org_chat_log WHERE starts_with(thread,'group:') ORDER BY event_id""")



class Discussions:
    def __init__(self, db, thread, *, after=0, exclude=()):
        self.db = db
        self.thread = thread
        self.after = after
        self.exclude = exclude
        self.roots = {}
        self.info = {}
        self.loaded = set()
        self.fast = indexed(db, thread)
        if not self.fast:
            # Old read-only workspaces and invalidated rooms only.
            self._filter(db.execute("""SELECT e.id,e.reply_to,e.member_id,e.created_at
                FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                WHERE l.thread=%s AND l.event_id>%s AND l.inferred=0 AND e.kind='group'
                AND NOT EXISTS(SELECT 1 FROM org_simulated_events s WHERE s.id=e.id)
                ORDER BY l.event_id""", (thread,after)))

    def _accepted(self, rows):
        # Channel participants may see only part of a branch. Check the real
        # source for each candidate in bounded batches and retain a reply only
        # when its parent survived too. Never return the owner's hidden counts.
        valid = set()
        while batch := rows.fetchmany(256):
            hidden = self.exclude([r[0] for r in batch]) if callable(self.exclude) else self.exclude
            for row in batch:
                key,parent = row[:2]
                if key not in hidden and (parent is None or parent in valid):
                    valid.add(key)
                    yield row

    def _filter(self, rows):
        authors = {}
        for key,parent,author,stamp in self._accepted(rows):
            if parent is None:
                self.roots[key] = key
                authors[key] = author
                continue
            root = self.roots[key] = self.roots[parent]
            if root not in self.info:
                self.info[root] = dict(root=root,member_id=authors[root],count=0,participants=[])
            summary = self.info[root]
            summary["count"] += 1
            summary["latest"] = key
            summary["updated_at"] = stamp
            people = summary["participants"]
            if author in people:
                people.remove(author)
            people.insert(0,author)
            del people[3:]

    def visible(self, keys):
        """Latest-message and reply checks need ancestors, not sibling counts."""
        if not self.fast or not self.exclude:
            return self.resolve(keys)
        keys = set(keys)
        # The indexed parent relation is strictly decreasing. UNION visits
        # each ancestor once even when all page entries share a long path.
        # Carry the exact parent through the recursive relation. Each
        # anchor and ancestor is a primary-key seek; don't join the whole
        # retained event log again to recover a parent already read.
        rows = self.db.execute("""WITH RECURSIVE chain(event,reply_to) AS (
            SELECT d.event,e.reply_to FROM unnest(%s::bigint[]) k(event)
            CROSS JOIN LATERAL (SELECT event FROM org_discussion_posts
                WHERE event=k.event AND thread=%s AND root>%s LIMIT 1) d
            CROSS JOIN LATERAL (SELECT reply_to FROM org_events WHERE id=d.event LIMIT 1) e
            UNION
            SELECT c.reply_to,e.reply_to FROM chain c
            CROSS JOIN LATERAL (SELECT reply_to FROM org_events WHERE id=c.reply_to LIMIT 1) e
            WHERE c.reply_to<c.event)
            SELECT event,reply_to FROM chain ORDER BY event""",(list(keys),self.thread,self.after))
        return {key for key,_ in self._accepted(rows) if key in keys}

    def resolve(self, keys):
        """Return eligible IDs and resolve summaries needed when rendering a page."""
        keys = set(keys)
        if self.fast and (need := keys - self.roots.keys()):
            # Start at the few requested IDs, never a whole-room index range.
            rows = self.db.execute("""SELECT p.event,p.root,e.member_id,r.n,r.latest,a.created_at,r.a,r.b,r.c
                FROM unnest(%s::bigint[]) k(event)
                CROSS JOIN LATERAL (SELECT event,root,thread FROM org_discussion_posts
                                    WHERE event=k.event LIMIT 1) p
                JOIN org_discussion_posts r ON r.event=p.root
                JOIN org_events e ON e.id=p.root LEFT JOIN org_events a ON a.id=r.latest
                WHERE p.thread=%s AND p.root>%s""",
                (list(need),self.thread,self.after))
            if self.exclude:
                # No scan of unrelated posts in this room, even with a custom
                # visibility check. Each selected branch is evaluated once.
                branches = {r[1] for r in rows} - self.loaded
                if branches:
                    self.loaded.update(branches)
                    self._filter(self.db.execute("""SELECT e.id,e.reply_to,e.member_id,e.created_at
                        FROM org_discussion_posts d JOIN org_events e ON e.id=d.event
                        WHERE d.thread=%s AND d.root IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
                        ORDER BY d.root,d.event""", (self.thread,store.compact(list(branches)))))
            else:
                for key,root,sender,n,last,stamp,*people in rows:
                    self.roots[key] = root
                    if n and root not in self.info:
                        self.info[root] = dict(root=root,member_id=sender,count=n,latest=last,
                                               updated_at=stamp,participants=[p for p in people if p])
        return keys.intersection(self.roots)

    def page(self, anchor, before, limit):
        store.integer(anchor,1,2**63-1,"discussion")
        if not self.resolve([anchor]):
            raise store.Conflict("Select a message from this group.")
        root = self.roots[anchor]
        if self.fast and not self.exclude:
            replies = (r[0] for r in self.db.execute("""SELECT event FROM org_discussion_posts
                WHERE thread=%s AND root=%s AND event>%s AND event<%s ORDER BY event DESC LIMIT %s""",
                (self.thread,root,root,before or 2**63-1,limit+1)))
        else:
            replies = (key for key in reversed(self.roots)
                       if key!=root and (before is None or key<before) and self.roots[key]==root)
        return root, store.compact([root,*islice(replies,limit+1)])

    def attach(self, items):
        self.resolve(i["id"] for i in items)
        roots = set()
        for item in items:
            root = self.roots.get(item["id"])
            if root in self.info:
                item["discussion"] = self.info[root]
                roots.add(root)
        return roots
