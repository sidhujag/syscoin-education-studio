"""Small, original vector animations. No templates, files, fonts or URLs from a member."""
from functools import cache
from hashlib import sha256
from html import escape
import json
import math
import re
import unicodedata
import zlib

from . import org_store as store


VERSION=2
_SCHEMA="""CREATE TABLE IF NOT EXISTS org_story_renders(
 work INTEGER NOT NULL REFERENCES org_work(id), language TEXT NOT NULL, renderer INTEGER NOT NULL,
 input_digest TEXT NOT NULL, output_digest TEXT NOT NULL, packet BLOB NOT NULL,
 PRIMARY KEY(work,language)
) WITHOUT ROWID"""

# All artwork is drawn here. The frame vocabulary is deliberately closed.
_ART={
 "studio":"""<rect x="345" y="57" width="590" height="310" rx="30" fill="#102d3c"/>
    <rect x="359" y="71" width="562" height="282" rx="18" fill="#195264"/>
    <path d="M541 400h198M640 357v36" stroke="#102d3c" stroke-width="28" stroke-linecap="round"/>
    <path d="M420 245v-40m30 90V155m30 124V171m30 80v-52m30 34v-16m200 16v-16m30 34v-52m30 80V171m30 124V155m30 90v-40"
          stroke="#86edd0" stroke-width="13" stroke-linecap="round"/>
    <rect x="597" y="117" width="86" height="136" rx="43" fill="#ffd464"/>
    <path d="M570 205v6a70 70 0 0 0 140 0v-6M640 285v28m-39 0h78" stroke="#fff3db"
          stroke-width="13" stroke-linecap="round" fill="none"/>""",
 "workshop":"""<g transform="translate(316 30)">
    <rect x="204" y="20" width="270" height="350" rx="24" fill="#12394b" transform="rotate(10 339 195)"/>
    <rect x="182" y="4" width="270" height="350" rx="24" fill="#fff"/>
    <rect x="253" width="128" height="32" rx="12" fill="#ff886d"/>
    <path d="M280 96h121M280 188h121M280 280h121" stroke="#164458" stroke-width="14" stroke-linecap="round"/>
    <path d="M219 96l13 13 24-31m-37 110 13 13 24-31m-37 110 13 13 24-31"
          stroke="#077b70" stroke-width="13" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="497" cy="145" r="80" stroke="#154356" stroke-width="20" fill="#97f1d9" fill-opacity=".6"/>
    <path d="M559 205l76 76" stroke="#154356" stroke-width="32" stroke-linecap="round"/>
    <path d="M81 110v116m-58-58h116" stroke="#f7ad4b" stroke-width="17" stroke-linecap="round"/></g>""",
 "conversation":"""<path d="M320 55h385a40 40 0 0 1 40 40v132a40 40 0 0 1-40 40H448l-100 80v-80h-28a40 40 0 0 1-40-40V95a40 40 0 0 1 40-40" fill="#164458"/>
    <path d="M363 133h244m-244 56h150" stroke="#93f1cf" stroke-width="20" stroke-linecap="round"/>
    <path d="M653 175h307a40 40 0 0 1 40 40v116a40 40 0 0 1-40 40h-32v68l-91-68H653a40 40 0 0 1-40-40V215a40 40 0 0 1 40-40" fill="#ff8765"/>
    <g fill="#142f41"><circle cx="734" cy="274" r="17"/><circle cx="806" cy="274" r="17"/><circle cx="878" cy="274" r="17"/></g>""",
 "outdoors":"""<circle cx="820" cy="184" r="124" fill="#ff9a69"/>
    <path d="M130 377 482 95l116 108L727 97l361 280" fill="#99cbba"/>
    <path d="M391 168l91-73 83 77-53-23-30 27-38-24" fill="white"/>
    <path d="M0 317Q288 174 667 318T1280 219V466H0" fill="#19948c"/>
    <path d="M0 409Q344 265 707 365T1280 312V466H0" fill="#0e5b62"/>
    <path d="M142 425l72-146 72 146m-55-19 75-197 75 197m562 9 69-147 69 147m-39 29 78-216 78 216" fill="#113e4d"/>
    <path d="M586 467Q853 398 659 367T751 318Q606 349 703 355T695 467" fill="#fff2d4"/>"""
}


