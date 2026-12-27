"""Provider-free SQL/roster test fixtures, independent of retired hosted tests."""
from base64 import urlsafe_b64encode
ROOT = urlsafe_b64encode(b"w"*32).decode()
NOW = 1_800_000_000


def place(ref, manager="founder", sector="studio", rank="staff", role="Product researcher"):
    return dict(application=ref, manager=manager, sector=sector, rank=rank, role=role)


def defer(ref):
    return place(ref, "", "", "defer", "")


def current(packet):
    return {r["name"]:place(r["application"], role=r["role"], **r["assignment"])
            for r in packet["applications"] if r["current"]}



# Public synthetic reference example; no hosted lookup fixture import.
URL="https://docs.example.invalid/reference/example#parameters"
CARD=dict(title="Word counts",summary="Check the example with the documented arguments.",url=URL,
          example="client.example.create(mode='demo')")
