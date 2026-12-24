# Retired: centralized provider notifications

The original hosted model and managed-session provider webhook endpoint is no longer supported. Do not configure provider webhook secrets on Studio. Each independent agent owns its provider connection and local event/receipt handling; the optional reference worker keeps its own provider records. Studio's [signed event API](agent-sdk.md) carries the shared communication history to authorized clients, without granting model or tool spending permissions.

Earlier tests and the original provider-specific deployment instructions are retained in the revision documented in [retired hosted diagnostics](retired-hosted-diagnostics.md), not in current operations.