# Approximate bold Arial advances in hundredths of an em. The explicit SVG
# length below keeps a different system font inside the same safe area.
_ADVANCE={c:w for w,group in (
    (24,"'"),(28," ,./I\\ijl|"),(33,"!()-:;[]`ft"),(39,"*r{}"),(50,'"z'),
    (56,"#$0123456789J_aceksvxy"),(58,"+<=>^~"),(61,"?¿FLTZbdghnopqu"),
    (67,"EPSVXY"),(72,"&ABCDHKNRU"),(78,"GOQw"),(83,"M"),(89,"%m"),
    (95,"W"),(98,"@")) for c in group}
_CAPTION_WIDTH=1100  # 90 px of margin on each side.


def _advance(ch):
    if unicodedata.category(ch) in ("Mn","Me","Cf") or "\U0001f3fb"<=ch<="\U0001f3ff":
        return 0
    if unicodedata.east_asian_width(ch) in "WF":
        return 100
    return _ADVANCE.get(unicodedata.normalize("NFD",ch)[0],65)


def _layout(text):
    """Prefer intact words and balanced lines. The authoring limit is 240 characters."""
    width=[0]
    for ch in text:
        width.append(width[-1]+_advance(ch))
    words=[m.span() for m in re.finditer(r"\S+",text)]
    # Avoid separating names or amounts from their units when a similar fit exists.
    keep={end for start,end in words[:-1] if text[end-1].isdigit() or
          (text[start].isupper() and text[end+1].isupper())}
    for size in (52,47,42,37,32,27,24,21,18):
        limit=_CAPTION_WIDTH*100//size
        rows=int(188/(size*1.24))
        if width[-1]>rows*(limit+_ADVANCE[" "]):
            continue
        stops=[]
        for start,end in words:
            length=width[end]-width[start]
            if length>limit:
                # Reduce the type size for a long name. Only a run too long
                # even at 32 px needs breaks inside the word.
                if length<=_CAPTION_WIDTH*100//32:
                    break
                stops.extend(i for i in range(start+1,end)
                             if width[i+1]>width[i] and (size==18 or text[i-1]!="\u200d"))
            stops.append(end)
        if not stops or stops[-1]!=len(text):
            continue
        # For each break store (fewest lines, squared slack, previous break).
        best={0:(0,0,0)}
        for end in stops:
            choice=None
            for prev,(n,cost,_) in reversed(best.items()):
                start=prev+(text[prev]==" ")
                slack=limit-(width[end]-width[start])
                if slack<0:
                    break
                if n<rows:
                    penalty=limit**2//3 if prev in keep else 0
                    candidate=(n+1,cost+slack**2+penalty,prev)
                    if choice is None or candidate<choice:
                        choice=candidate
            if choice:
                best[end]=choice
        if len(text) in best:
            lines=[]
            end=len(text)
            while end:
                prev=best[end][2]
                start=prev+(text[prev]==" ")
                lines.append((text[start:end],(width[end]-width[start])*size/100))
                end=prev
            return size,lines[::-1]
    raise ValueError("Shorten the storyboard caption.")


def _caption(text):
    size,lines=_layout(text)
    return "".join(f'<text x="640" y="{595+(i-(len(lines)-1)/2)*size*1.24+size*.32:g}" '
                   f'font-size="{size}" font-weight="600" text-anchor="middle" fill="white" '
                   f'textLength="{length:g}" lengthAdjust="spacingAndGlyphs" '
                   f'unicode-bidi="plaintext">{escape(line)}</text>' for i,(line,length) in enumerate(lines))


def _panel(frame,n,count,language,rendered_caption):
    stage=frame.get("stage","draft").upper()
    number=frame.get("source")
    source=f'REF {number:02}' if number else 'DRAFT'
    heading="FIELD NOTES"
    if language.split("-")[0]=="es":
        stage={"EDUCATIONAL":"EDUCACIÓN","PROPOSED":"PROPUESTA","TESTNET":"RED DE PRUEBAS",
               "RELEASED":"VERSIÓN PUBLICADA","DRAFT":"BORRADOR"}[stage]
        heading="NOTAS DE CAMPO"
        if not number:
            source="BORRADOR"
    return (f'<rect width="1280" height="720" fill="#fff4de"/>{_ART[frame["scene"]]}'
            '<rect x="0" y="461" width="1280" height="259" fill="#102d3c"/>'
            '<g fill="#143747" font-size="23" font-weight="700" letter-spacing="2">'
            f'<text x="44" y="54">{heading}</text>'
            f'<text x="1236" y="54" text-anchor="end">{n+1:02} / {count:02}</text></g>'
            '<g fill="#8ee8ce" font-size="21" font-weight="700" letter-spacing="2">'
            f'<text x="46" y="499">{stage}</text>'
            f'<text x="1234" y="499" text-anchor="end">{source}  ·  {language.upper()}</text></g>'
            f'{rendered_caption}')


