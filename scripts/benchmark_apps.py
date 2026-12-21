"""Offline discovery comparison on synthetic public tool descriptions.

Run python -B -m scripts.benchmark_apps. Optionally pass --tokenizer with a
local copy of Studio's pinned MiniLM tokenizer.json. No downloads or models.
"""
import argparse
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import subprocess
import sys
from time import perf_counter

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# Provider, operation, display title, public description and independent query.
# Include an underspecified question and two identical names on different hosts.
_EXAMPLES = (
    ("Wren", "room_bookings", "Meeting room bookings", "List reservations by office.",
     "Which rooms have meetings booked?"),
    ("Seaport", "parcel_status", "Parcel status", "Read the latest delivery checkpoint.",
     "What is the condition of my parcel?"),
    ("Aspen", "invoice_cost", "Invoice cost", "Inspect charges for a bill.",
     "Find the price of this invoice."),
    ("Epoch", "sensor_summary", "Sensor summary", "Review measurements from weather stations.",
     "Get an overview of the sensors."),
    ("Shore", "reference", "Documentation index", "Search the manual for new developers.",
     "Where do I find developer docs?"),
    ("Elm", "release_identifiers", "Release identifiers", "List keys for published versions.",
     "What are the new release IDs?"),
    ("Valley", "city_fees", "City fees", "Retrieve municipal rates.",
     "¿Cuáles son las tarifas?"),
    ("Northwind", "reading", "Tide height", "Read water levels in the inlet.",
     "Find Northwind water levels."),
    ("Meridian", "reading", "Rainfall", "Report precipitation over the last hour.",
     "View precipitation from Meridian."),
    ("Rook", "space_open", "Room availability", "Find vacant spaces by date.",
     "Where can the group meet now?"),
)
_SIZES = (10, 1000, 10000)
_SCHEMA = dict(type="object", properties={"reference": {"type": "string"}},
               required=["reference"], additionalProperties=False)


def _row(provider, name, title, description):
    version = sha256(f"{provider}/{name}".encode()).hexdigest()
    return dict(app=provider.lower(), provider=provider, name=name, title=title,
                description=description, version=version)


def fixture(size):
    """Eligible rows only. A synthetic grant filter runs before either search."""
    targets = [_row(*case[:4]) for case in _EXAMPLES]
    hidden = [_row("Revoked", "embargoed", "Restricted options", "Hidden definition."),
              dict(targets[0], app="expired", provider="Expired")]
    directory = list(hidden)
    for i in range(size - len(targets)):
        word = ("room", "parcel", "invoice", "sensor", "developer", "release", "city", "tide", "rain")[i % 9]
        subject = ("history", "comments", "notes", "activity", "metadata")[i % 5]
        directory.append(_row(f"Region {i % 101}", f"{word}_{subject}_{i}",
                              f"{word.title()} {subject} {i}", f"Read the {word} archive in district {i}."))
    directory.extend(targets)
    permitted = [item for item in directory if item["app"] not in {"expired", "revoked"}]
    queries = {"exact": [], "paraphrase": []}
    for i, (item, case) in enumerate(zip(targets, _EXAMPLES, strict=True)):
        field = "title" if i % 2 or item["name"] == "reading" else "name"
        queries["exact"].append((item[field], item))
        queries["paraphrase"].append((case[4], item))
    return permitted, queries


def _baseline(items, rank):
    """Use Studio's unchanged personal discovery on a comparable typed menu.

    One synthetic string input/output type removes type filtering from this
    comparison. No personal memory, worker stores, inferred authority or calls.
    """
    cards = [dict(name=r["name"], id=r["version"], row=r, contract=dict(input="string", output="string"),
                  purpose=" ".join((r["title"], r["provider"], r["description"]))) for r in items]

    def search(query):
        goal = dict(phase="plan", tool="auto", objective=query, brief="")
        return [card["row"] for _, card in rank(cards, goal, value="")[:12]]

    return search


def _peak():
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == "darwin" else rss * 1024


def _ms(start):
    return round(1000 * (perf_counter() - start), 4)


def _distribution(times):
    times = sorted(times)
    return dict(samples=len(times), p50_ms=times[ceil(len(times) * .5) - 1],
                p95_ms=times[ceil(len(times) * .95) - 1])


