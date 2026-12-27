"""A demonstrated opaque marker can enter its own anonymous quoted value."""
from unittest import TestCase

from studio import agent_discovery, agent_synthesis


class QuotedReader(TestCase):
    @staticmethod
    def diagnostic(value, suffix="release"):
        return f"make: *** No rule to make target '{value}-{suffix}.h', needed by 'build'. Stop."

    def reader(self, template, values):
        proposal = agent_synthesis.proposal("Read value", [
            dict(input=template(value), output=value) for value in values])
        reader = agent_synthesis.reader(proposal)
        self.assertTrue(reader["bounded"])
        self.assertEqual(reader["fields"], [])
        self.assertTrue(reader["opaque"])
        return {"reader": reader}

    def test_explicit_record_accepts_the_same_quote_and_original_offsets(self):
        card = self.reader(self.diagnostic, ("pkg1111111111", "pkg2222222222"))
        line = self.diagnostic("pkg0884e75ac6")
        self.assertEqual(agent_synthesis.positions(card["reader"], line), [(4,34,47,55)])
        self.assertEqual(agent_discovery.projection(card, line, scoped=True), slice(None))
        self.assertIsNone(agent_discovery.projection(card, line))
        fresh = self.diagnostic("pkg0000000000-ab1234")
        self.assertEqual(agent_discovery.projection(card, fresh, scoped=True), slice(None))
        brief = "Previous build. No rule to make target.\n" + fresh
        self.assertEqual(agent_discovery.record_line({"brief": brief}, {"match":"format"}, card), (2,fresh))
        self.assertIsNone(agent_discovery.record_line({"brief": brief+"\n"+line}, {"match":"format"}, card))

    def test_distinct_quote_spelling_and_nonliteral_suffixes(self):
        for opening, closing in (("'", "'"), ('"', '"'), ("“", "”"), ("«", "»")):
            def sample(value):
                return f"Selected value is {opening}{value}-suffix.ext{closing}."
            card = self.reader(sample, ("red", "blue"))
            with self.subTest(opening=opening):
                self.assertEqual(agent_discovery.projection(card,sample("green"),scoped=True),slice(None))
                self.assertIsNone(agent_discovery.projection(card,sample("green")+" "+sample("gold"),scoped=True))
        examples = [dict(input=self.diagnostic(a,b), output=a) for a,b in
                    (("pkg1111111111", "debug"),("pkg2222222222", "test"))]
        card = {"reader":agent_synthesis.reader(agent_synthesis.proposal("Read value", examples))}
        for suffix in ("release", "custom", "preview"):
            line = self.diagnostic("pkg3333333333-abcd",suffix)
            self.assertEqual(agent_discovery.projection(card,line,scoped=True),slice(None))

    def test_only_exposed_complete_markers_compete(self):
        card = self.reader(self.diagnostic, ("pkg1111111111", "pkg2222222222"))
        line, other = self.diagnostic("pkg0884e75ac6"), self.diagnostic("pkg3333333333")
        for hidden in (f"[{other}]", f"note[{other}]", f'"{other}"'):
            with self.subTest(hidden=hidden):
                self.assertIsNone(agent_discovery.projection(card,hidden,scoped=True))
                self.assertIsNone(agent_discovery.projection(card,hidden+" "+line,scoped=True))
                self.assertEqual(agent_discovery.projection(card,line+" "+hidden,scoped=True),slice(None))
        self.assertIsNone(agent_discovery.projection(card,line+" "+other,scoped=True))

    def test_no_borrowed_suffix_or_missing_close(self):
        card = self.reader(self.diagnostic, ("pkg1111111111", "pkg2222222222"))
        for line in ("make: *** No rule to make target 'pkg0884e75ac6.h', -release",
                     "make: *** No rule to make target 'pkg0884e75ac6.h', '-release'",
                     "make: *** No rule to make target 'pkg0884e75ac6-release.h",
                     "make: *** No rule to make target 'pkg0884e75ac6-rele'ase.h"):
            with self.subTest(line=line):
                self.assertIsNone(agent_discovery.projection(card,line,scoped=True))

    def test_marker_must_not_cross_another_covered_value(self):
        def sample(value):
            return f"z 'fixed' then '{value}-tail'"
        card = self.reader(sample, ("red", "blue"))
        self.assertIsNone(agent_discovery.projection(card,sample("green"),scoped=True))
        def whole(value):
            return f"Selected value is '{value}'."
        card = self.reader(whole, ("red", "blue"))
        self.assertEqual(agent_discovery.projection(card,whole("green"),scoped=True),slice(None))
