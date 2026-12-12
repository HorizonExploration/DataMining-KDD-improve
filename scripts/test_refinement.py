"""Synthetic checks for prediction refinement. No data or credentials required."""
import hashlib
import json
import sqlite3
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path

from refine_predictions import dates, evidence, projection, read_prediction, vote, video_choice


class RefinementTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_compare_only_rejects_multiple_sources(self):
        command = [sys.executable, str(Path(__file__).with_name('benchmark_replay.py')),
                   '--compare-only', str(self.base/'out'), 'one', 'two']
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('exactly one source', result.stderr)
        self.assertFalse((self.base/'out').exists())

    def test_refine_rejects_a_subset_before_loading_credentials(self):
        script = Path(__file__).with_name('run_tasks.sh')
        result = subprocess.run(['bash', str(script), '--dry-run', '--refine', 'task_1'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--all', result.stderr)

    def test_date_scope(self):
        rows = [['end_date', 'label'], ['2024-02-29', '2024-02-29'], ['2024-02-31', ''],
                ['2024-01-01 08:00:00', '']]
        self.assertEqual(dates('列出报告期 YYYY-MM-DD', rows), rows)
        self.assertEqual(dates('列出报告期', rows)[1:], [
            ['2024-02-29 00:00:00', '2024-02-29'], *rows[2:]])
        self.assertEqual(rows[1][0], '2024-02-29')

    def test_count_requires_distinct_record_ids(self):
        rows = [['record_id', 'amount'], ['a', '9'], ['b', '9']]
        self.assertEqual(projection('总共有几次？', rows), [['record_count'], ['2']])
        self.assertEqual(projection('按人分组分别总共有几次？', rows), rows)
        repeated = rows + [rows[1]]
        self.assertEqual(projection('总共有几次？', repeated), repeated)

    def test_ambiguous_abbreviation_requires_row_alignment(self):
        (self.base/'csv').mkdir()
        src = self.base/'csv/returns.csv'
        src.write_text('ChiNameAbbr,SecuAbbr,rate\nx,A,1\nx,B,3\n')
        rows = [['ChiNameAbbr','rate'], ['x','1'], ['x','3']]
        self.assertEqual(evidence('基金简称', rows, self.base)[1:], [['A','1'], ['B','3']])
        rows.reverse()
        bad = [rows[-1], *rows[:-1]]
        self.assertEqual(evidence('基金简称', bad, self.base), bad)

    def test_negative_filter_requires_known_nationality(self):
        (self.base/'db').mkdir()
        con = sqlite3.connect(self.base/'db/sub_db.sqlite')
        con.executescript("CREATE TABLE mf_personalinfo(ChineseName, Nationality);"
                          "INSERT INTO mf_personalinfo VALUES ('A', NULL), ('B', 'X'), ('C', '中国');")
        con.close()
        rows = [['Name'], ['A'], ['B'], ['C']]
        self.assertEqual(evidence('List non-Chinese fund managers', rows, self.base), [['Name'], ['B']])

    def test_vote_keeps_columns_and_relationships(self):
        a = [['x','y'], ['1','2'], ['3','4']]
        b = [['x','y'], ['1','4'], ['3','2']]
        other = [['x'], ['1'], ['3']]
        def choose(tables):
            return vote([(str(i), t, []) for i,t in enumerate(tables)], 3)
        self.assertEqual(choose([a,b,b]), 0)
        self.assertEqual(choose([a,b,b,a]), 0)
        self.assertEqual(choose([a,other,other,other]), 0)
        self.assertEqual(choose([a,b,b,[b[0],b[2],b[1]]]), 1)

    def test_video_needs_corroboration(self):
        runs = [self.base/'a', self.base/'b']
        candidates = [('a', [['label'],['alpha']], []), ('b', [['label'],['beta']], [])]
        for i, run in enumerate(runs):
            path = run/'temp/logs/test/timeline_hiccup.txt'
            path.parent.mkdir(parents=True)
            path.write_text('beta')
            self.assertEqual(video_choice('shown in the video', candidates, runs, 'test', 0), i)

    def test_receipt_must_match_content_and_run(self):
        path = self.base/'predictions/example/prediction.csv'
        path.parent.mkdir(parents=True)
        path.write_text('a\n1\n')
        self.assertIsNone(read_prediction(self.base, 'example', 'id'))
        (path.parent/'completion.json').write_text(json.dumps(dict(
            success=True, run_identity='id', prediction_sha256=hashlib.sha256(path.read_bytes()).hexdigest())))
        self.assertEqual(read_prediction(self.base, 'example', 'id'), [['a'], ['1']])
        with self.assertRaises(ValueError):
            read_prediction(self.base, 'example', 'other')
        path.write_text('a\n2\n')
        with self.assertRaises(ValueError):
            read_prediction(self.base, 'example', 'id')


if __name__ == '__main__':
    unittest.main()
