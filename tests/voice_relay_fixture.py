"""Canonical signed TURN fixture for cloud audio tests; no provider or network."""
import time
from studio import cloud_ice, client_live, client_turn
from tests.test_client_turn import RAW, DATA

RELAY=dict(DATA,secret="a"*64)


def audio_sdp(*,answer=False,screen=False):
    raw=RAW.replace("a=mid:0","a=sendrecv\r\na=mid:0")
    if screen:
        raw=raw.replace("a=recvonly","a=recvonly" if answer else "a=sendonly")
    else:
        a=raw.index("m=video ")
        b=raw.index("m=application ")
        raw=(raw[:a]+raw[b:]).replace("BUNDLE 0 1 2","BUNDLE 0 2")
    if answer:
        raw=raw.replace("50000 typ relay","50001 typ relay")
    return client_turn.sanitize(raw,client_turn.Relay.read(DATA),video=screen)[0]


def prepare(service,ticket,member,*,auth=None,screen=False,confirm=True):
    auth=auth or dict(session_end=int(time.time())+client_live.LENGTH+30,session_scope="b"*64)
    prep=cloud_ice.prepare(service,dict(action="prepare",member=member,ticket=ticket),**auth)
    data=dict(action="start",member=member,ticket=ticket,sdp=audio_sdp(screen=screen),relay=prep["proof"],confirm=confirm)
    if screen:
        data["screen"]=True
    return data,auth,prep
