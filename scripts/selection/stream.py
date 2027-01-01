"""Lazy task-local candidate selection. Supply already verified single tables, never scores."""
from collections import Counter
from consensus import medoid, pair_costs, signature


def choose(candidates, budget):
    """Yield no files. Return (source, original table, number consumed) for one task.

    candidates is an iterator of (distinct source identity, complete table) pairs.
    Caller owns input consistency checks and must never mix different questions.
    """
    if budget not in (3, 5):
        raise ValueError('Require a predeclared budget of three or five candidates')
    stream = iter(candidates)
    tables, signatures, first = {}, {}, {}
    counts = Counter()
    for n in range(1, budget + 1):
        try:
            source, table = next(stream)
        except StopIteration as exc:
            raise ValueError('Incomplete candidate set') from exc
        if not source or source in tables:
            raise ValueError('Require unique source identities')
        tables[source] = table
        sig = signatures[source] = signature(table)
        key = tuple(frozenset(x.items()) for x in sig)
        first.setdefault(key, source)
        counts[key] += 1
        if 2 * counts[key] > budget:
            selected = first[key]
            return selected, tables[selected], n
    selected = medoid(tuple(tables), pair_costs(signatures))
    return selected, tables[selected], budget
