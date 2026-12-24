"""Offline binary attachment fixture, without a hosted provider."""
from contextlib import contextmanager
from studio import org_store as store

class Rows(list):
    def fetchone(self):
        return self[0] if self else None


class Files:
    """Stand in for only the binary file store. Use real org store transactions."""
    def __init__(self,path):
        self.path=path
        self.pool=self
        self.files={}
        self.depth=0

    def org_database(self,write=False):
        return store.database(self.path,write=write)

    @contextmanager
    def connection(self):
        self.depth+=1
        try:
            yield self
        finally:
            self.depth-=1

    def execute(self,query,params=()):
        if "advisory_xact_lock" in query:
            return Rows()
        if "event_id=ANY(" in query:
            items=[(e,x) for e,x in self.files.items() if e in params[0]]
            if "count(*)" in query:
                return Rows((e,1) for e,x in items)
            if "position,mime,preview" in query:
                return Rows((e,0,x.mime,x.preview) for e,x in items)
            if "id,mime,size" in query:
                return Rows((e,x.id,x.mime,len(x.data)) for e,x in items)
        if "SELECT size FROM studio_media" in query:
            ident,event,mime=params
            f=self.files.get(event)
            return Rows([(len(f.data),)]) if f and f.mime==mime and f.id==ident else Rows()
        if "SELECT data FROM studio_media_chunk" in query:
            return Rows((f.data,) for f in self.files.values() if f.id==params[0])
        raise AssertionError("Unexpected query "+query[:80])
