"""Vercel Python entrypoint. Initialization is lazy and production-only."""
from studio.cloud import routes

app = routes()
