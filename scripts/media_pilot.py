"""Produce a captioned wrong-network lesson from a real reviewed Studio work revision. Offline only."""
import argparse
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from time import monotonic
from types import SimpleNamespace

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from studio import (organization,org_delivery,org_projects,org_public_media,org_store as store,
                    org_storyboard,org_work)
from scripts.media_guidance import campaign

OBJECTIVE="Increase the number of developers who successfully build and return to a zkSYS sample."
NOW=1_800_000_000
SOURCE="https://docs.syscoin.org/docs/intro/status"
ANSWER=("Select zkSYS Genesis testnet, chain ID 57057. If you see 5700, your sample is pointing "
        "to Tanenbaum NEVM. Change the selected network and check the ID before trying the build again.")
CAPTIONS=[
    ("studio","Building the zkSYS sample? First check the network your sample selected.",
     "¿Vas a compilar el ejemplo de zkSYS? Primero revisa la red seleccionada."),
    ("conversation","Chain ID 5700 means Tanenbaum NEVM. Pause here if you see it.",
     "El ID de cadena 5700 corresponde a Tanenbaum NEVM. Si lo ves, detente."),
    ("workshop","Select zkSYS Genesis testnet. Check that the chain ID now reads 57057.",
     "Elige la red de pruebas zkSYS Genesis. Comprueba que el ID de cadena sea 57057."),
    ("outdoors","Build the sample and save the result. Tomorrow, try a different input.",
     "Compila el ejemplo y guarda el resultado. Mañana prueba con otra entrada."),
]


def workspace(path):
    store.init(path,NOW)
    def offline(*args,**kwargs):
        raise AssertionError("This demonstration makes no inference requests.")
    swarm=SimpleNamespace(db_path=path,model_provider="api",org_api_model="offline-fixture",
                          org_api_request=offline,org_parallelism=1,org_deployment="offline-demo")
    with store.database(path) as db:
        version=store.settings(db)["version"]
    organization.act(swarm,dict(action="start",version=version,request_id="pilot",
                      goal=OBJECTIVE,budget=24),now=NOW)
    return swarm


def storyboard(swarm,focus="network"):
    """Scripted creator and independent decisions, real pins, rights checks and packet generation."""
    evidence=campaign()
    captions=CAPTIONS.copy()
    if focus=="wrong_chain":
        captions[0]=("studio","Seeing 5700? Check the zkSYS sample's network before building.",
                     "¿Ves 5700? Comprueba la red antes de compilar el ejemplo de zkSYS.")
    if focus=="hex_input":
        value=evidence["hexadecimal"]
        captions[0]=("studio",f"Your RPC returned {value}? Convert from hexadecimal. It means 57057.",
                     f"¿Tu RPC devolvió {value}? Convierte de hexadecimal a decimal. Es 57057.")
    story=dict(language="en",rights="original",subtitles={"es":[es for _,_,es in captions]},
        frames=[dict(scene=scene,caption=en,stage="testnet",source=1) for scene,en,_ in captions])
    spec=dict(kind="storyboard",title="Check the zkSYS testnet before building",revision_of=0,
              body="Catch a mismatched test network before running the sample.",code="",
              fixture=json.dumps(story,ensure_ascii=False))
    with store.database(swarm.db_path,write=True) as db:
        aster=store.member(db,"coordinator")
        creator=store.member(db,"marketing")
        project=org_projects.apply(db,aster,NOW+1,dict(action="create",id=0,title=spec["title"],
            body=spec["body"],lead_id="marketing",status="active"))
        work=org_work.save(db,NOW+2,creator,org_work.prepare(spec,{}),
                          [dict(title="Syscoin network status",url=SOURCE)])
        update=dict(action="update",id=project,title="",status="",lead_id="",body="Check both caption tracks.")
        org_projects.apply(db,creator,NOW+3,update,work)
        seen=org_delivery._item(db,"coordinator",work)
        org_projects.apply(db,aster,NOW+4,dict(update,status="done",body="Both network IDs match the cited table."),
                           context={"my_work":{"inspect":seen},"projects":[{"id":project}]})
        info=org_storyboard.details(db,NOW+4,project,work)["media"]
    # Testnet claims retain their owner gate. Nothing here changes permissions on an existing workspace.
    org_storyboard.action(swarm,dict(action="approve",project_id=project,work_id=work,pin=info["pin"],
        review_id=info["review_id"],rights=True,claims=True),NOW+5)
    with store.database(swarm.db_path) as db:
        return org_public_media._render(db,NOW+6,"marketing",project,work,"en")


