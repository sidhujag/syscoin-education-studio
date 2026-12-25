"""Shared language helpers for local memories and signed conversation recall."""
import re
import unicodedata


# Match multiword aliases before individual words in the same position.
_CONCEPTS = {
    "Syscoin": ("sys", "sys coin"),
    "Syscoin Core": ("syscoind",),
    "Bitcoin": ("btc",),
    "Ethereum": ("eth",),
    "merge mining": ("auxpow", "aux pow", "merged mining", "merge mined", "merged mined",
                     "auxiliary proof of work", "mineria combinada", "mineria fusionada",
                     "minado combinado", "mineria conjunta", "prueba de trabajo auxiliar"),
    "mining": ("miner", "miners", "mineria", "minado", "mineros", "minero"),
    "proof of work": ("pow", "prueba de trabajo"),
    "ChainLocks": ("chainlock", "chain locks", "chain lock", "bloqueos de cadena", "bloqueo de cadena"),
    "finality": ("finalization", "finalidad", "finalizacion", "irreversibilidad"),
    "masternode": ("masternodes", "master node", "nodo maestro", "nodos maestros"),
    "quorum": ("quorums", "llmq", "llmqs", "long living masternode quorum"),
    "data availability": ("poda", "da", "proof of data availability", "disponibilidad de datos",
                          "prueba de disponibilidad de datos"),
    "zkSYS": ("zk sys",),
    "NEVM": ("network enhanced virtual machine",),
    "EVM": ("ethereum virtual machine", "maquina virtual de ethereum"),
    "rollup": ("rollups", "roll up"),
    "zero knowledge": ("zk", "zkp", "conocimiento cero"),
    "settlement": ("settle", "liquidacion"),
    "consensus": ("consenso",),
    "protocol": ("protocols", "protocolo", "protocolos"),
    "smart contract": ("smart contracts", "contrato inteligente", "contratos inteligentes"),
    "UTXO": ("utxos", "unspent transaction output", "salida de transaccion no gastada"),
    "sequencer": ("sequencing", "secuenciador", "secuenciadores"),
    "bridge": ("bridges", "bridging", "puente", "puentes"),
    "withdrawal": ("withdraw", "withdrawals", "retirar", "retiro", "retiros"),
    "deposit": ("deposits", "depositar", "deposito", "depositos"),
    "Pali": ("paliwallet",),
    "wallet": ("wallets", "monedero", "monederos", "cartera", "carteras", "billetera", "billeteras"),
    "recovery": ("recover", "restore", "restauracion", "recuperacion", "recuperar"),
    "seed phrase": ("recovery phrase", "mnemonic", "frase semilla", "frase de recuperacion"),
    "Blockbook": ("block book",),
    "Tanenbaum": (),
    "testnet": ("test net", "test network", "red de pruebas"),
    "mainnet": ("main net", "red principal"),
    "transaction": ("transactions", "tx", "txs", "transaccion", "transacciones"),
    "fee": ("fees", "comision", "comisiones", "tarifa", "tarifas"),
    "block": ("blocks", "bloque", "bloques"),
    "node": ("nodes", "nodo", "nodos"),
    "RPC": ("json rpc", "remote procedure call", "remote procedure calls", "llamada a procedimiento remoto"),
    "security": ("seguridad",),
    "documentation": ("docs", "documentacion"),
    "release": ("releases", "lanzamiento", "lanzamientos", "versiones"),
    "upgrade": ("upgrades", "update", "updates", "actualizacion", "actualizaciones"),
    "developer": ("developers", "desarrollador", "desarrolladores"),
    "engineering": ("ingenieria",),
    "marketing": ("mercadotecnia", "mercadeo"),
    "social media": ("social networks", "redes sociales"),
    "audience": ("audiences", "audiencia", "audiencias"),
    "community": ("comunidad", "comunidades", "communities"),
    "campaign": ("campaigns", "campana", "campanas"),
    "tutorial": ("tutorials", "guide", "guides", "guia", "guias", "tutoriales"),
    "roadmap": ("hoja de ruta",),
    "governance": ("gobernanza",),
}
_RELATED = {
    "merge mining": ("proof of work", "mining"), "ChainLocks": ("finality",),
    "Pali": ("wallet",), "Tanenbaum": ("testnet",), "zkSYS": ("rollup",),
    "seed phrase": ("recovery",), "NEVM": ("EVM",),
}
_STOP = set("""
    a an and are as at be by can could do does for from has have how i in is it me of on or our
    please show tell that the their this to us was we what when where which who why will with you
    al como con cual cuales cuando de del donde el en es esta estas esto la las lo los me o para
    por que se sobre son su sus un una y http https www com org
""".split())


