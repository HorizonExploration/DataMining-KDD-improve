"""Regression and counterexamples. No dataset or credential needed."""
import tempfile
from pathlib import Path
import unittest

from fidelity import resolve, relation, transform
from recovery import supported
from bench import reference_air


class Fidelity(unittest.TestCase):
    def test_witness_and_order(self):
        for xs, y in [(['24/01/2025', '02/01/2025'], '2025-01-02'),
                      (['01/24/2025', '02/01/2025'], '2025-02-01')]:
            a, info = resolve(xs, 'date')
            self.assertEqual(a[1], y)
            self.assertEqual(info['witnesses'], 1)
            self.assertEqual(resolve(reversed(xs), 'date')[0], a[::-1])

    def test_no_date_invention(self):
        for xs in [['01/02/2025'], ['29/02/2023'], ['12/31/2025', '31/12/2025'],
                   ['2025-02'], ['2025-01-01 00:00:00'], ['NA', '03/24/2023']]:
            out, info = resolve(xs, 'date')
            self.assertEqual(out, xs)
            self.assertNotEqual(info['decision'], 'resolved')

    def test_chinese(self):
        self.assertEqual(resolve(['二〇二四年二月二十九日'], 'date')[0], ['2024-02-29'])
        self.assertEqual(resolve(['二〇二三年二月二十九日'], 'date')[1]['changed'], 0)

    def test_decimal(self):
        self.assertEqual(resolve(['-1,5', '', '1.012,34'], 'numeric')[0], ['-1.5', '', '1012.34'])
        self.assertEqual(resolve(['1,000', '1,200,000'], 'numeric')[0], ['1000', '1200000'])
        for xs in [['1,000'], ['1.234'], ['1,2', '1.2'], ['0003'], ['1,2,3'], ['12%']]:
            self.assertEqual(resolve(xs, 'numeric')[0], xs)

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/'raw.csv', Path(tmp)/'ready.csv'
            src.write_text('id,v,comment\n0003,"1,2",NA\n0003,"1,2",NA\n')
            transform(src, dst, {'id': 'identifier', 'v': 'numeric'})
            self.assertEqual(dst.read_text(), 'id,v,comment\n0003,1.2,NA\n0003,1.2,NA\n')
            with self.assertRaises(FileExistsError):
                transform(src, src, {'v': 'numeric'})
            with self.assertRaises(ValueError):
                transform(src, dst, {'missing': 'numeric'})

    def test_reference_sentinel(self):
        x = reference_air(['2020-01-01']*2, ['-200.0', '-200'], ['-2', '2'])
        self.assertEqual(list(x[1]), [('2020-01', 0, None)])
        self.assertFalse(x[3])

    def test_relations(self):
        a = [['id','v'], ['x','1'], ['y','2'], ['x','1']]
        self.assertEqual(relation(a, [a[0], a[2], a[1], a[3]]), 'reordered')
        self.assertEqual(relation(a, [a[0], ['x','2'], ['y','1'], a[3]]), 'broken_pairs')
        self.assertEqual(relation(a, a[:-1]), 'row_count_change')
        self.assertEqual(relation(a, [['v'],['1'],['2'],['1']]), 'projection')
        self.assertEqual(relation(a, [['v','v']]), 'ambiguous_header')
        self.assertEqual(relation(a, [['id'], ['a','b']]), 'malformed')

    def test_bijection(self):
        from source_order import align
        a = [['x','y'], ['a','1'], ['b','2']]
        src = [dict(x='a', y='1'), dict(x='b', y='2')]
        self.assertEqual(align(a, src, [7, 1])[0], [a[0], a[2], a[1]])
        self.assertEqual(align(a, src, [1, 1])[1], 'ambiguous')
        src[0]['y'], src[1]['y'] = '2', '1'
        self.assertEqual(align(a, src, [7, 1])[1], 'conflict')
        self.assertEqual(align(a[:-1], src, [1, 2])[1], 'shape')

    def test_evidence(self):
        self.assertTrue(supported('98.5', '15', '记录15，测量值为98.5。'))
        for line in ['记录115，测量值为98.5。', '记录15，测量值为198.5。',
                     '记录15，测量值为98.56。', '记录15，原报98.5，修正为100。',
                     '记录15，误报为98.5。', '记录15，98.5和98.5。']:
            self.assertFalse(supported('98.5', '15', line))


if __name__ == '__main__':
    unittest.main()
