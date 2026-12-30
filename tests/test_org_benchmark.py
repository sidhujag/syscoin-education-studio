"""Standalone lookup fixture validates exact numeric evidence without Studio."""
from unittest import TestCase
from studio import org_benchmark


class LookupBenchmark(TestCase):
    def test_original_benchmark_counts_are_verified_and_negative_not_lost(self):
        numbers=[42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
        for target,expected in ((2,"positive"),(3,"negative")):
            for bad in (numbers[:-1],[43]+numbers[1:],numbers[:4]+[0]+numbers[5:],
                        numbers[:-1]+[0],numbers[:-1]+[1.0]):
                with self.assertRaises(ValueError):
                    org_benchmark.measure(bad,42,target)
            result=org_benchmark.measure(numbers,42,target)
            self.assertEqual((result["outcome"],result["samples"],result["successes"]),
                             (expected,1,int(target==2)))
            self.assertEqual(result["value"],2)
        self.assertRaises(ValueError,org_benchmark.source,True)