def measure(method, size, rounds):
    """One fresh interpreter per method and size, outside the tokenizer process."""
    start = perf_counter()
    if method == "studio":
        from studio import agent_discovery
    else:
        from studio import app_discovery
    importing = _ms(start)
    modules = sum(name.startswith("studio.") for name in sys.modules)
    items, queries = fixture(size)
    load = perf_counter()
    if method == "studio":
        search = _baseline(items, agent_discovery.rank)
    else:
        def search(query):
            return app_discovery.search(items, query)["items"]
    prepare = _ms(load)
    before = _peak()
    report = {}
    leaked = 0
    for group, cases in queries.items():
        cold, warm, missed = [], [], []
        ranks = []
        for query, target in cases:
            if method == "apps":
                app_discovery._index.cache_clear()
                app_discovery._operation_terms.cache_clear()
            start = perf_counter()
            found = search(query)
            cold.append(_ms(start))
            leaked += sum(r["app"] in ("expired", "revoked") for r in found)
            rank = found.index(target) + 1 if target in found else 0
            ranks.append(rank)
            if rank != 1:
                missed.append(dict(query=query, expected=target["title"],
                                   first=found[0]["title"] if found else None, rank=rank or None))
        for _ in range(rounds):
            for i, (query, target) in enumerate(cases):
                start = perf_counter()
                found = search(query)
                warm.append(_ms(start))
                leaked += sum(r["app"] in ("expired", "revoked") for r in found)
                if (found.index(target) + 1 if target in found else 0) != ranks[i]:
                    raise AssertionError("Cold and warm results disagree.")
        report[group] = dict(queries=len(cases), first=ranks.count(1), top3=sum(0 < r <= 3 for r in ranks),
                             top12=sum(bool(r) for r in ranks), misses=missed,
                             cold=_distribution(cold), warm=_distribution(warm))
    collisions = search("reading")
    return dict(import_ms=importing, studio_imports=modules, prepare_ms=prepare, peak_before_search_bytes=before,
                peak_rss_bytes=_peak(), results=report, ineligible_returned=leaked,
                restricted_name_hits=len(search("embargoed")),
                providers_for_reading=[r["provider"] for r in collisions if r["name"] == "reading"])


def _tokenizer(path):
    if not path:
        return None, None
    from studio import org_multilingual
    from tokenizers import Tokenizer
    digest = sha256(path.read_bytes()).hexdigest()
    if digest != org_multilingual.ASSETS["tokenizer.json"]:
        raise ValueError("Supply the pinned multilingual MiniLM tokenizer.json.")
    tokenizer = Tokenizer.from_file(str(path))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer, dict(name=org_multilingual.MODEL, sha256=digest,
                           vocabulary=tokenizer.get_vocab_size(), special_tokens=False,
                           truncation=False, padding=False, unit="Sum of independently encoded JSON pages")


def payloads(size, tokenizer):
    """Size of all schemas vs first discovery page plus one selected schema."""
    from studio import app_discovery
    rows, queries = fixture(size)
    query, selected = queries["exact"][1]
    page = app_discovery.search(rows, query)
    if page["items"][0] != selected:
        raise AssertionError("Wrong version for exact lookup.")
    detail = dict(item=dict(selected, inputSchema=_SCHEMA))

    def measure_pages(pages):
        count = length = tokens = 0
        for data in pages:
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            count += 1
            length += len(text.encode())
            if tokenizer:
                tokens += len(tokenizer.encode(text, add_special_tokens=False).ids)
        return dict(responses=count, utf8_bytes=length, tokens=tokens if tokenizer else None)

    full = (dict(items=[dict(r, inputSchema=_SCHEMA) for r in rows[i:i+12]],
                 next=i+12 if i+12 < size else None) for i in range(0, size, 12))
    return dict(eager_all_schemas=measure_pages(full), first_search=measure_pages([page]),
                cold_search_and_describe=measure_pages([page, detail]),
                warm_known_version_describe=measure_pages([detail]))


def benchmark(rounds, tokenizer_path):
    tokenizer, model = _tokenizer(tokenizer_path)
    outputs = []
    for size in _SIZES:
        record = dict(permitted=size, filtered=2)
        for method in ("studio", "apps"):
            result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--measure", method,
                                     "--size", str(size), "--rounds", str(rounds)],
                                    capture_output=True, text=True, timeout=180, check=True)
            record[method] = json.loads(result.stdout)
        record["payloads"] = payloads(size, tokenizer)
        outputs.append(record)
    return dict(python=sys.version.split()[0], platform=sys.platform, tokenizer=model,
                scope="Synthetic authorized metadata only. No provider, model turn, server or network I/O.",
                baseline="Studio agent_discovery.rank with one synthetic string contract per row",
                timing="Nearest rank, cold text cache per query, then warm full rounds. No transport.",
                payload="Compact UTF-8 JSON pages of 12. Optional MiniLM token counts describe only these responses.",
                sizes=outputs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer", type=Path, help="Optional local Studio MiniLM tokenizer.json")
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 11))
    parser.add_argument("--measure", choices=("studio", "apps"), help=argparse.SUPPRESS)
    parser.add_argument("--size", type=int, choices=_SIZES, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.measure and options.size is None:
        parser.error("--measure requires --size")
    try:
        data = (measure(options.measure, options.size, options.rounds) if options.measure
                else benchmark(options.rounds, options.tokenizer))
    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))
    print(json.dumps(data, ensure_ascii=False, indent=2))
