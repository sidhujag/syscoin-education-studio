"""Correlate this Attendee participant's Meet captions with speech its Live session heard.

Only display labels travel beyond this call. They establish neither a person's
identity nor their authority. The caption service is optional on the audio path.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re
import unicodedata

from . import org_store as store
from .attendee import participants


def _label(value):
    try:
        name=unicodedata.normalize("NFC",store.clean(value,56,"participant"))
    except ValueError:
        return ""
    if (name.casefold() in {"owner","user","participant","you","host","system","studio owner","unknown"}
            or not any(c.isalnum() for c in name)
            or not all(c.isalnum() or c in " ._-’'()" or unicodedata.category(c).startswith("M") for c in name)):
        return ""
    return name


def _words(text):
    text=unicodedata.normalize("NFKC",text).casefold().replace("−","-")
    return re.findall(r"[+-]?\d+(?:[.,]\d+)*|\w+",text)


class Captions:
    def __init__(self,api,bot,epoch_ms,*,transient=False):
        self.api=participants(api)
        self.bot=bot
        self.epoch=epoch_ms
        self.transient=transient
        self.live_lines=[]
        self.captions={}
        self.events={}
        self.watermark=None
        self.transcript_watermark=None
        self.labels={}
        self.edges={}
        self.cuts=defaultdict(list)
        self.changed=True
        self.speech=False

    def fetch(self,now):
        """Fetch with overlap. Always rebuild the route on the original bot, even when paged."""
        def cursor(at):
            return None if at is None else datetime.fromtimestamp(
                (at-15000)/1000,tz=timezone.utc).isoformat()
        rows,events=self.api.updates(self.bot,cursor(self.watermark),cursor(self.transcript_watermark))
        return rows,events,now

    def ingest(self,rows,events,now):
        for row in rows or ():
            uid,at=row.get("speaker_uuid"),row.get("timestamp_ms")
            if not isinstance(uid,str) or not uid or type(at)!=int:
                continue
            # The caption text can be revised or withdrawn. Replace the
            # original instead of treating the revision as another speaker.
            if row!=self.captions.get((uid,at)):
                self.changed=True
                self.captions[uid,at]=row
        for e in events:
            key=e.get("participant_uuid"),e.get("timestamp_ms"),e.get("event_type")
            if isinstance(key[0],str) and key[0] and type(key[1])==int and self.events.get(key)!=e:
                self.events[key]=e
                self.changed=True
                if key[2]=="speech_start":
                    self.speech=True
        if rows is not None:
            self.transcript_watermark=now
        if self.transient:
            # The optional provider's word evidence is needed only briefly
            # for current speaker attribution; never retain a room transcript.
            self.captions=dict(sorted(((key,row) for key,row in self.captions.items() if key[1]>=now-60000),
                                      key=lambda pair:pair[0][1])[-256:])
        self.watermark=now

    def boundary(self,key,offset,at):
        if offset and len(self.cuts[key])<32:
            self.cuts[key].append((offset,at))

    def present(self,organizer):
        """Use only a unique public label, never an email, nickname guess or host flag."""
        label=_label(organizer)
        if not label or not all(c.isalpha() or c in " -’'" for c in label):
            return ""
        active={}
        for (uid,_,kind),event in sorted(self.events.items(),
                key=lambda pair:(pair[0][1],pair[0][2]=="leave")):
            if kind=="leave":
                active.pop(uid,None)
            elif kind=="join" or kind=="update" and uid in active:
                active[uid]=_label(event.get("participant_name"))
        matches=[name for name in active.values() if name.casefold()==label.casefold()]
        return matches[0] if len(matches)==1 else ""

    def spacing(self,lines):
        # Notes trim outside whitespace. Keep only boundary flags, not a second transcript.
        for line in lines:
            text=line["text"]
            self.edges[line["id"]]=(text[:1].isspace(),text[-1:].isspace())

    def observe(self,lines):
        """Bounded visit-local hearing for speaker labels, never a database row."""
        self.spacing(lines)
        # Only an actual heard participant line can establish speaker labels.
        self.live_lines.extend(dict(line,text=store.clean(line["text"],2400,"caption"))
                               for line in lines if line["role"]=="user")
        if self.live_lines:
            end=max(line["to"] for line in self.live_lines)
            self.live_lines=sorted((line for line in self.live_lines if line["to"]>=end-60000),
                                   key=lambda line:(line["from"],line["to"]))[-96:]
        keep={line["id"] for line in self.live_lines}
        self.edges={key:value for key,value in self.edges.items() if key in keep}
        # Keep current incomplete caption boundaries while the next batch drains.
        self.cuts=defaultdict(list,((key,value) for key,value in list(self.cuts.items())[-192:] if key in keep or key not in self.labels))

    def reconcile_live(self):
        """Reuse exact speaker evidence in memory. No notes or shared history."""
        lines=self.live_lines
        if self.watermark is not None:
            lines=[line for line in lines if self.epoch+line["to"]>=self.watermark-60000]
            self.live_lines=lines
        ids={line["id"] for line in lines}
        labels=self._matches(lines)
        updates=[]
        for key,(turns,parts,cut) in self.labels.items():
            if (key in ids and labels.get(key)!=self.labels[key]
                    and (key not in labels or labels[key][1:]!=(parts,cut))
                    and all(part in ids for part,_ in parts)):
                updates.extend(dict(display="unknown",heard=text) for _,text in turns)
        for key,(turns,parts,cut) in labels.items():
            if self.labels.get(key)!=labels[key]:
                updates.extend(dict(display=name,heard=text) for name,text in turns)
        self.labels=labels
        return updates

    def _runs(self,lines):
        """Bounded Live runs. Never bridge overlapping speech or an unavailable part."""
        for index,line in enumerate(lines):
            if line["role"]!="user" or not line["text"]:
                continue
            text=line["text"]
            parts=((line["id"],""),)
            yield line["from"],line["to"],text,parts
            previous=line
            for part in lines[index+1:index+8]:
                if (part["role"]!="user" or not part["text"] or part["to"]-line["from"]>12000
                        or not 0<=part["from"]-previous["to"]<=650):
                    break
                left=self.edges.get(previous["id"],(False,False))[1]
                right=self.edges.get(part["id"],(False,False))[0]
                sep=" " if left or right else ""
                text+=sep+part["text"]
                if len(text)>1800:
                    break
                parts+=((part["id"],sep),)
                yield line["from"],part["to"],text,parts
                previous=part

    def match(self,lines):
        return {key:turns[0][0] for turns,parts,cut in self._matches(lines).values()
                if not cut for key,_ in parts}

    def _matches(self,lines):
        names=defaultdict(set)
        history=defaultdict(list)
        windows=[]
        active={}
        for (uid,at,kind),e in sorted(self.events.items(),key=lambda item:item[0][1]):
            if name:=_label(e.get("participant_name")):
                names[name.casefold()].add(uid)
            if kind in ("join","leave"):
                history[uid].append((at,kind))
            if kind=="speech_start":
                active.setdefault(uid,at)
            elif kind in ("speech_stop","leave") and uid in active:
                windows.append((uid,active.pop(uid),at))
        windows.extend((uid,at,float("inf")) for uid,at in active.items())
        by_text=defaultdict(list)
        streams=defaultdict(list)
        spans=[]
        for (uid,at),c in self.captions.items():
            duration=c.get("duration_ms")
            if type(duration)!=int or duration<0:
                continue
            name=_label(c.get("speaker_name"))
            spans.append((uid,at,at+duration))
            if name:
                names[name.casefold()].add(uid)
            text=(c.get("transcription") or {}).get("transcript")
            if name and isinstance(text,str) and (words:=_words(text)):
                streams[uid].append((at,at+duration,name,words))
        # The caption service can split a single Live utterance. Permit
        # only adjacent captions of the same participant, in order.
        for uid,parts in streams.items():
            parts.sort()
            for i,(at,until,name,words) in enumerate(parts):
                tokens=tuple(words)
                stamps=(at,)
                by_text[tokens].append((uid,at,name,stamps))
                for tick,end,label,more in parts[i+1:i+8]:
                    if label!=name or tick<until or tick-until>650 or end-at>12000:
                        break
                    tokens+=tuple(more)
                    stamps+=(tick,)
                    by_text[tokens].append((uid,at,name,stamps))
                    until=end
        bounds={line["id"]:line for line in lines}
        matches=[]
        claims=Counter()
        used=Counter()
        def evidence(begin,finish,text,parts=()):
            start,end=self.epoch+begin,self.epoch+finish
            words=tuple(_words(text))
            choices=[row for row in by_text.get(words,()) if start-900<=row[1]<=end+2500]
            if len(choices)!=1:
                return
            uid,at,name,stamps=choices[0]
            if stamps[-1]>end+2500:
                return
            if len(parts)>1:
                # One exact caption must span both outer fragments. Neither
                # similar text elsewhere nor separate speakers license a join.
                if (len(stamps)!=1 or at>=self.epoch+bounds[parts[0][0]]["to"]
                        or at+self.captions[uid,at]["duration_ms"]<=self.epoch+bounds[parts[-1][0]]["from"]):
                    return
                try:
                    store.clean(text,1800,"transcript")
                except ValueError:
                    return
            if len(names[name.casefold()])>1 or (history and uid not in history):
                return
            if any(kind=="leave" and min(start,at)<=stamp<=max(end,at) for stamp,kind in history.get(uid,())):
                return
            status=[kind for stamp,kind in history.get(uid,()) if stamp<=start]
            if history and (not status or status[-1]!="join"):
                return
            if any(other!=uid and a<end and b>start for ranges in (windows,spans) for other,a,b in ranges):
                return
            if not parts and (len(stamps)!=1 or at<start
                              or not 0<self.captions[uid,at]["duration_ms"]<=end-at):
                return
            return uid,name,[(uid,t) for t in stamps]

        for begin,finish,text,parts in self._runs(lines):
            if not (found:=evidence(begin,finish,text,parts)):
                continue
            _,name,keys=found
            claims.update(keys)
            used.update(key for key,_ in parts)
            matches.append((((name,text),),parts,None,keys))
        # Split only on an observed Live boundary and two unique, different
        # participants' captions contained entirely on their respective sides.
        for line in lines:
            key=line["id"]
            if line["role"]!="user" or not line["text"]:
                continue
            for offset,at in self.cuts.get(key,()):
                left,right=line["text"][:offset].strip(),line["text"][offset:].strip()
                one=evidence(line["from"],at,left)
                two=evidence(at,line["to"],right)
                if not one or not two or one[0]==two[0]:
                    continue
                keys=one[2]+two[2]
                claims.update(keys)
                used[key]+=1
                turns=((one[1],left),(two[1],right))
                matches.append((turns,((key,""),),(offset,at//1000-line["from"]//1000),keys))
        # A repeated phrase must have unique evidence in both directions.
        return {parts[0][0]:(turns,parts,cut) for turns,parts,cut,keys in matches
                if all(claims[k]==1 for k in keys) and all(used[key]==1 for key,_ in parts)}

    def reconcile(self,path,ticket):
        """Check only active, already saved lines. Never import caption text as a memory."""
        def heard(db):
            return [dict(r) for r in db.execute("""SELECT s.event AS id,s.speaker AS role,
                CASE WHEN n.withdrawn_at IS NULL AND n.superseded_by IS NULL THEN n.body END AS text,
                s.start_ms AS "from",s.end_ms AS "to",s.note FROM org_calls c
                JOIN org_spoken s ON c.id=s.call JOIN org_notes n ON s.note=n.id AND n.member_id=c.actor
                WHERE c.ticket=%s AND c.channel='Meet' AND c.status='live'
                AND s.end_ms<=(c.expires-c.start)*1000
                ORDER BY s.start_ms,n.id""",(ticket,))]
        with store.database(path) as db:
            lines=heard(db)
        if self._matches(lines)==self.labels:
            return []
        with store.database(path,write=True) as db:
            lines=heard(db)
            labels=self._matches(lines)
            db.execute("""CREATE TABLE IF NOT EXISTS org_meet_names(
                note BIGINT PRIMARY KEY REFERENCES org_notes(id) ON DELETE CASCADE, display TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS org_meet_parts(
                note BIGINT PRIMARY KEY REFERENCES org_notes(id) ON DELETE CASCADE,
                head BIGINT NOT NULL REFERENCES org_notes(id) ON DELETE CASCADE,
                position INTEGER NOT NULL, spacer TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS org_meet_heads ON org_meet_parts(head,position)")
            db.execute("""CREATE TABLE IF NOT EXISTS org_meet_splits(
                note BIGINT PRIMARY KEY REFERENCES org_meet_parts(note) ON DELETE CASCADE,
                "offset" INTEGER NOT NULL, elapsed INTEGER NOT NULL, first TEXT NOT NULL, second TEXT NOT NULL)""")
            ids={line["id"]:line["note"] for line in lines}
            visible={line["id"] for line in lines if line["text"]}
            updates=[]
            for key,(turns,parts,cut) in self.labels.items():
                if labels.get(key)==self.labels[key] or key not in ids:
                    continue
                db.execute("DELETE FROM org_meet_names WHERE note=%s",(ids[key],))
                db.execute("DELETE FROM org_meet_parts WHERE head=%s",(ids[key],))
                if (key not in labels or labels[key][1:]!=(parts,cut)) and all(k in visible for k,_ in parts):
                    updates.extend(dict(display="unknown",heard=text) for _,text in turns)
            for key,(turns,parts,cut) in labels.items():
                if self.labels.get(key)==labels[key]:
                    continue
                if not cut:
                    db.execute("INSERT INTO org_meet_names VALUES(%s,%s) ON CONFLICT(note) DO UPDATE SET display=excluded.display",(ids[key],turns[0][0]))
                # Both projections keep the raw note out of generic recall.
                if len(parts)>1 or cut:
                    db.executemany("INSERT INTO org_meet_parts VALUES(%s,%s,%s,%s)",
                        ((ids[event],ids[key],i,sep) for i,(event,sep) in enumerate(parts)))
                if cut:
                    db.execute("INSERT INTO org_meet_splits VALUES(%s,%s,%s,%s,%s)",
                               (ids[key],*cut,turns[0][0],turns[1][0]))
                updates.extend(dict(display=name,heard=text) for name,text in turns)
        self.labels=labels
        return updates