def _normalized(text):
    normalized = unicodedata.normalize("NFKD", text.casefold())
    if not normalized.isascii():
        normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return normalized


def _words(text):
    return re.findall(r"[^\W_]+", _normalized(text))


_ALIASES = {tuple(_words(alias)): concept for concept, aliases in _CONCEPTS.items()
            for alias in (concept, *aliases)}
# Derive the possible lengths from the same aliases. Ordinary words need no
# longest-phrase scan; overlapping aliases still match longest first.
_ALIAS_LENGTHS = {}
for _phrase in _ALIASES:
    _ALIAS_LENGTHS.setdefault(_phrase[0], set()).add(len(_phrase))
_ALIAS_LENGTHS = {word:tuple(sorted(lengths, reverse=True)) for word,lengths in _ALIAS_LENGTHS.items()}


def _phrases(text):
    """Keep the original words alongside each concept, including short qualifiers."""
    words = _words(text)
    i = 0
    while i < len(words):
        for length in _ALIAS_LENGTHS.get(words[i], ()):
            if length <= len(words)-i and (phrase := tuple(words[i:i+length])) in _ALIASES:
                yield phrase, _ALIASES[phrase]
                i += length
                break
        else:
            yield (words[i],), words[i]
            i += 1


def _terms(text, *, index=False, subphrases=False):
    for phrase, concept in _phrases(text):
        length = len(phrase)
        if length == 1 and phrase not in _ALIASES and (concept in _STOP or len(concept) > 64):
            continue
        yield concept
        if index and length > 1:
            for word in phrase:
                if word not in _STOP:
                    yield _ALIASES.get((word,), word)
            # Personal recall also indexes shorter concepts occurring
            # contiguously in this alias, in any supported language.
            if subphrases:
                for size in range(2, length):
                    for start in range(length-size+1):
                        if term := _ALIASES.get(phrase[start:start+size]):
                            yield term


_JOIN = re.compile(r"\b(?:correction[.!]|correcci[oó]n[.!]|(?:mr|mrs|ms|dr|prof|sr|sra|dra|e\.g|i\.e)\.)$",re.I)
_DATE_UNIT = re.compile(r"\b(?:jan|ene|feb|mar|apr|abr|may|jun|jul|aug|ago|sep|sept|oct|nov|dec|dic|"
                        r"approx|aprox|no|n[uú]m)\.$",re.I)
_MERIDIEM = re.compile(r"\b[ap]\.\s*m\.$",re.I)


def _sentences(text):
    """Yield original spans, keeping abbreviations with their values or zones."""
    start=0
    for split in re.finditer(r"(?<=[.!?])\s+",text):
        span=text[start:split.start()]
        tail=text[split.end():]
        if (_JOIN.search(span)
                or (_DATE_UNIT.search(span) and re.match(r"(?:de\b|[+−-]?\d)",tail,re.I))
                or (re.search(r"\b[ap]\.$",span,re.I) and re.match(r"m\.",tail,re.I))
                or (_MERIDIEM.search(span) and re.match(r"(?:[A-Z]{2,5}\b|[a-z])",tail))):
            continue
        yield span
        start=split.end()
    yield text[start:]
