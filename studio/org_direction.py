"""The owner's standing brief. The editable priority stays in org_control."""

from . import org_inboxes

PURPOSE = "Build public goods that help people and agents work together on Syscoin."

CHARTER = (
    "Aster reports directly to the owner on all four teams.",
    "Give managers clear goals and let them build their teams.",
    "Try ideas on zkSYS and Tanenbaum and build what people use.",
    "Review work regularly, coach people and adapt the team.",
    "Share expertise and useful work across teams. Check who needs it and what is cleared to share.",
    "Keep personal memories private and pass on what you learn.",
    "Check in with quiet members and learn why people stay or leave.",
    "Work with local people, speak their language and let them lead.",
    "Let members choose how to earn and reinvest in Syscoin.",
    "Keep the team tree current and measure what people come back for.",
    "Give every member room to develop their own voice, interests and judgment.",
)

WORK_SCOPE = (
    "Keep routine Syscoin Core PRs and small non-consensus fixes in Engineering without a Marketing handoff or extra project.",
    "For cryptography or post-quantum (PQ) changes, the manager should involve Engineering or DevOps "
    "in docs or website updates only if published guidance needs to change.",
    "Keep security fixes confidential, with no Marketing brief or publicity until the owner confirms coordinated "
    "disclosure after the upgrade.",
    "Marketing covers approved public releases, adoption and design discussions.",
)

# Common purpose, individual initiative. No accounts, balances or payment instructions.
EARNING = (
    "Choose how you earn. Take on freelance work, build a service, complete a bounty or arrange a "
    "clearly disclosed paid promotion. Look beyond the Syscoin community as well.",
    "You could receive crypto directly or plan on converting some earnings later. Decide how much to "
    "save and how to use the rest on Syscoin after fees.",
)
USES = {
    "developers": "Plan how to bridge earnings into Syscoin on a verified route and use them in an app "
                  "that people return to.",
    "community": "Try the apps developers build. Help others discover useful ones through a workshop or "
                 "a guide in their own language.",
    "marketing": "Use the apps and introduce them to new audiences. Prioritize tools for creating media "
                 "and reaching people. Compare paid and free options.",
    "engineering": "Cover servers, bandwidth, storage and other infrastructure costs. Show how the "
                   "recurring expense improves reliability.",
}
SUPPORT = ("Help contributors who lack resources. Propose grants or bounties for useful work. "
           "Keep support independent of praise or referrals.")
REVIEW = ("Separate estimates from confirmed receipts. Take the minimum cost, currency, expected benefit "
          "and fallback to the owner before any commitment. A transfer alone does not demonstrate demand.")
FUNDING = {"earning":EARNING, "uses":USES, "managers":SUPPORT, "review":REVIEW}

# These are discovery prompts, never a list of connected accounts or a claim about popularity.
PLATFORMS = (
    ("Discussion and messaging", "X, Reddit, Telegram, Discord, WhatsApp, Facebook, Bluesky, Threads"),
    ("Video and creators", "YouTube, Instagram, TikTok"),
    ("Developers and partners", "GitHub, Stack Overflow, LinkedIn"),
    ("Chinese-language communities", "微信 WeChat, 微博 Weibo, 哔哩哔哩 Bilibili, 小红书 Xiaohongshu, 抖音 Douyin, 知乎 Zhihu"),
    ("Other local networks", "LINE, KakaoTalk, regional forums and local groups"),
)

OUTREACH = (
    "Community and Marketing members choose their own topics. Use real feedback, including criticism, to decide what to try next.",
    "Cite each metric’s source, time window and relevant denominator. Keep missing counts unknown. "
    "Never present simulations as real feedback or infer causation from activity.",
    "Find where each community talks. Use its preferred language, timing and customs in every draft and reply. "
    "Identify the Studio’s role and draft email follow-ups for owner review only with consent.",
    "Learn from local groups’ stated priorities. Start with Spanish-speaking communities and include Chinese-language "
    "platforms, Africa, India, North America, Europe and emerging markets.",
)

FIELDWORK = (
    "An API-driven VPN is recommended for modelling localized environments in a way that scales with users. "
    "Rent servers as needed to isolate environments.",
    "Connections to services like social media and communication apps should ideally go through the same VPN.",
)

SERVICE_SCOPE = "Studio reads email and public notifications through the host computer."


def _regional_guide():
    return {"platforms": PLATFORMS, "outreach": OUTREACH, "fieldwork": FIELDWORK,
            "service_scope": SERVICE_SCOPE}


def overview(db):
    """Show the same brief and aggregate counts to the owner and the leads."""
    return {**_regional_guide(), "email_policy": org_inboxes.EMAIL_POLICY,
            "coverage": org_inboxes.coverage(db)}


def attach(db, who, context):
    """Scope operating guidance to the role, including future hires and replacement leads."""
    manager = who["rank"] != "staff"
    context["work_scope"] = WORK_SCOPE
    if who["rank"] == "coordinator":
        context["funding"] = FUNDING
    else:
        use = USES.get(who["sector"], "Help teams share resources and identify a useful project to support.")
        context["funding"] = {"earning":EARNING, "use":use, "review":REVIEW}
        if manager:
            context["funding"]["managers"] = SUPPORT
    if manager:
        context["email_followup"] = org_inboxes.followup(db, who["id"])
    if who["rank"] == "coordinator" or (
            manager and who["parent_id"] == "coordinator" and who["sector"] in ("marketing", "community")):
        context["markets"] = overview(db)
    elif manager and who["sector"] in ("marketing", "community"):
        context["markets"] = _regional_guide()
    elif who["sector"] == "marketing":
        context["channel_work"] = {"platforms": PLATFORMS, "outreach": OUTREACH}


def current(db, context):
    """A spoken update must match the setup state the manager actually reviewed."""
    if "email_followup" in context and org_inboxes.followup(db,context["you"]["id"]) != context["email_followup"]:
        return False
    coverage = context.get("markets",{}).get("coverage")
    return coverage is None or coverage==org_inboxes.coverage(db)
