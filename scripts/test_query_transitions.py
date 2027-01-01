"""Offline fixtures for scripts/audit_query_transitions.py. No benchmark data needed."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import duckdb
import audit_query_transitions as aq

COUNT = "SELECT COUNT(*) FROM items WHERE region = '01'"
PROBE = "SELECT COUNT(*) AS n, COUNT(DISTINCT shop) AS keys FROM items WHERE region IN ('01')"
RANK = 'SELECT name FROM items WHERE amount IS NOT NULL ORDER BY amount DESC LIMIT 2'
LIMITED = ("SELECT name, amount FROM items WHERE region IN ('01','02') AND amount IS NOT NULL "
           "ORDER BY amount DESC LIMIT 3")
OK = "# run_solver  exit_code=0\n[run_solver] OK  prediction.csv: rows=1, cols=1"


def script(sql):
    return f"result = run_sql({sql!r})\nprint(result)\npred_df = result\nif pred_df is not None:\n    pred_df.to_csv('prediction.csv', index=False)"


def events(output=OK):
    items = []
    for i, (tool, value) in enumerate([
        ('explore_data', '# explore_data  rows_returned=1/1  elapsed_ms=2\n  row 1: {"n": 8, "keys": 4}'),
        ('edit_solver', 'Edited ./workdir/solver.py'),
        ('run_solver', output),
    ]):
        shared = dict(tool_call_id=str(i), tool_name=tool)
        items.append(dict(parts=[dict(shared, part_kind='tool-call', args=json.dumps({'sql': PROBE}))]))
        items.append(dict(parts=[dict(shared, part_kind='tool-return', content=value)]))
    return items


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect(':memory:', config={'enable_external_access': False})
        self.addCleanup(self.db.close)

    def flag(self, a=PROBE, b=COUNT, rows=None, prediction=None):
        return aq.compare(aq.parse(self.db, a), aq.parse(self.db, b),
                          rows if rows is not None else [{'n': 8, 'keys': 4}],
                          prediction if prediction is not None else [['8']])

    def test_distinct(self):
        self.assertEqual(self.flag()['kind'], 'row_vs_distinct')

    def test_same_or_incomparable_count(self):
        for rows in [[{'n': 8, 'keys': 8}], [{'n': 8, 'keys': None}], [], [{'n': 7, 'keys': 2}]]:
            self.assertIsNone(self.flag(rows=rows))
        for sql in [COUNT.replace('items', 'other'), COUNT.replace('01', '1'),
                    COUNT.replace('01', '02'), COUNT.replace("'01'", '1')]:
            self.assertIsNone(self.flag(b=sql))

    def test_categories(self):
        probe = "select label,count(*) n from items where label like 'a%' group by 1"
        final = "select count(*) from items where label in ('aa','ab')"
        rows = [{'label': 'aa', 'n': 4}, {'label': 'ab', 'n': 4}]
        self.assertEqual(self.flag(probe, final, rows)['categories'], 2)
        self.assertIsNone(self.flag(probe, final+" and label='aa'", rows))
        self.assertIsNone(self.flag(probe, final, rows[:1]))

    def test_rank_scope(self):
        r = self.flag(LIMITED, RANK, [{'name': 'a'}, {'name': 'b'}], [['a'], ['c']])
        self.assertEqual((r['kind'], r['positions_changed']), ('rank_scope_removed', 1))

    def test_rank_controls(self):
        rows = [{'name': 'a'}, {'name': 'b'}]
        for b in [RANK.replace('DESC', 'ASC'), RANK.replace('amount DESC', 'id DESC'),
                  RANK.replace('ORDER BY', "AND region='01' ORDER BY"), RANK.split('ORDER BY')[0]+'LIMIT 2']:
            self.assertIsNone(self.flag(LIMITED, b, rows, [['a'], ['c']]))
        self.assertIsNone(self.flag(LIMITED, RANK, rows, [['a'], ['b']]))
        self.assertIsNone(self.flag(LIMITED, RANK, rows[:1], [['a'], ['b']]))

    def test_truncated_text(self):
        for hidden in ('long...<truncated, full_len=200>', '<binary len=7>', '…'):
            self.assertIsNone(self.flag(LIMITED, RANK, [{'name': hidden}, {'name': 'c'}], [['b'], ['c']]))

    def test_sql_not_executed(self):
        self.db.execute('CREATE TABLE guard(x int)')
        for s in ['DROP TABLE guard', 'SELECT * FROM t; DROP TABLE guard',
                  'select x from t join a on t.x=a.x', 'WITH t AS (SELECT 1 x) SELECT x FROM t',
                  'SELECT x FROM t WHERE a=1 OR a=2', 'SELECT x FROM t GROUP BY ALL',
                  'SELECT x FROM t LIMIT 5 OFFSET 1', 'SELECT x from t ORDER BY 1',
                  'SELECT count(*) FILTER (WHERE a) FROM t', 'SELECT DISTINCT x FROM t']:
            with self.subTest(sql=s):
                self.assertIsNone(aq.observe(self.db, s))
        self.assertEqual(self.db.execute('SELECT * FROM guard').fetchall(), [])

    def test_postprocessing(self):
        self.assertEqual(aq.literal_result(script(COUNT)), COUNT)
        for bad in ['result=other', 'result["k"]=1', 'pred_df=other', 'result.dropna(inplace=True)']:
            with self.assertRaises(aq.Skip):
                aq.literal_result(script(COUNT).replace('print(result)', bad))
        for source in ['result=run_sql(q)', 'result=run_sql("A"); x=run_sql("B")']:
            with self.assertRaises(aq.Skip):
                aq.literal_result(source)

    def test_report_redaction(self):
        result = aq.review(self.db, events(), script(COUNT), [['8']])
        self.assertEqual(result['comparisons'][0]['probe'], 1)
        self.assertNotIn('items', json.dumps(result))
        self.assertNotIn('region', json.dumps(result))

    def test_parallel_not_causal(self):
        a, b, c, d, e, f = events()
        combined = [dict(parts=a['parts']+c['parts']), dict(parts=b['parts']+d['parts']), e, f]
        self.assertFalse(aq.review(self.db, combined, script(COUNT), [['8']])['comparisons'])

    def test_bad_trace(self):
        for trace in [events()[:-1], events()*2, events('FAILED')]:
            with self.assertRaises(aq.Skip):
                aq.review(self.db, trace, script(COUNT), [['8']])

    def test_feedback_when_shape_not_supported(self):
        output = OK+"\n  [run_solver] 提示: 当前仅输出内部列 'id'"
        r = aq.review(self.db, events(output), 'result=run_sql(dynamic)', [['8']])
        self.assertEqual(r['status'], 'skipped')
        self.assertEqual(r['feedback'][0]['kind'], 'id_warning_no_revision')

    def test_recovery(self):
        first = events('[run_solver] NO OUTPUT')
        later = events()[2:]
        for m in later:
            m['parts'][0]['tool_call_id'] += 'next'
        p = aq.review(self.db, first+later, script(COUNT), [['8']])['process']
        self.assertEqual((p['failed_runs'], p['recovered_runs']), (1, 1))

    def test_integrity_and_isolation(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            task = 'task_9'
            work = run/'temp'/task/'workdir'
            logs = run/'temp/logs'/task
            pred = run/'predictions'/task
            for p in (work, logs, pred):
                p.mkdir(parents=True)
            (run/'exit-code.txt').write_text('0')
            ident = aq.digest_json({})
            (run/'run_manifest.json').write_text(json.dumps(dict(identity={},identity_sha256=ident,tasks=[task])))
            source = script(COUNT).encode()
            data = b'number\n8\n'
            for p in (work,pred):
                (p/'prediction.csv').write_bytes(data)
            (work/'solver.py').write_bytes(source)
            checksum = hashlib.sha256(data).hexdigest()
            info = dict(source_kind='sql_solver',run_ok=True,receipt_eligible=True,fallback_ran=False,
                        executed_solver_sha256=hashlib.sha256(source).hexdigest(),pre_copy_sha256=checksum,
                        post_copy_sha256=checksum)
            validation = json.dumps(dict(task_id=task, prediction_sha256=checksum,source_info=info)).encode()
            (pred/'validation.json').write_bytes(validation)
            (pred/'completion.json').write_text(json.dumps(dict(success=True, run_identity=ident,
                prediction_sha256=checksum, validation_sha256=hashlib.sha256(validation).hexdigest())))
            (logs/'solver_allmsg.ok.attempt1.json').write_text(json.dumps(events()))
            report = aq.audit(run)
            self.assertEqual(report['task_counts'], {'row_vs_distinct': 1})
            short = aq.summary(report)
            self.assertEqual(short['with_same_table_probe'], 1)
            self.assertEqual(short['queue'][0]['task'], task)
            self.assertEqual(short['after_success'], {'stopped': 1})
            self.assertNotIn(PROBE, json.dumps(short))
            (work/'solver.py').write_bytes(source+b'\n')
            self.assertEqual(aq.audit(run)['status_counts'], {'invalid': 1})
            (work/'solver.py').write_bytes(source)
            (logs/'solver_allmsg.ok.attempt2.json').write_text(json.dumps(events()))
            self.assertEqual(aq.audit(run)['status_counts'], {'invalid': 1})


if __name__ == '__main__':
    unittest.main()
