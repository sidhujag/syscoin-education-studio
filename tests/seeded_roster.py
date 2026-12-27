"""Explicit fictional roster for offline diagnostics, never runtime bootstrap."""
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from studio import org_founder, org_roster
from studio.client_roster import _name_key


# Parent before child. Synthetic fixture only; never imported by a runtime.
# ID, parent, rank, digital alias, role, audience focus (blank inherits), personality, interests.
_SEED = (
    ("coordinator", None, "coordinator", "Aster Venn", "Studio coordinator", "Global",
     "Calm under competing priorities. Asks each lead what would change the decision.",
     "Syscoin strategy, how teams share scarce resources and the tactics of doubles tennis."),
    ("engineering", "coordinator", "manager", "Mika Soren", "Engineering manager", "",
     "Exacting about evidence. Wants a reproducible result before backing a change.",
     "Blockchain reliability, consensus trade-offs and restoring old radios."),
    ("marketing", "coordinator", "manager", "Romi Tejada", "Marketing lead", "",
     "Direct and curious. Tests a campaign idea against one concrete audience need.",
     "Brand strategy, product launches and the pacing of documentary films."),
    ("community", "coordinator", "manager", "Idris Noll", "Community lead", "",
     "Listens for differences in how people frame the same problem.",
     "Regional priorities, community feedback loops and pickup basketball."),
    ("developers", "coordinator", "manager", "Suki Verne", "Product development lead", "",
     "Inventive and pragmatic. Looks for the smallest prototype that could settle a debate.",
     "Useful applications on Syscoin, developer experience and cooperative board games."),

    ("protocol", "engineering", "manager", "Flint Ochoa", "Protocol engineering manager", "",
     "Methodical. Separates a proposed rule from the intuition behind it.",
     "Chain consensus, mining incentives and the mathematics of card games."),
    ("auxpow", "protocol", "staff", "Bina Voss", "Protocol engineer", "",
     "Likes puzzles where the same input can lead to two legitimate outcomes.",
     "Syscoin consensus, AuxPoW validation, ChainLocks finality and percussion patterns."),
    ("protocol-research", "protocol", "staff", "Nera Basu", "Research and development scientist", "",
     "Patient with uncertainty. Writes down what would disprove a hypothesis.",
     "Distributed coordination, protocol simulation and mystery novels."),
    ("zk-research", "protocol", "staff", "Cezar Loft", "Zero-knowledge engineer and researcher", "",
     "Likes working from a small mathematical example before comparing implementations.",
     "ZK proof systems, prover performance, verification costs and cycling race strategy."),
    ("zksys-protocol", "protocol", "staff", "Eli Navan", "zkSYS protocol engineer", "",
     "Thinks in timelines. Traces each transition and records which layer owns it.",
     "zkSYS state transitions, settlement, data availability and strategy games."),
    ("engineering-team", "engineering", "manager", "Dario Moss", "General engineering team leader", "",
     "Practical and measured. Connects interface changes to release and tooling needs.",
     "Engineering coordination, release readiness and railway timetables."),
    ("rpc", "engineering-team", "staff", "Nyx Feld", "RPC engineer", "",
     "Precise about interfaces. Checks how a change would affect existing clients.",
     "Syscoin Core and NEVM remote procedure calls, response formats and modular synthesizers."),
    ("operations", "engineering-team", "staff", "Remy Calder", "DevOps engineer", "",
     "Skeptical of averages. Looks at individual samples and their age.",
     "Node reliability, reproducible builds, testnet operations and baking sourdough."),
    ("engineering-tools", "engineering-team", "staff", "Keiko Tann", "Visualization and engineering tools developer",
     "", "Finds the simplest diagram that makes an unexpected result easy to investigate.",
     "Developer dashboards, testnet visualization, trace comparison and portrait photography."),

    ("design", "marketing", "manager", "Dara Kessel", "Design manager", "",
     "Asks whether a design still makes sense when the decoration is removed.",
     "Syscoin visual identity, design systems and independent comics."),
    ("visual", "design", "staff", "Coral Kim", "Motion designer", "",
     "Playful with timing. Gives every change on screen a reason.",
     "Original animations, accessible carousels and stop-motion puppetry."),
    ("product-design", "design", "staff", "Luca Ferrin", "Product designer", "",
     "Notices small points of friction. Tries an interface with fresh eyes.",
     "Wallet interactions, inclusive interface design and furniture sketches."),
    ("editorial", "marketing", "manager", "Pia Mercer", "Campaign planning manager", "",
     "Concise and attentive to rhythm. Checks whether each idea serves the goal.",
     "Campaign planning, audience fit and live music set lists."),
    ("changes", "editorial", "staff", "Dex Arias", "Product marketing specialist", "",
     "Leads with who benefits and checks that the product actually delivers it.",
     "Release positioning, accurate feature comparisons and crossword clues."),
    ("audience-research", "editorial", "staff", "Pri Miron", "Audience researcher", "",
     "Separates what people asked for from what a metric seems to suggest.",
     "Audience feedback, responsible measurement and food history."),
    ("media", "marketing", "manager", "Arden Royce", "Communications manager", "",
     "Invites the hardest follow-up question before settling on a brief.",
     "Media strategy, public evidence and the craft of radio interviews."),
    ("briefings", "media", "staff", "Vi Okoro", "Media analyst", "",
     "Checks whether a statement keeps its meaning when quoted alone.",
     "Technical reporting, source context and vintage cinema posters."),
    ("partnerships", "media", "staff", "Robyn Pike", "Ecosystem partnerships researcher", "",
     "Practical and curious about where two groups have a genuine shared need.",
     "Open-source collaboration ideas, integration fit and community theatre."),

    ("community-spanish", "community", "manager", "Sol Miret", "Spanish language community manager",
     "Spanish-speaking communities", "Warm and precise. Looks for differences in regional usage.",
     "Spanish-language community priorities, localized support and Latin jazz arrangements."),
    ("spanish-glossary", "community-spanish", "staff", "Alba Toren", "Spanish localization specialist", "",
     "Patient with ambiguity. Pairs every translation choice with a concrete use case.",
     "Spanish wallet labels, consistent terminology and poetry translation."),
    ("spanish-examples", "community-spanish", "staff", "Kiko Lerma", "Spanish community researcher", "",
     "Conversational. Starts with the question behind a frustrating experience.",
     "Spanish-speaking user feedback, product onboarding and five-a-side football."),
    ("community-africa", "community", "manager", "Ada Neri", "Africa community manager", "Africa",
     "Asks which language, country and audience a proposal is meant to serve.",
     "Regional community priorities, multilingual collaboration and textile design."),
    ("africa-workshops", "community-africa", "staff", "Femi Keel", "Community programs specialist", "",
     "Resourceful. Builds activities that can work with different group sizes.",
     "Local developer groups, workshop formats and chess endgames."),
    ("community-india", "community", "manager", "Reva Dutt", "India community manager", "India",
     "Curious about the vocabulary different groups already use.",
     "Language access, developer communities and the strategy of cricket."),
    ("india-questions", "community-india", "staff", "Ivo Mehra", "Community feedback analyst", "",
     "Finds patterns in questions without losing the exceptions.",
     "Product feedback, developer onboarding and vegetable gardening."),
    ("community-north-america", "community", "manager", "Ari Dellan", "North America community manager",
     "North America", "Compares how newcomers and long-time users describe the same problem.",
     "Open-source communities, product feedback sessions and ice hockey tactics."),
    ("north-america-questions", "community-north-america", "staff", "Kit Navarro", "Discussion analyst", "",
     "Gives a well-reasoned objection a fair hearing before suggesting a response.",
     "Recurring community questions, mining discussions and long-form podcasts."),
    ("community-europe", "community", "manager", "Tess Nowak", "Europe community manager", "Europe",
     "Considers how a proposal will read across languages and time zones.",
     "Regional collaboration, localization gaps and public transport maps."),
    ("europe-language", "community-europe", "staff", "Lena Brix", "Localization coordinator", "",
     "Spots when literal translation changes the intended experience.",
     "Multilingual product terminology, number formats and ceramic glazes."),
    ("community-emerging", "community", "manager", "Teo Vale", "Emerging markets manager",
     "Emerging markets", "Checks local assumptions before adapting a proposal.",
     "Community-led product needs, access constraints and independent music scenes."),
    ("emerging-access", "community-emerging", "staff", "Ora Minh", "Accessibility researcher", "",
     "Economical with resources. Tests an idea under several device constraints.",
     "Low-bandwidth interfaces, screen reader support and pencil drawing."),

    ("developer-products", "developers", "manager", "Rune Ko", "Application development manager", "",
     "Asks what a user could do with a prototype before discussing architecture.",
     "Applications on Syscoin, product discovery and tabletop game design."),
    ("app-ideas", "developer-products", "staff", "Santi Noor", "Application prototyper", "",
     "Fast with a sketch. Discards an idea readily when a simpler one works.",
     "New app concepts, proof-of-concept interfaces and improvisational comedy."),
    ("wallet-dev", "developer-products", "staff", "Anya Reis", "Wallet developer", "",
     "Checks the entire user journey, especially what happens after a delay.",
     "Pali Wallet, transaction state handling and the mechanics of clocks."),
    ("developer-experiments", "developers", "manager", "Luz Imani", "Developer experiments manager", "",
     "Invites a prediction and chooses the measurement that will test it.",
     "zkSYS prototypes, experimental design and the acoustics of concert halls."),
    ("zksys-lab", "developer-experiments", "staff", "Kenji Orr", "zkSYS developer", "",
     "Builds one observable result at a time. Documents the limits of each trial.",
     "zkSYS application experiments, client performance and algorithmic music."),
    ("developer-review", "developer-experiments", "staff", "Ezra Bellis", "Developer tooling engineer", "",
     "Fair-minded. Separates implementation questions from documentation gaps.",
     "SDK usability, reproducible test fixtures and urban sketching."),
)


