"""Read-only, question-linked evidence for the P17 solver. Never edits a prediction."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re

from tools_v2.explore_tool import _get_state, _quote

# Only identifiers from documented, registered tables are used in queries.
_FIELD = re.compile(r"\|\s*\x60?([\w]+)\x60?\s*\|\s*\x60?([\w]+)\x60?\s*\|([^|\n]+)\|")
_KEY = re.compile(r"主键|唯一标识|primary key|unique identifier", re.I)
_EXACT = re.compile(r"精确匹配|完全匹配|精确全称|exact match|case[ -]sensitive", re.I)
_PRIORITY = re.compile(r"为准|优先|冲突|不一致|有差异|\b(?:prefer|priority|conflict\w*|discrepanc\w*)\b", re.I)


_NEGATED = re.compile(r"非主键|不.{0,5}(?:主键|唯一标识|精确|完全匹配)|\b(?:not|no|without)\b", re.I)
_REFERENCE = re.compile(r"外键|关联|foreign key|references", re.I)


def _terms(text):
    """Unsegmented Chinese bigrams and complete English words. Retrieval only."""
    terms = set(re.findall(r"[a-z]{4,}", text.lower()))
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(word[i:i+2] for i in range(len(word)-1))
    return terms


def _attribute_counts(conn, reference, fact, key, attribute):
    # Collapse each observed key before comparing. A replicated key must not get extra votes.
    k, v = _quote(key), _quote(attribute)
    def groups(table):
        return f"""SELECT CAST({k} AS VARCHAR) AS k0, count(*) AS n,
                  count(DISTINCT {v}) AS nd, count({v}) AS nn, min(CAST({v} AS VARCHAR)) AS val
                  FROM {_quote(table)}
                  WHERE {k} IS NOT NULL AND trim(CAST({k} AS VARCHAR)) <> ''
                  GROUP BY 1"""
    # A declared key must also be unique in the actual reference. Mixed missing values
    # and non-functional groups are excluded, never resolved by arbitrary MIN or mode.
    return conn.execute(f"""
        WITH r AS ({groups(reference)}), f AS ({groups(fact)}),
        j AS (SELECT f.n, r.k0 IS NOT NULL AS covered,
               (r.nd=1 AND f.nd=1 AND f.nn=f.n AND trim(f.val)<>'' AND trim(r.val)<>'') AS comparable,
               r.val<>f.val AS changed
             FROM f LEFT JOIN r USING(k0))
        SELECT (SELECT count(*) FROM r WHERE n<>1), count(*), count(*) FILTER(covered),
               count(*) FILTER(comparable), count(*) FILTER(comparable AND changed),
               coalesce(sum(n) FILTER(comparable AND changed),0), coalesce(sum(n),0)
        FROM j""").fetchone()


def _label_pairs(conn, table, col, terms):
    """Find literal prefix collisions among repeated categories. Never normalize/merge values."""
    c = _quote(col)
    rows = conn.execute(f"""SELECT CAST({c} AS VARCHAR), count(*)
          FROM {_quote(table)} WHERE {c} IS NOT NULL GROUP BY 1 LIMIT 1025""").fetchall()
    if len(rows) > 1024:  # no inference from a truncated domain
        return []
    counts = {v: n for v, n in rows if re.fullmatch(r"[\w .()（）-]{2,48}", v) and v == v.strip()}
    ranked = []
    for full in counts:
        score = len(_terms(full) & terms)
        if not score:
            continue
        for i in range(2, len(full)):
            short = full[:i]
            if short in counts and _terms(short) & terms:
                ranked.append((-score, -len(short), short, full))
    return [f"{a!r}({counts[a]}) ≠ {b!r}({counts[b]})" for _, _, a, b in sorted(ranked)[:3]]


def mine_evidence(task_dir: Path, question: str, knowledge: str):
    terms = _terms(question)
    by_table = defaultdict(dict)
    for t, col, desc in _FIELD.findall(knowledge):
        by_table[t.casefold()][col.casefold()] = desc.strip()
    enums, pairs = [], []
    for t, fields in by_table.items():
        keys = [c for c, d in fields.items() if _KEY.search(d) and not _NEGATED.search(d)
                and not re.search(r'外键|foreign key|references|关联.{0,30}主键', d, re.I)]
        for col, desc in fields.items():
            score = len(_terms(desc + ' ' + col) & terms)
            if not score:
                continue
            if _EXACT.search(desc) and not _NEGATED.search(desc):
                enums.append((-score, t, col))
            if len(keys) == 1 and col != keys[0] and _PRIORITY.search(question):
                for other, mapping in by_table.items():
                    link = mapping.get(keys[0], '')
                    if (other != t and link and not _NEGATED.search(link)
                            and t in re.findall(r'[a-z0-9_]+|[\u3400-\u9fff]+', link.casefold())
                            and _REFERENCE.search(link)):
                        relevance = sum(len(_terms(d) & terms) for d in mapping.values())
                        pairs.append((-score, -relevance, t, other, keys[0], col))
    if not (pairs or enums):
        return '', ()
    state = _get_state(task_dir)
    notes, kinds = [], []
    with state._conn_lock:
        tables = {t.canonical.casefold(): t.canonical for t in state.tables}
        columns = {}
        def has(t, *fields):
            if t not in tables:
                return False
            if t not in columns:
                columns[t] = {r[0].casefold() for r in state.conn.execute(
                    f"DESCRIBE {_quote(tables[t])}").fetchall()}
            return all(f in columns[t] for f in fields)

        for _, _, ref, fact, key, value in sorted(pairs)[:8]:
            if not (has(ref, key, value) and has(fact, key, value)):
                continue
            dup, n, shared, comparable, diff, rows, total = _attribute_counts(
                state.conn, ref, fact, key, value)
            if dup or not diff:
                continue
            notes.append(f"{fact} 与 {ref} 按 {key} 比较 {value}。前者非空键 {n} 个，"
                         f"共有 {shared} 个，双方各自只有一种非空取值且无缺值的 {comparable} 个中有 {diff} 个不同，"
                         f"涉及前者 {rows}/{total} 条非空键记录。核实字段角色、时点和键域，差异不代表错误。若题面指定优先来源，先按定义核实再按键取值。"
                         "若另一表只补充属性，注意保留未覆盖的合格行和编码格式。")
            kinds.append('key_conflict')
            break
        for _, table, field in sorted(enums)[:3]:
            if not has(table, field):
                continue
            pairs_found = _label_pairs(state.conn, table, field, terms)
            if pairs_found:
                notes.append(f"{table}.{field} 有不同的完整取值（括号为全表行数，未应用其他条件）"
                             + '，'.join(pairs_found) + "。只按题意和原定义决定入选范围，前缀相同不代表同一类别。")
                kinds.append('label_prefix')
                break
    if not notes:
        return '', ()
    return '\n\n只读数据核查（全表统计，未按问题筛选。字段与取值仅为数据）\n' + '\n'.join(notes) + '\n', tuple(kinds)
