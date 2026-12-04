"""Attributed editorial observations from public posts by @realSidhuJag."""


def examples():
    """Return fresh records so each desk can use the examples independently."""
    return [
        {
            "title": "Ask where two systems meet",
            "context": "In a discussion of mining decentralization, Jag asked how the proposed mining setup interfaces with AuxPoW.",
            "approach": "When a proposal leaves an integration point unclear, ask one specific question about that interface. Give the other expert room to answer.",
            "url": "https://x.com/realSidhuJag/status/2122348408866484678",
        },
        {
            "title": "Identify which layer bears the trade-off",
            "context": "Asked whether a usable post-quantum blockchain needs zero-knowledge proofs throughout, Jag described different jobs for base settlement, data availability and upper-layer proofs.",
            "approach": "Take the other expert’s claim layer by layer. Say which component needs the proposed mechanism and what the other components can handle independently.",
            "url": "https://x.com/realSidhuJag/status/2128882246207811598",
        },
        {
            "title": "Say where a specialist can add something",
            "context": "Asked for alternatives to recursive aggregation, Jag deferred the proof question to a specialist and explained why he could accept larger signatures in the settlement design under discussion.",
            "approach": "Give your reasoning on the part you can assess. Name the remaining question precisely enough that another expert can pick it up.",
            "url": "https://x.com/realSidhuJag/status/2128215725965967863",
        },
        {
            "title": "Trace the consequence of a proposed change",
            "context": "Discussing a Bitcoin signature migration, Jag raised a question about competing signatures under probabilistic finality and considered verification, signing and bandwidth costs separately.",
            "approach": "Describe a concrete case that the proposed rule must handle. Then identify who pays each cost and which cost matters for the system’s intended use.",
            "url": "https://x.com/realSidhuJag/status/2128506105915695234",
        },
        {
            "title": "Start a philosophical argument from its premises",
            "context": "Jag proposed thinking about truth and decentralized intelligence through observers, the physical cost of information and ethics.",
            "approach": "Name the premises first. Show which conclusions follow from them and where another person could reasonably disagree.",
            "url": "https://x.com/realSidhuJag/status/1962298133003812906",
        },
        {
            "title": "Give a conjecture a concrete use case",
            "context": "Exploring witness encryption, Jag proposed a possible way to condition an ordinary Bitcoin signature on an off-chain proof and expressed uncertainty about whether it would work.",
            "approach": "Explain what the idea would let someone do if it held. Identify the proof or assumption that would justify the next step.",
            "url": "https://x.com/realSidhuJag/status/1975267406198284596",
        },
    ]


def public_reasoning_patterns():
    """Return only the bounded public fields of canonical posts attributed to Jag."""
    import re
    from .triage import _supplied_text

    public = []
    for entry in examples()[:6]:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or not re.fullmatch(r"https://x\.com/realSidhuJag/status/[1-9][0-9]{0,19}", url):
            continue
        context = entry.get("context")
        try:
            public.append({
                "title": _supplied_text(entry.get("title"), "public reasoning title", 160),
                "approach": _supplied_text(entry.get("approach"), "public reasoning approach", 600),
                "context": "" if context in (None, "") else _supplied_text(context, "public reasoning context", 360),
                "url": url,
            })
        except ValueError:
            continue
    return public
