"""Literal source identity controls, independent of retired hosted execution."""
from unittest import TestCase

from studio import org_evidence


class SourceKeys(TestCase):
    """Pure source identity controls do not need a retired hosted session."""
    def test_distinct_assignment_values_survive_formatting(self):
        for a,b in (("-0.25","0.25"),("> 0.25","0.25"),("- 0.25","+ 0.25"),("+ .25",".25"),("v1.23","v12.3"),
                    ("C++","C#"),("get_block_hash","getblockhash"),("2*3*4","234")):
            with self.subTest(a=a):
                self.assertNotEqual(org_evidence.text_key(a),org_evidence.text_key(b))
                self.assertEqual(org_evidence.text_key(a),org_evidence.text_key(f"**{a}**"))
        for marker in ("-","+",">"):
            self.assertEqual(org_evidence.text_key(f"{marker} **0.25**"),f"{marker} 0.25")

    def test_ordered_line_numbers_keep_numeric_operands(self):
        compare=org_evidence.assignment_key
        values=["4 clients","3 clients","0.25 seconds",".25 seconds","0.50 seconds",
                "+ 0.25 seconds","- 0.25 seconds","> 0.25 seconds","1.2.4 release","1.2.3 release"]
        for marker in ("1. ","(1) ","1) ","1.1) ","> 1) ","### ","* "):
            for value in values:
                with self.subTest(marker=marker,value=value):
                    self.assertEqual(compare(marker+value),compare(value))
        self.assertEqual(len({compare(v)[0] for v in values}),len(values))

    def test_assignment_keys_preserve_quantities_and_case_sensitive_pages(self):
        compare=org_evidence.assignment_key
        for first,second in (("1.2 seconds","1.3 seconds"),("- **0.25**","+ **0.25**"),
                             ("v1.2.3 release","v1.2.4 release"),("C++","C#"),
                             ("2*3*4","234"),("https://red.example/Page","https://red.example/page")):
            self.assertNotEqual(compare(first),compare(second))
        self.assertEqual(compare("1. Compare v2.1.\n  1.1) Record -0.25."),
                         compare("Compare v2.1. Record -0.25."))
        self.assertEqual(org_evidence.text_key("- **v12** was listed."),"v12 was listed")

    def test_bare_lists_keep_page_parameters_and_embedded_destinations(self):
        a="https://red.example/guide(main)?items=1,2;3&target=https://manual.example/one"
        b="https://manual.example/notes"
        for joiner in (",","，",";","；","、"):
            with self.subTest(joiner=joiner):
                self.assertEqual(org_evidence._parts(f"Answer. ({a}{joiner}{b})"),("Answer.",{a,b}))
        url=f"https://manual.example/items?refs={a},{b}"
        self.assertEqual(org_evidence._parts(f"Answer. [list]({url})"),("Answer.",{url}))
