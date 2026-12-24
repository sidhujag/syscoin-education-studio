"""One exact actor-local received speech observation, without a paid provider."""
import time
from studio import agent_live,agent_call_memory,agent_store,agent_observation_turn as attention,client_live

SPEECH="A private speech datum received after the preceding model step."

def received(agent):
    agent.memory(enabled=True)
    now=int(time.time())
    with agent.store(write=True) as db:
        seat=agent_live._seat(db,agent)
        record=dict(seat,channel="Studio call",ticket="deferred-private-source")
        sid="deferred-private-session"
        agent_live._install(db)
        db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",(record["ticket"],"deferred-private",agent_store.digest(record),
            agent_store.digest(seat),"approval","Studio call",client_live.MODEL,now+100,"open",agent_store.digest(sid)))
        agent_call_memory.begin_direct(db,record,sid)
        agent_call_memory.remember(db,record,sid,[dict(type="session.input_transcript.delta",event_id="part",
            start_ms=1,end_ms=2,delta=SPEECH)],now=now,keys=())
        agent_call_memory.end_direct(db,record,sid,closed=False)
        db.execute("UPDATE agent_live_calls SET state='ended' WHERE ticket=?",(record["ticket"],))
        item,=attention.observations(db,agent,["studio_calls"])
    return item["id"]
