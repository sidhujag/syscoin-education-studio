"""First-use tables and their indexes must commit together in the personal store."""
import sqlite3
from unittest import TestCase

from studio import agent_live, agent_mailbox, agent_peer_work
from studio.agent import Agent
from tests.agent_fixture import operator_directory


class FirstInstall(TestCase):
    def test_interrupted_setup_can_retry_after_reopen(self):
        def names(db):
            return {row[0] for row in db.execute("SELECT name FROM sqlite_master")}

        root = operator_directory(self)
        for install, table, last in (
            (agent_live._install, "agent_live_calls", "agent_live_responses"),
            (agent_mailbox._install, "personal_mailbox", "personal_mail_replies_active"),
            (agent_peer_work._setup, "peer_studies", "peer_study_queue"),
        ):
            with self.subTest(table=table):
                agent = Agent.create(root / table, "Worker")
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