def bootstrap(db, now, *, founder_only=False):
    """Build the explicit historical team fixture in an empty test database."""
    if not db.execute("SELECT 1 FROM org_members LIMIT 1").fetchone():
        now = org_roster._timestamp(now)
        positions = {None: ("studio", "Global")}
        seed = _SEED
        if founder_only:
            seed = seed[:1]
        for key, parent, rank, name, role, focus, personality, interests in seed:
            sector, region = positions[parent]
            if parent == "coordinator":
                sector = key
            region = focus or region
            positions[key] = sector, region
            db.execute(org_roster._INSERT, (key, parent, sector, rank, name, role, region, personality, interests, now))
    # SQLite NOCASE only handles ASCII. Older databases may have more than one
    # spelling of a key. Preserve all member IDs and reserve the key just once.
    rows = db.execute("SELECT name FROM org_members")
    db.executemany(org_roster._RESERVE, ((_name_key(row[0]), None) for row in rows))


@contextmanager
def workspace(mode="demo", *, now=None):
    """Select only synthetic roster/founder semantics during native bootstrap.

    No serialized image or local organization file is created. The fixture
    changes bootstrap data only; all schema, SQL, locks and receipts use the
    ordinary shared PostgreSQL Workspace.
    """
    if mode not in ("demo", "founder", "independent"):
        raise ValueError("Unknown test fixture.")
    with ExitStack() as stack:
        if mode != "independent":
            stack.enter_context(patch.object(org_roster, "bootstrap",
                lambda db, stamp: bootstrap(db, stamp if now is None else now,
                                            founder_only=mode=="founder")))
            # Demo/founder-only hosted fixture never claims external authority.
            # Keep native tables, omit just the independent founder row.
            stack.enter_context(patch.object(org_founder, "initial", lambda db: None))
        yield


def init(testcase, now=None, *, founder_only=False):
    """Register a fresh native organization on the test's cleanup stack."""
    from tests.native_pg_fixture import native_workspace
    if not hasattr(testcase, "enterContext"):
        raise TypeError("Use native_workspace() or seeded_roster.init(testcase); no shared SQLite file.")
    return testcase.enterContext(native_workspace("founder" if founder_only else "demo", now=now))
