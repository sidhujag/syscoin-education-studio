"""Disposable loopback Postgres exercise for content-addressed avatar storage."""
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_appearance
from tests.pg_fixture import pg_pool
from tests.test_appearance import png


class Assets(TestCase):
    def test_atomic_reservation_parts_and_bound(self):
        with pg_pool() as pool:
            assets=cloud_appearance.Assets(pool)
            raw=png((1,2,3))
            key=sha256(raw).hexdigest()
            assets.reserve(key,len(raw),key)
            assets.reserve(key,len(raw),key)
            assets.put(key,0,raw)
            assets.put(key,0,raw)
            self.assertEqual(assets.part(key,0),raw)
            self.assertEqual(assets.read(key),raw)
            self.assertRaises(ValueError,assets.put,key,0,b"x"*len(raw))
            self.assertRaises(ValueError,assets.reserve,key,len(raw)+1,key)
            with patch.object(cloud_appearance,"STORAGE",len(raw)):
                self.assertRaises(ValueError,assets.reserve,"b"*64,1,"c"*64)
            with pool.connection() as pg:
                self.assertEqual(pg.execute("SELECT count(*) FROM studio_appearance_asset").fetchone()[0],1)
                self.assertEqual(pg.execute("SELECT count(*) FROM studio_appearance_part").fetchone()[0],1)
            # Same pg connection as a workspace write, rollback must discard both.
            with self.assertRaises(RuntimeError):
                with pool.connection():
                    assets.reserve("d"*64,len(raw),key)
                    assets.put("d"*64,0,raw)
                    raise RuntimeError("Lost workspace transaction")
            self.assertRaises(ValueError,assets.read,"d"*64)
            assets.discard(key)
            with pool.connection() as pg:
                self.assertEqual(pg.execute("SELECT count(*) FROM studio_appearance_part").fetchone()[0],0)
