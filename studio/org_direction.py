"""Retained historical demo text, used only to recognize prior reader-exercise material.

Live direction comes from the workspace goal and current appointment brief.
"""

from . import org_inboxes, org_role_briefs

PURPOSE = "Build public goods that help people and agents work together on Syscoin."

HISTORICAL_GOAL = ("Help members earn through work they choose and put those earnings to use on Syscoin. "
               "Build apps people return to, keep services reliable and reach local communities by email and on "
               "social platforms in their own languages. Show who benefited and why.")

CHARTER = (
    "The coordinator reports to the owner and organizes the team around the current goal.",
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

# Retained sentences for detecting forwarded historic demo instructions.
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
    "Choose the tools and environments that fit your work.",
)

SERVICE_SCOPE = "Studio checks configured inboxes on the hosted worker."


def attach(db, who, context):
    """Attach current user-authored appointment context, not a canned charter."""
    context["role_brief"] = org_role_briefs.current(db, who["id"])
    if who["rank"] != "staff":
        context["email_followup"] = org_inboxes.followup(db, who["id"])


def current(db, context):
    """Recheck the appointment brief and the lead's own follow-ups."""
    if ("role_brief" in context and
            context["role_brief"] != org_role_briefs.current(db, context["you"]["id"])):
        return False
    return ("email_followup" not in context or
            org_inboxes.followup(db,context["you"]["id"])==context["email_followup"])
