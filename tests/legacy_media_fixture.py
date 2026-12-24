"""Historical receipt shape only; current Studio cannot initiate original analysis."""
SCHEMA="""CREATE TABLE IF NOT EXISTS org_clip_access(
 event INTEGER REFERENCES org_events(id), actor TEXT REFERENCES org_members(id),
 attachment TEXT NOT NULL, model TEXT NOT NULL, route INTEGER NOT NULL, expires INTEGER NOT NULL,
 turn INTEGER REFERENCES org_turns(id), receipt TEXT, route_pin TEXT,
 PRIMARY KEY(event,actor)) WITHOUT ROWID"""