def _svg(content):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" '
            'viewBox="0 0 1280 720" font-family="Arial, sans-serif">'+content+'</svg>')


def _cue(ms):
    return f"00:{ms//60000:02}:{ms//1000%60:02}.{ms%1000:03}"


def _render(story,language,*,render_caption=None):
    render_caption = _caption if render_caption is None else render_caption
    scenes=story["frames"]
    subtitles=story.get("subtitles",{})
    main=[frame["caption"] for frame in scenes]
    track=subtitles.get(language,main)
    timeline=[]
    cursor=0
    for n,frame in enumerate(scenes):
        longest=max(len(lines[n]) for lines in [main,*subtitles.values()])
        seconds=frame.get("seconds",max(4,math.ceil(longest/14)))
        timeline.append((cursor,cursor+seconds*1000))
        cursor+=seconds*1000
    frames=[]
    cues=["WEBVTT\n"]
    animation=[]
    for n,(start,end) in enumerate(timeline):
        panel=_panel(scenes[n],n,len(scenes),language,render_caption(track[n]))
        frames.append(dict(start_ms=start,end_ms=end,svg=_svg(panel)))
        cues.append(f"{_cue(start)} --> {_cue(end)}\n{escape(track[n],quote=False)}\n")
        steps=[(0,int(n==0))]
        if start:
            steps.append((start,1))
        steps.append((end,0))
        if end<cursor:
            steps.append((cursor,0))
        times=";".join(f"{t/cursor:.9g}" for t,v in steps)
        values=";".join(str(v) for t,v in steps)
        animation.append(f'<g opacity="{int(n==0)}"><animate attributeName="opacity" '
                         f'values="{values}" keyTimes="{times}" calcMode="discrete" '
                         f'dur="{cursor}ms" repeatCount="indefinite"/>{panel}</g>')
    animation.append('<rect y="708" width="0" height="12" fill="#92efd0">'
                     f'<animate attributeName="width" from="0" to="1280" dur="{cursor}ms" '
                     'repeatCount="indefinite"/></rect>')
    return dict(duration_ms=cursor,frames=frames,svg=_svg("".join(animation)),vtt="\n".join(cues)+"\n")


def _digest(story):
    return sha256(store.compact(story).encode()).hexdigest()


def record(db,work,story):
    """Run inside the member's transaction. Even without a browser every track has finished media."""
    db.execute(_SCHEMA)
    # Layout depends only on the exact caption text, not the track or scene.
    # Reuse it within this record, including across regional language tracks.
    render_caption=cache(_caption)
    for language in [story.get("language","und"),*story.get("subtitles",{})]:
        data=zlib.compress(store.compact(_render(story,language,render_caption=render_caption)).encode())
        db.execute("INSERT INTO org_story_renders VALUES(?,?,?,?,?,?)",
                   (work,language,VERSION,_digest(story),sha256(data).hexdigest(),data))


def package(db,row,story,sources,info,language):
    if language not in info["languages"]:
        raise ValueError("Choose a language in this revision.")
    saved=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_story_renders'").fetchone():
        saved=db.execute("""SELECT * FROM org_story_renders WHERE work=? AND language=? AND renderer=?""",
                         (info["work_id"],language,VERSION)).fetchone()
    if saved:
        if (saved["input_digest"]!=_digest(story) or
                sha256(saved["packet"]).hexdigest()!=saved["output_digest"]):
            raise store.Conflict("The saved illustration needs to be rendered again.")
        packet=json.loads(zlib.decompress(saved["packet"]))
    else:
        packet=_render(story,language)  # Storyboards created before this renderer.
    # Preserve timing, citations and anonymous scenes. No private brief, author, roster or body.
    frames=[]
    for raw,timing in zip(story["frames"],packet["frames"]):
        frame={k:v for k,v in raw.items() if k!="member_ids"}
        frame.update(start_ms=timing["start_ms"],end_ms=timing["end_ms"])
        frames.append(frame)
    source={k:v for k,v in story.items() if k!="frames"}
    source.update(renderer=VERSION,title=row["title"],frames=frames,sources=sources,
                  version=row["version"],pin=info["pin"],language=story.get("language","und"))
    return dict(packet,pin=info["pin"],language=language,source=source)
