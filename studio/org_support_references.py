"""Local passage selection for public support. Only bundled text can leave this module."""
from collections import Counter
from functools import cached_property
from hashlib import sha256
from math import sqrt
from pathlib import Path
import re

from . import catalog, documents, org_knowledge


DOCS = "https://docs.syscoin.org/docs/"
_INTENTS = {
    "explain why": r"\bwhy\b|\bpor qu[eé]\b",
    "compare": r"\b(?:compare|difference|versus|vs|comparar|diferencia)\b",
    "locate": r"\b(?:where|d[oó]nde)\b",
    "explain how": r"\b(?:how|c[oó]mo)\b",
}
_DEFAULT = "explain"
_FILLER = set("some help get want about need more should would work works use using explain choose run many per "
              "ayuda quiero puedo saber necesito funciona funcionan usar elegir".split())
_SENSITIVE = {"recovery","seed phrase"}


def sensitive(body):
    """Screen the same bilingual concepts used for retrieval, including aliases."""
    return not _SENSITIVE.isdisjoint(org_knowledge._terms(body))


def _words(value):
    return [w for w in org_knowledge._terms(value) if w not in _FILLER]


def can_default(text,reference):
    """Only for legacy answers omitting a choice among multiple passages."""
    return not set(_words(text)).isdisjoint(_words(reference["topic"]+" "+reference["facts"]))


def _pairs(words):
    return {frozenset(pair) for pair in zip(words,words[1:])}


def _passages(page):
    """Keep a section heading with the paragraph or table row it describes."""
    topic=page["title"]
    code=False
    for line in page["excerpt"].splitlines():
        if line.startswith(("```","~~~")):
            code=not code
            continue
        if code or line.startswith((" ","![")):
            continue
        if line.startswith("#"):
            topic=line.lstrip("# ").strip()
            continue
        line=line.replace("**","").replace("`","").strip(" |")
        if (not 36<=len(line)<=550 or not 1<=len(topic)<=160 or
                re.search(r"[@<>]|https?://",line+" "+topic)):
            continue
        yield topic,line


class Library:
    """One snapshot per intake, offer or commit. Do not cache incoming text."""
    def __init__(self,cards):
        self.cards=cards

    @cached_property
    def entries(self):
        try:
            pages=catalog._load_catalog(Path(__file__).resolve().parents[1]/"sources")
        except (OSError,ValueError):
            return {}
        entries={}
        for key,path in documents.PAGES.items():
            page=pages.get(key)
            if not page or not page.get("source_pin") or page["url"]!=DOCS+path:
                continue
            excerpts=[(topic,facts,name) for name,(_,topic,location,facts) in self.cards.items() if location==path]
            excerpts.extend((topic,facts,"") for topic,facts in _passages(page))
            for topic,facts,card in excerpts:
                # A new pin, edited passage or revised card retires the old selection.
                identity="\0".join((page["source_pin"],page["status"],topic,facts))
                token=sha256(identity.encode()).hexdigest()
                entries[token]=dict(topic=topic,facts=facts,source=page["url"],status=page["status"],card=card)
        return entries

    @cached_property
    def terms(self):
        # Reuse Studio's bilingual aliases without searching any member's notes.
        result={}
        for key,item in self.entries.items():
            if not item["card"]:
                title,text=_words(item["topic"]),_words(item["facts"])
                # Index simple inflections alongside the literal wording.
                variants={w[:-1] for w in text if len(w)>4 and w.endswith("s")
                          and not w.endswith(("ss","us","is")) and w not in org_knowledge._CONCEPTS}
                result[key]=(set(title),set(text)|variants,set(text[:10]),_pairs(title)|_pairs(text))
        return result

    @cached_property
    def weights(self):
        counts=Counter(word for title,text,_,_ in self.terms.values() for word in title|text)
        return {word:1/sqrt(count) for word,count in counts.items()}

    def select(self,body,card):
        words=_words(body)
        terms,pairs=set(words),_pairs(words)
        ranked=[]
        for key,(heading,text,opening,adjacent) in self.terms.items():
            common=terms & (heading|text)
            if len(common)<2 and not any(len(word)>=5 for word in terms & heading & text):
                continue
            # A distinctive term repeated in the heading and opening is stronger
            # evidence of the subject than incidental mentions of broad terms.
            match=sum(self.weights[w]*(2 if w in heading and w in opening else 1) for w in sorted(common))
            score=(match,len(pairs & adjacent),len(terms & opening),len(terms & heading),len(terms & text))
            ranked.append((score,key))
        keys=[k for k,r in self.entries.items() if card and r["card"]==card]
        keys.extend(k for _,k in sorted(ranked,key=lambda p:p[0],reverse=True)[:2])
        if not keys:
            return ""
        intent=next((name for name,pattern in _INTENTS.items() if re.search(pattern,body)),_DEFAULT)
        # Only canonical glossary labels, never user-selected tokens or their order.
        concepts=sorted(terms.intersection(org_knowledge._CONCEPTS))[:5]
        return ":".join(("v1",intent,"|".join(concepts),*keys[:2]))

    def resolve(self,subject):
        # Legacy briefs store the original short card ID alone.
        if subject in self.cards:
            keys=[k for k,r in self.entries.items() if r["card"]==subject]
            intent,concepts=_DEFAULT,[]
        else:
            parts=subject.split(":")
            if len(parts) not in (4,5) or parts[0]!="v1" or parts[1] not in (*_INTENTS,_DEFAULT):
                return
            intent,keys=parts[1],parts[3:]
            concepts=parts[2].split("|") if parts[2] else []
            if (len(concepts)>5 or not set(concepts).issubset(org_knowledge._CONCEPTS)
                    or not _SENSITIVE.isdisjoint(concepts)):
                return
        if 1<=len(keys)<=2 and all(k in self.entries for k in keys):
            return intent,concepts,[dict(self.entries[k],reference_id=i) for i,k in enumerate(keys,1)]