def encode(packet,folder):
    """Use the repo's actual WebCodecs implementation. Keep the SVG and subtitle track on failure."""
    for kind in ("svg","vtt"):
        (folder/("lesson."+kind)).write_text(packet[kind],encoding="utf-8")
    story=folder/"lesson.json"
    story.write_text(json.dumps(packet,ensure_ascii=False,indent=2),encoding="utf-8")
    js=Path(__file__).with_name("encode_story.cjs")
    node=shutil.which("node")
    if not node:
        return None,"Install Node and playwright-core and set CHROME_PATH to enable WebM encoding."
    env={k:os.environ[k] for k in ("HOME","TMPDIR","PATH","LANG","CHROME_PATH","NODE_PATH") if k in os.environ}
    try:
        proc=subprocess.run([node,str(js),str(story),str(folder/"lesson.webm")],capture_output=True,
                            text=True,timeout=90,env=env)
    except (OSError,subprocess.TimeoutExpired):
        return None,"Check the offline Chromium installation and rerun the local export."
    if proc.returncode:
        return None,"The offline WebM encoder failed. Check Chromium, WebCodecs and playwright-core."
    return json.loads(proc.stdout),""


def _allow(channel,now):
    """Scripted owner decisions, deliberately limited to this newly created folder."""
    from studio import org_distribution,org_grants,project_channels
    if type(channel.driver) is not project_channels.Folder:
        raise ValueError("The offline pilot cannot authorize a remote connection.")
    binding=channel.request("marketing")
    channel.approve_account(custodian="Synthetic project desk",policy_confirmed=True,
        modes=["media","text","reply","correct"],responder="community",fee_micros=0)
    with store.database(channel.swarm.db_path,write=True) as db:
        targets=[item for item,revision in org_distribution.targets(db,now) if revision==binding]
        for target in targets:
            org_grants.manage(db,now,dict(action="grant",operation=target["action"],target=target["target"],
                actor=target["operator"],team=False,day_limit=8 if target["action"]=="social_read" else 1,
                expires_at=now+store.DAY,max_micros=0,limit_micros=0,evidence="Exact reviewed project revision.",
                remedy="Stop and inspect any uncertain delivery before a correction.",confirm=True),targets)
    return len(targets)


def _portable(swarm,folder,channel,key,body,now):
    """Select the approved guide locally. Reopen before synchronizing the one selected result."""
    from studio import org_distribution
    from studio.agent import Agent
    from studio.agent_connector import Studio
    author=Agent.create(folder/"marketing.db","Marketing",actor="marketing")
    service=Studio(swarm.db_path,"marketing",transport=org_distribution.Publication(channel,key),clock=lambda:now)
    service.authorize(author,kinds=["publication"],expires=now+3600)
    author.connect(service)
    author.disconnect()
    goal=author.goal(OBJECTIVE,text=body)
    result=author.run(goal=goal,route="local:extractive")
    if result.get("text")!=body:
        raise ValueError("An edited or incomplete selection needs a new review.")
    operation=author.share("publication",goal)
    sent=Agent(author.path).connect(service)
    if len(sent)!=1 or sent[0]["operation"]!=operation or sent[0]["state"]!="accepted":
        raise ValueError("Check the connector's existing approval and receipt before proceeding.")
    return dict(inference=result["receipt"],publication=sent[0],reopened=True)


