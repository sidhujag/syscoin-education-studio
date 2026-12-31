"""First-use tables and their indexes must commit together in the personal store."""
import os
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import agent_live, agent_mailbox, agent_mission, agent_peer_work, agent_relay, agent_social
from studio.agent import Agent
from studio.agent_store import Slot
from tests.agent_fixture import operator_directory
from tests.test_agent_tools import BLIND, TRAIN


class FirstInstall(TestCase):
    def test_interrupted_setup_can_retry_after_reopen(self):
        self.check_retry(managed=False)

    def test_interrupted_slot_setup_can_retry_after_reopen(self):
        self.check_retry(managed=True)

    def test_study_estimate_uses_the_installed_registry_read_only(self):
        slot = Slot(operator_directory(self), "planner", os.urandom(32))
        agent = Agent.create(slot, "Worker")
        agent_peer_work.approve(agent, operation="study", objective="Read the label", topic="Labels",
                                cases=BLIND, examples=TRAIN, calls=1, batches=1, choose=True)
        estimate = agent_peer_work.Study.revision_budget

        def check(study, db, remaining):
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            return estimate(study, db, remaining)

        with patch.object(agent_peer_work.Study, "revision_budget", autospec=True, side_effect=check) as seen:
            # Without an approved decision model, the worker stops after the estimate.
            self.assertEqual(agent_peer_work.advance(Agent(slot)), "held")
            seen.assert_called_once()

    def check_retry(self, *, managed):
        def names(db):
            return {row[0] for row in db.execute("SELECT name FROM sqlite_master")}

        root = operator_directory(self)
        for install, table, last in (
            (agent_live._install, "agent_live_calls", "agent_live_responses"),
            (agent_mailbox._install, "personal_mailbox", "personal_mail_replies_active"),
            (agent_peer_work._setup, "peer_studies", "peer_study_queue"),
            (agent_mission._install, "agent_missions", "agent_missions_objective"),
            (agent_relay._install, "relay_port", "relay_out_pending"),
            (agent_social._install, "personal_post", "personal_post_remote"),
        ):
            with self.subTest(table=table):
                path = Slot(root, table, os.urandom(32)) if managed else root / table
                agent = Agent.create(path, "Worker")
                with agent.store() as db:
                    before = names(db)

                # Interrupt after creating the table that subsequent setup checks.
                def interrupt(action, name, *args, target=last):
                    if action in (sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_CREATE_INDEX) and name == target:
                        return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                with self.assertRaises(sqlite3.DatabaseError) as error, agent.store(write=True) as db:
                    db.set_authorizer(interrupt)
                    install(db)
                self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_AUTH)
                with Agent(agent.path).store(write=True) as db:
                    self.assertEqual(names(db), before)
                    install(db)
                with Agent(agent.path).store() as db:
                    self.assertTrue({table, last} <= names(db) - before)
