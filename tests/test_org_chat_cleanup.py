"""Survey prevention and reversible removal in isolated hosted workspaces."""
from unittest import TestCase

from studio import org_agenda, org_chat, org_chat_cleanup as cleanup, org_inboxes
from studio import org_replies, org_store as store
from tests import test_org_runtime as scripted


class InboxNoise(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_control SET started_at=?",f.now)
        self.title="Studio inbox readiness and member choice"
        self.body="Ask each report if they want an individual inbox."

    def test_provider_state_is_not_a_request_for_a_new_survey(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        f.update("UPDATE org_minds SET next_at=? WHERE id='coordinator'",f.now)
        self.assertTrue(f.tick(title=self.title,report="I've asked the team.",
            memory="Repeat personal inbox status checks.",focus=self.title,
            revisit_minutes=dict(action="new",id=0,title=self.title,minutes=60,repeat_minutes=1440),
            messages=[dict(action="create_group",title=self.title,members=["community","engineering"],
                           teams=[],body=self.body),
                      dict(to="engineering",subject="Personal email check",body=self.body)]))
        f.restart()
        self.assertFalse(f.tick(after=5))
        for table in ("org_chat_groups","org_agenda","org_notes"):
            self.assertEqual(f.one("SELECT count(*) FROM "+table)[0],0)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertEqual(f.one("SELECT charged FROM org_turns")[0],1)

    def test_status_help_and_product_work_are_not_a_survey(self):
        for body in ("Review customer support inbox coverage on Friday.",
                "Support mailbox status. Check the shared mailbox for a delivery delay.",
                "Add regression tests for the inbox status endpoint.",
                "The inbox status badge won't clear after reading a notification.",
                "Check the inbox availability API returning null.",
                "Please proofread the invitation email for the workshop.",
                "Review the inbox preferences screen.",
                "@Ann @May Review the inbox setup API.",
                "@Mika @Suki Check whether the inbox setup API returns HTTP 200.",
                "@Mika @Suki Check the inbox setup flow.",
                "@Mika @Suki Verify whether the inbox status badge clears after the user reads an alert.",
                "I'm working on a workshop email.",
                "Who has feedback on the email draft?",
                "@Mika @Suki Please draft our personal email campaign for the conference.",
                "Can the test user receive confirmation by email?",
                "Review email copy at hello@example.org and me@example.org for the workshop.",
                "I received your request for help. What error do you see in inbox status?",
                "Document how users change their email notification preferences in the app settings."):
            self.assertFalse(org_inboxes.survey(body),body)
        for body in (self.body,"Ask everyone to choose a personal email.",
                     "No provider API is connected. Ask each team member whether they have a connected inbox.",
                     "Please ask each report whether they have a configured mailbox.",
                     "No provider API is connected. Ask each team member whether they want an inbox or want to wait.",
                     "Check which members want a personal inbox and who would like help from customer support.",
                     "@Ann @May Please report whether your mailbox is configured.",
                     "@Ann @May ¿Ya está configurado tu correo? Responde sí o no.",
                     "@Ann @May Have you been assigned an email address?",
                     "@Ann @May Is your email address active? Reply yes or no.",
                     "@Ann @May ¿Ya funciona tu correo? Responde sí o no.",
                     "@Ann @May Who has a Studio email address already?",
                     "@Ann @May Do you already have access to a mailbox?",
                     "@Ann @May Has your inbox been activated yet?",
                     "@Ann @May Is your inbox ready?",
                     "Ask each report if they would like an email address and collect the answers.",
                     "Pregunta a cada integrante del equipo si tiene el correo configurado.",
                     "Do your reports need individual inboxes?", "India inbox choice",
                     "¿Tienes un buzón?", "Collect inbox availability from each lead."):
            self.assertTrue(org_inboxes.survey(body),body)

    def test_owner_asks_for_counts_and_tagged_survey_never_wakes_the_leads(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        f.ask("coordinator","How many people currently need their inbox setup?")
        self.assertTrue(f.tick(messages=[dict(action="create_group",title="Inbox setup survey",
            members=["community","developers","engineering","marketing"],teams=[],
            body="@Idris Noll @Suki Verne @Mika Soren @Romi Tejada Please confirm whether your inbox setup is pending.")]))
        counts=f.sent[0]["team_inboxes"]
        self.assertEqual((counts["linked"],counts["requested_help"],counts["provisioning_available"]),(0,0,False))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_groups")[0],0)
        f.restart()
        self.assertFalse(f.tick(after=10))
        self.assertEqual(f.usage()["calls"],1)
        with store.database(f.path) as db:
            self.assertFalse(org_inboxes.summary(db,"Do I have my own email address?"))
            for topic in ("How many team members have a connected inbox?",
                          "How many linked inboxes are there?", "What is our current mailbox count?",
                          "How many people have a configured email address?"):
                self.assertIn("team_inboxes",org_inboxes.summary(db,topic),topic)
            self.assertFalse(org_inboxes.summary(db,"What is the team doing right now?"))
            for topic in ("Please draft an email to the team announcing the workshop.",
                          "How many times did the prototype inbox crash?",
                          "How many unread emails do I have?"):
                self.assertFalse(org_inboxes.summary(db,topic),topic)

    def test_local_count_cannot_open_a_poll_or_swallow_an_unrelated_assignment(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        count=f.ask("coordinator","How many people have a connected inbox?")
        task=f.ask("coordinator","Have Mika check the Pali notification API.")
        self.assertTrue(f.tick(messages=[
            dict(action="create_group",title="Quick check",members=["engineering","developers"],
                 teams=[],body="@Mika @Suki ¿Ya está listo? Confirmen, por favor.",for_owner=count),
            dict(to="engineering",subject="Pali",body="Check the notification API.",for_owner=task)]))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_groups")[0],0)
        self.assertEqual(f.one("SELECT question FROM org_chat_routes")[0],task)
        self.assertIn("0 linked inboxes",f.one("SELECT body FROM org_events WHERE title='Account setup'")[0])

    def test_single_dm_with_two_requests_keeps_the_count_and_the_technical_handoff(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        question=f.ask("coordinator","How many inboxes are linked? Ask Mika to check the Pali inbox status API.")
        self.assertTrue(f.tick(messages=[scripted.mail("engineering","Check whether the inbox status API works.")]))
        self.assertEqual(f.sent[0]["team_inboxes"]["members"],42)
        self.assertEqual(f.one("SELECT question FROM org_chat_routes")[0],question)

    def test_mixed_request_delivers_an_independent_build_check_and_returns_to_the_owner(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+store.DAY)
        source=f.ask("coordinator","How many inboxes are linked? Ask Mika to investigate the failing wallet build.")
        self.assertTrue(f.tick(report="No linked inboxes. I asked Mika to investigate.",messages=[
            scripted.mail("engineering","Investigate the failing wallet build.")]))
        self.assertEqual(f.sent[-1]["team_inboxes"]["linked"],0)
        f.restart()
        self.assertTrue(f.tick(after=5,messages=[scripted.mail("coordinator","The build is green.")]))
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering")
        f.restart()
        self.assertTrue(f.tick(after=5,report="Mika confirmed the build is green."))
        answer=f.sent[-1]["owner_followups"][0]
        self.assertEqual((answer["id"],answer["result"]),(source,"The build is green."))

    def test_translated_assignment_can_name_the_requested_recipients_without_repeating_the_question(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        f.ask("coordinator","Ask Mika Soren and Suki Verne to investigate the release. How many inboxes are linked?")
        self.assertTrue(f.tick(messages=[
            dict(action="create_group",title="Release",members=["engineering","developers"],teams=[],
                 body="@Mika Soren @Suki Verne Revisen la publicación pendiente."),
            dict(action="create_group",title="Quick check",members=["community","engineering"],teams=[],
                 body="@Idris Noll @Mika Soren ¿Ya está listo? Confirmen, por favor.")]))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_groups")[0],1)
        self.assertEqual(f.one("SELECT title FROM org_chat_groups")[0],"Release")

    def test_simple_confirmation_is_not_a_second_task(self):
        f=self.f
        f.ask("coordinator","How many people have an inbox? Please check and confirm.")
        self.assertTrue(f.tick(messages=[dict(action="create_group",title="Quick check",members=[
            "engineering","developers"],teams=[],body="@Mika @Suki Please check and confirm if yours is ready.")]))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_groups")[0],0)

    def test_independent_assignment_without_sentence_punctuation(self):
        f=self.f
        source=f.ask("coordinator","How many inboxes are linked and can Mika investigate the failing Pali build?")
        self.assertTrue(f.tick(messages=[scripted.mail("engineering","Check the wallet build.")]))
        self.assertIn("team_inboxes",f.sent[-1])
        self.assertEqual(f.one("SELECT question FROM org_chat_routes")[0],source)

    def test_shared_conversational_phrase_is_not_a_request_for_a_group(self):
        f=self.f
        f.ask("coordinator","How many people have an inbox? Let me know.")
        self.assertTrue(f.tick(messages=[dict(action="create_group",title="Quick check",members=[
            "engineering","developers"],teams=[],body="@Mika Soren @Suki Verne Let me know if yours is ready.")]))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_groups")[0],0)
        self.assertEqual(f.usage()["calls"],1)

    def test_count_and_translated_assignment_in_an_existing_room(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            room=org_chat.change(db,f.now,dict(action="create_group",title="Release",
                members=["coordinator","engineering","developers","community"],teams=[]))["group_id"]
        f.ask("coordinator","How many inboxes are linked? Ask Mika and Suki to review the build in Release.")
        message=dict(action="group_message",group_id=room)
        self.assertTrue(f.tick(messages=[
            dict(message,body="@Mika Soren @Suki Verne Revisen la versión de prueba."),
            dict(message,body="@Mika Soren @Idris Noll ¿Ya está listo?")]))
        self.assertIn("team_inboxes",f.sent[-1])
        with store.database(f.path) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT member FROM org_chat_routes")},
                             {"engineering","developers"})

    def test_shared_surnames_and_short_names_never_widen_a_requested_audience(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            lead=store.member(db,"coordinator")
            other=store.hire(db,f.now,lead,"manager",name="Jamie Soren",role="Documentation manager")
            names="Ask Mika Soren and Suki Verne to check the release."
            expected={"engineering","developers"}
            self.assertEqual(org_inboxes._requested_people(db,names),expected)
            self.assertEqual(org_inboxes._requested_people(db,"Mika and Suki"),expected)
            store.hire(db,f.now,lead,"manager",name="Mika Tal",role="Training manager")
            self.assertEqual(org_inboxes._requested_people(db,names),expected)
            self.assertNotIn("engineering",org_inboxes._requested_people(db,"Mika and Suki"))
            q=names+" How many inboxes are linked?"
            msg=dict(members=["engineering",other],body="Revisen la publicación.")
            self.assertFalse(org_inboxes._separate_work(db,q,msg))
            self.assertTrue(org_inboxes._separate_work(db,q,dict(msg,members=list(expected))))
            self.assertTrue(org_inboxes._separate_work(db,"How many inboxes? Verify the Pali build.",
                                                        dict(msg,body="Test Pali.")))

    def test_local_count_uses_the_question_language_when_a_poll_is_refused(self):
        f=self.f
        f.ask("coordinator","¿Cuántos miembros del equipo tienen un buzón conectado? Responde en español.")
        self.assertTrue(f.tick(messages=[scripted.mail("engineering","¿Ya está todo listo?")]))
        self.assertIn("No envié ninguna encuesta",f.one("SELECT body FROM org_events WHERE title='Account setup'")[0])
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='handoff'")[0],0)

    def test_empty_message_slot_preserves_a_direct_count_answer(self):
        f=self.f
        f.ask("coordinator","What is the current inbox count?")
        self.assertTrue(f.tick(report="No links yet.",messages=[dict(to="engineering",subject="",body="")]))
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE body='No links yet.'")[0],1)

    def test_interrupted_provisioning_is_not_a_request_for_help(self):
        from studio import cloud_mail
        f=self.f
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        f.ask("engineering","Please choose an inbox.")
        self.assertTrue(f.tick(email_plan="botsinbox"))
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now)[0],"engineering")
        cloud_mail.configure(f.path,"botsinbox",2,False,f.now+1)
        with store.database(f.path) as db:
            state=org_inboxes.summary(db,"How many team members requested inbox help?")["team_inboxes"]
            self.assertEqual((state["requested_help"],state["need_attention"]),(0,1))

    def test_direct_support_keeps_its_provenance_after_resolution(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            key=store.event(db,f.now+1,"coordinator","handoff","Your inbox status",
                            "Please retry your personal inbox selection.",peer="engineering",notify=True)
            org_inboxes.record_support(db,{"email_followup":{"engineering":"attention"}},"engineering",key)
        f.stop()
        with store.database(f.path) as db:
            self.assertFalse(cleanup.preview(db,f.now+3)["items"])

    def test_owner_setup_request_stays_quiet_until_access_changes_without_swallowing_real_work(self):
        from studio import cloud_mail
        f=self.f
        def post(text):
            f.update("UPDATE org_minds SET next_at=? WHERE id='coordinator'",f.now)
            self.assertTrue(f.tick(after=10,signal="owner",title="A decision",report=text))
            f.restart()
        post("Could you connect an inbox provider for calendar invitations?")
        post("Can you add AgentMail for the team?")
        post("Please approve the invitation email draft for publication.")
        post("Please approve the BotsInbox API retry fix after its tests pass.")
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='owner'")[0],3)
        cloud_mail.configure(f.path,"agentmail",1,True,f.now)
        cloud_mail.configure(f.path,"agentmail",2,False,f.now)
        post("Could you connect an inbox provider again?")
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='owner'")[0],4)

    def test_batch_removes_only_reviewed_messages_and_matching_agent_cues(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        with store.database(f.path,write=True) as db:
            who=store.member(db,"coordinator")
            for delta,title in ((-15,"Friday inbox coverage"),(1,self.title)):
                org_agenda.apply(db,who,f.now+delta,
                    dict(action="new",id=0,title=title,minutes=90,repeat_minutes=1440))
            def poll(actor):
                g=org_chat.change(db,f.now+1,dict(action="create_group",title=self.title,
                              members=["community","engineering"]),actor=actor)["group_id"]
                org_chat.post(db,f.now+1,dict(group_id=g,revision=1,body=self.body),actor=actor,opening=True)
                return "group:"+str(g)
            room=poll("coordinator")
            other=poll("owner")
            parent=store.event(db,f.now+1,"coordinator","handoff",self.title,self.body,
                               peer="community",notify=True)
            child=store.event(db,f.now+2,"community","handoff","Answer","I will ask.",
                              peer="coordinator",notify=True,reply_to=parent)
            keep=store.event(db,f.now+2,"community","handoff","Work","Please check the figures.",
                             peer="coordinator",notify=True)
            p=cleanup.preview(db,f.now+3)
            self.assertEqual({i["key"] for i in p["items"]},{room,"message:"+str(parent),"message:"+str(child)})
            self.assertEqual(p["reminders"],[self.title])
            selected=dict(digest=p["digest"],selected=[i["key"] for i in p["items"]])
            with self.assertRaises(store.Conflict):
                cleanup.move(db,f.now+3,selected)
        f.stop()
        with store.database(f.path,write=True) as db:
            with self.assertRaises(store.Conflict):
                cleanup.move(db,f.now+4,dict(selected,digest="stale"))
            moved=cleanup.move(db,f.now+4,selected)
            self.assertEqual(moved,cleanup.move(db,f.now+5,selected))
            batch,=cleanup.preview(db,f.now+5)["deleted"]
            self.assertEqual(batch["id"],moved["deleted"])
            self.assertEqual(batch["first_message"],p["items"][0]["posts"][0]["id"])
        f.restart()
        with store.database(f.path,write=True) as db:
            self.assertFalse(cleanup.preview(db,f.now+6)["items"])
            self.assertEqual(db.execute("SELECT title FROM org_agenda").fetchone()[0],"Friday inbox coverage")
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(keep,)).fetchone()[0],1)
            self.assertEqual(len(org_chat.history(db,f.now+6,other)["items"]),1)
            with self.assertRaises(ValueError):
                org_chat.history(db,f.now+6,room)
            cleanup.move(db,f.now+7,dict(restore=moved["deleted"]))
            self.assertEqual(len(org_chat.history(db,f.now+7,room)["items"]),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_agenda").fetchone()[0],2)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_no_extra_worker_turn_after_removing_a_poll_in_stages(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+store.DAY)
        with store.database(f.path,write=True) as db:
            first=store.event(db,f.now+1,"coordinator","handoff",self.title,self.body,peer="community",notify=True)
            answer=store.event(db,f.now+2,"community","handoff","Checking","I will check.",
                               peer="coordinator",notify=True,reply_to=first)
            store.event(db,f.now+3,"coordinator","handoff",self.title,self.body,peer="community",notify=True)
        f.stop()
        with store.database(f.path,write=True) as db:
            p=cleanup.preview(db,f.now+4)
            cleanup.move(db,f.now+4,dict(digest=p["digest"],selected=[p["items"][0]["key"]]))
            p=cleanup.preview(db,f.now+5)
            self.assertIn("message:"+str(answer),[i["key"] for i in p["items"]])
            self.assertEqual(store.member(db,"community")["next_at"],f.now+1)
            cleanup.move(db,f.now+5,dict(digest=p["digest"],selected=[i["key"] for i in p["items"]]))
            self.assertEqual(store.member(db,"community")["next_at"],f.now+store.DAY)
            self.assertFalse(org_replies.pending(db,f.now+2))
