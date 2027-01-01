import unittest
from itertools import product
from consensus import adaptive, medoid, pair_costs, plurality, signature


def table(*rows):
    return [['A','B'], *rows]


class Tests(unittest.TestCase):
    def test_associations(self):
        one = signature(table(['1','a'],['2','b']))
        swapped = signature(table(['2','b'],['1','a']))
        broken = signature(table(['1','b'],['2','a']))
        self.assertEqual(one, swapped)
        self.assertEqual(one[1], broken[1])
        self.assertNotEqual(one[0], broken[0])

    def test_ids(self):
        self.assertNotEqual(signature([['id'],['001']]), signature([['id'],['1']]))
        self.assertEqual(signature([['v'],['1.0']]), signature([['v'],['1']]))
        self.assertNotEqual(signature([['v'],['NA']]), signature([['v'],['']]))

    def test_repeats(self):
        self.assertNotEqual(signature([['v'],['1'],['1']]), signature([['v'],['1']]))
        self.assertNotEqual(signature([['v','v'],['1','1']]), signature([['v'],['1']]))

    def test_invalid(self):
        for t in ([],[[]],[['a'],['1','2']]):
            with self.assertRaises(ValueError):
                signature(t)
        for order in ([],[1,1]):
            with self.assertRaises(ValueError):
                adaptive(order,{})

    def test_prefix_only(self):
        costs = pair_costs({i:signature([['a'],['a']]) for i in range(3)})
        self.assertEqual(adaptive([0,1,2,3,4],costs),(0,3))
        self.assertEqual(adaptive([0,1,2],costs),(0,2))

    def test_stream(self):
        from stream import choose
        t = table(['a','b'])
        def source():
            yield 'x', t
            yield 'y', table(['a','b'])
            self.fail('unexpected extra read')
        selected, result, used = choose(source(),3)
        self.assertEqual((selected, used),('x',2))
        self.assertIs(result,t)
        for bad in ([], [('x',t),('x',t)], [('x',t)]):
            with self.assertRaises(ValueError):
                choose(bad,3)
        with self.assertRaises(ValueError):
            choose([],4)
        other = table(['b','a'])
        self.assertEqual(choose([('x',t),('y',other),('z',other)],3), ('y',other,3))

    def test_tie(self):
        self.assertEqual(plurality([0,1,2,3,4],list('abbcc')),0)
        self.assertEqual(plurality([0,1,2,3,4],list('abbcd')),1)

    def test_exhaustive(self):
        a,b,c = ['1','x'], ['2','y'], ['3','x']
        data = [signature(t) for t in [table(a,b),table(c,b),table(a,a),[['z'],['1']],table()]]
        lookup = pair_costs(dict(enumerate(data)))
        for k in (3,5):
            for seq in product(range(len(data)),repeat=k):
                costs = {(i,j):lookup.get((v,w),(0,0,0)) for i,v in enumerate(seq) for j,w in enumerate(seq)}
                self.assertEqual(adaptive(range(k),costs)[0], medoid(range(k),costs))


if __name__ == '__main__':
    unittest.main()
