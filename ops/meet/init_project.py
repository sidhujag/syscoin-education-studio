"""Bind the isolated, local-only Attendee project to a host-generated token hash."""
import django
import os
import re
import sys

django.setup()
from django.db import transaction
from accounts.models import Organization
from bots.models import ApiKey, Project

digest = sys.stdin.readline(66).strip()
if not re.fullmatch(r"[0-9a-f]{64}", digest):
    raise SystemExit("Expected the host token digest.")
with transaction.atomic():
    org, _ = Organization.objects.get_or_create(
        name="Studio Meet", defaults={"is_webhooks_enabled": False, "is_managed_zoom_oauth_enabled": False})
    project, _ = Project.objects.get_or_create(organization=org, name="Studio Meet")
    if Project.objects.count() != 1 or ApiKey.objects.exclude(key_hash=digest).exists():
        raise SystemExit("The local participant project or key already exists. Check it manually.")
    key, _ = ApiKey.objects.get_or_create(project=project, name="Paired host", key_hash=digest)
    if key.disabled_at is not None:
        raise SystemExit("The participant project key was disabled.")
print("Local participant project ready.")
