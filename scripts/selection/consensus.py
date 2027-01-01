"""Select one intact table without question, task id or scoring inputs."""
from collections import Counter
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from itertools import combinations
import re


def cell(value):
    value = value.strip()
    if re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
        try:
            return Decimal(value)
        except InvalidOperation:
            pass
    return value


def signature(table):
    if not table or not table[0] or any(len(row) != len(table[0]) for row in table):
        raise ValueError("Expected a rectangular CSV with headers")
    rows = [tuple(map(cell, row)) for row in table[1:]]
    if not rows:
        # Different empty schemas must not supply evidence for one another.
        key = (None, tuple(table[0]))
        return Counter([key]), Counter([key])
    columns = Counter(frozenset(Counter(column).items()) for column in zip(*rows))
    return Counter(rows), columns


def distance(x, y):
    common = (x & y).total()
    union = x.total() + y.total() - common
    return Fraction(union - common, union) if union else Fraction(0)


def pair_costs(signatures):
    out = {}
    for i, j in combinations(signatures, 2):
        a, b = signatures[i], signatures[j]
        r, c = (distance(x, y) for x, y in zip(a, b))
        out[i, j] = out[j, i] = (r, c, r + c)
    return out


def medoid(order, costs, channel=2):
    return min(order, key=lambda i: sum(costs[i, j][channel] for j in order if i != j))


def plurality(order, groups):
    counts = Counter(groups[i] for i in order)
    winners = {g for g, n in counts.items() if n == max(counts.values())}
    return next(i for i in order if groups[i] in winners) if len(winners) == 1 else order[0]


def adaptive(order, costs):
    """Request the next candidate only until a strict majority is guaranteed."""
    if not order or len(set(order)) != len(order):
        raise ValueError("Require distinct sources")
    counts = {}
    for n, i in enumerate(order, 1):
        representative = next((j for j in counts if not costs[i, j][2]), i)
        counts[representative] = counts.get(representative, 0) + 1
        if counts[representative] * 2 > len(order):
            return representative, n
    return medoid(order, costs), len(order)