def _feed(swarm,folder,binding,video,focus="network"):
    from studio import org_distribution,project_channels
    feed=folder/"feed"
    feed.mkdir()
    at=NOW+10
    def reopen():
        return org_distribution.Channel(swarm,project_channels.Folder(feed,"42","SyscoinGuide"),clock=lambda:at)
    channel=reopen()
    grants=_allow(channel,at)
    channel.provision()
    receipts=[]
    def publish(author,mode,text,**extra):
        nonlocal at
        at+=1
        key=channel.draft(author,mode,text,**extra)
        review=channel.proposal(key,"coordinator")
        if mode=="reply":
            if not all(n in review["facts"]["facts"] and n in review["text"] for n in ("5700","57057")):
                raise ValueError("The independent check requires both chain IDs.")
            (folder/"answer.txt").write_text(review["text"]+"\n",encoding="utf-8")
        if mode=="media" and review["sha256"]!=sha256(video).hexdigest():
            raise ValueError("The reviewed bytes changed.")
        channel.review(key,"coordinator",review["digest"],approved=True)
        transfer=None
        if mode=="text" and find_spec("studio.agent_connector"):
            transfer=_portable(swarm,folder,channel,key,review["body"],at)
            status=channel.status(key)["state"]
        else:
            status=channel.deliver(key,video=extra.get("video"))
        if status!="accepted":
            raise ValueError("The approved delivery failed.")
        # Reopen across the write receipt boundary. No second submission.
        at+=1
        worker=reopen()
        if worker.deliver(key)!="accepted":
            raise ValueError("The previous submission was not recovered.")
        worker.observe(key)
        receipts.append(dict(worker.status(key),mode=mode,author=author,reviewer="coordinator",
                             approved_sha256=review["digest"],accepted=True,connector=transfer))
        return key

    copy={"network":"Choose the network specified in the zkSYS sample before a build.",
          "wrong_chain":"Select zkSYS Genesis chain ID 57057 for the sample build.",
          "hex_input":"Convert a hexadecimal chain ID to decimal before checking the zkSYS sample."}
    guide=publish("marketing","text",copy[focus])
    if video:
        publish("marketing","media","Check the chain in the sample before its first build.",story=binding,video=video)
    (feed/"question-701.json").write_text(json.dumps(dict(author="87",public=True,allow_reply=True,
        text="@SyscoinGuide My sample shows 5700. Which chain should I select for zkSYS Genesis?")))
    proof=channel.inspect_question("701")
    channel.consent("701",proof,allowed=True)
    answer=ANSWER
    if focus=="hex_input":
        answer+=" Convert a hexadecimal chain ID to decimal before comparing."
    publish("community","reply",answer,parent="701")
    publish("marketing","correct","Clarification for the sample guide. Check the configured RPC chain ID "
            "as well as the displayed network name. Genesis uses 57057.",prior=guide)
    with store.database(swarm.db_path) as db:
        claims=[dict(r) for r in db.execute("""SELECT id,action,actor,outcome,spent_micros
                                               FROM org_grant_claims ORDER BY id""")]
    return receipts,claims,grants


def run(directory,*,hint=None):
    """Return a portable pilot summary and leave all evidence in a new synthetic workspace."""
    started=monotonic()
    root=Path(directory).resolve()
    root.mkdir(parents=True,exist_ok=True)
    folder=Path(mkdtemp(prefix="media-",dir=root))
    try:
        evidence=campaign(hint)
    except ValueError as exc:
        decision=folder/"decision.json"
        summary=dict(state="declined",cost_micros=0,human_interventions=0,
                     elapsed_ms=round((monotonic()-started)*1000),artifact=str(decision),
                     results=dict(objective=OBJECTIVE,manual_step=str(exc),receipts=[],reach=None,
                                  developer_outcomes=None))
        decision.write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
        return summary
    swarm=workspace(folder/"studio.db")
    binding,frames,packet=storyboard(swarm,evidence["focus"])
    with store.database(swarm.db_path) as db:
        spanish=org_public_media._render(db,NOW+7,"marketing",binding["project_id"],binding["work_id"],"es")[2]
    (folder/"lesson.es.vtt").write_text(spanish["vtt"],encoding="utf-8")
    proof,issue=encode(packet,folder)
    artifact=folder/("lesson.webm" if proof else "lesson.svg")
    video=artifact.read_bytes() if proof else None
    receipts,claims,grants=_feed(swarm,folder,binding,video,evidence["focus"])
    transfer=receipts[0]["connector"]
    cost=sum(r["spent_micros"] for r in claims)
    if transfer:
        cost+=transfer["inference"]["cost_micros"]
    summary=dict(state="verified_local" if proof else "incomplete",cost_micros=cost,
        elapsed_ms=round((monotonic()-started)*1000),human_interventions=0,artifact=str(artifact),
        results=dict(objective=OBJECTIVE,channel="Local file feed only",scope="Scripted decisions in a new workspace",
            scripted_owner_decisions=dict(account=1,standing_grants=grants,connection=int(bool(transfer)),
                                          rights_and_claims=1,reply_consent_check=1),
            budget_micros=0,charges="Configured free local operations only. Machine costs unmeasured.",
            evidence="sources/network-status.md",campaign=evidence,source=binding["source"],
            lesson=binding,frames=frames,decode=proof,
            artifact_sha256=sha256(artifact.read_bytes()).hexdigest(),answer=str(folder/"answer.txt"),
            receipts=receipts,grant_claims=claims,developer_outcomes=None,reach=None,manual_step=issue,
            live="No remote account, posting, billing or measurement. Mastodon contract tests run separately."))
    (folder/"manifest.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=Path("artifacts"))
    parser.add_argument("--hint",help="Short R&D finding about the two networks. Unclear claims stop the pilot.")
    args=parser.parse_args()
    result=run(args.out,hint=args.hint)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result["state"]!="verified_local":
        sys.exit(2)
