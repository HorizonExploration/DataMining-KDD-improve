"""Executable minimal output contract extractor and persistence (S1-01).

Extracts answer shape, target columns, granularity, duplicate/null/sort/ranking/negation
requirements from task question, knowledge, and optional Solver annotations without
adding extra LLM requests. Unknown requirements remain explicitly ``unknown``.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from tools_v2.artifact_cache import atomic_json

CONTRACT_SCHEMA_VERSION = 1

ANSWER_TYPES = (
    'scalar_count',
    'entity_list',
    'raw_records',
    'grouped_agg',
    'ranked_list',
    'unknown',
)
GRANULARITIES = ('scalar', 'entity', 'record', 'group', 'unknown')


@dataclass
class ConditionSpec:
    kind: str  # e.g. 'negation', 'filter', 'time_window'
    column_hint: str = ''
    operator: str = ''
    value_hint: str = ''
    allow_unknown: bool | None = None
    evidence: str = ''


@dataclass
class ColumnRequirement:
    name: str
    role: str = 'target'  # target | auxiliary | entity_key | sort_key
    data_type: str = 'unknown'  # string | integer | float | date | datetime | boolean | unknown
    evidence: str = ''


@dataclass
class OutputContract:
    schema_version: int = CONTRACT_SCHEMA_VERSION
    task_id: str = ''
    answer_type: str = 'unknown'
    granularity: str = 'unknown'
    target_columns: list[ColumnRequirement] = field(default_factory=list)
    auxiliary_columns: list[str] = field(default_factory=list)
    auxiliary_allowed: bool | None = None
    allow_duplicates: bool | None = None
    keep_nulls: bool | None = None
    preserve_number_format: bool = False
    sort_spec: list[dict[str, str]] = field(default_factory=list)
    top_n: int | None = None
    keep_ties: bool | None = None
    negation_filters: list[ConditionSpec] = field(default_factory=list)
    evidence_snippets: list[str] = field(default_factory=list)
    unknown_items: list[str] = field(default_factory=list)
    revision: int = 1
    source: str = 'question_rules'

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'OutputContract':
        tcols = [
            ColumnRequirement(**item) if isinstance(item, dict) else ColumnRequirement(name=str(item))
            for item in data.get('target_columns', [])
        ]
        negs = [
            ConditionSpec(**item) if isinstance(item, dict) else ConditionSpec(kind='negation', evidence=str(item))
            for item in data.get('negation_filters', [])
        ]
        return cls(
            schema_version=int(data.get('schema_version', CONTRACT_SCHEMA_VERSION)),
            task_id=str(data.get('task_id', '')),
            answer_type=str(data.get('answer_type', 'unknown')),
            granularity=str(data.get('granularity', 'unknown')),
            target_columns=tcols,
            auxiliary_columns=[str(x) for x in data.get('auxiliary_columns', [])],
            auxiliary_allowed=data.get('auxiliary_allowed'),
            allow_duplicates=data.get('allow_duplicates'),
            keep_nulls=data.get('keep_nulls'),
            preserve_number_format=bool(data.get('preserve_number_format', False)),
            sort_spec=list(data.get('sort_spec', [])),
            top_n=data.get('top_n'),
            keep_ties=data.get('keep_ties'),
            negation_filters=negs,
            evidence_snippets=[str(x) for x in data.get('evidence_snippets', [])],
            unknown_items=[str(x) for x in data.get('unknown_items', [])],
            revision=int(data.get('revision', 1)),
            source=str(data.get('source', 'question_rules')),
        )


_CN_NUM = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}


def _parse_small_int(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        return int(token)
    if token in _CN_NUM:
        return _CN_NUM[token]
    return None


def _extract_top_n(text: str) -> tuple[int | None, str]:
    patterns = [
        r'(?i)\btop\s*(\d+)\b',
        r'(?i)\bfirst\s+(\d+)\b',
        r'(?i)\b(\d+)\s+(?:highest|lowest|largest|smallest|fastest|slowest|earliest|latest)\b',
        r'前\s*(\d+|[一二两三四五六七八九十])\s*(?:条|个|家|只|名|位|笔|项|行)',
        r'排名前\s*(\d+|[一二两三四五六七八九十])',
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            n = _parse_small_int(m.group(1))
            if n is not None and n > 0:
                return n, m.group(0)
    paired_extremes = re.search(
        r'(?i)\b(?:maximum\s+and\s+minimum|max\s+and\s+min|minimum\s+and\s+maximum|min\s+and\s+max|'
        r'highest\s+and\s+lowest|lowest\s+and\s+highest|largest\s+and\s+smallest|smallest\s+and\s+largest)\b'
        r'|最大值[和与及、]最小值|最小值[和与及、]最大值|最高[和与及、]最低|最低[和与及、]最高|最大[和与及、]最小',
        text,
    )
    if paired_extremes:
        return None, ''
    if re.search(r'(?i)\b(?:highest|lowest|maximum|minimum|fastest|slowest|earliest|latest)\b|最高|最低|最大|最小|最快|最慢|最早|最晚', text):
        m = re.search(r'(?i)\b(?:highest|lowest|maximum|minimum|fastest|slowest|earliest|latest)\b|最高|最低|最大|最小|最快|最慢|最早|最晚', text)
        return 1, m.group(0) if m else ''
    return None, ''


def _extract_only_list_columns(text: str) -> tuple[list[str], list[str]]:
    cols: list[str] = []
    ev: list[str] = []
    # Explicit English / Chinese "only list/output/return/show X" patterns
    en_m = re.search(r'(?i)\b(?:only\s+(?:list|output|return|show|include|display)|just\s+(?:list|output|return|show))\s+([^.;\n]+)', text)
    if en_m:
        ev.append(en_m.group(0).strip())
        raw = en_m.group(1)
        parts = re.split(r'\s*(?:,|and|&)\s*', raw)
        for p in parts:
            p = re.sub(r'(?i)^the\s+', '', p).strip(' ."\'`')
            if p and len(p) <= 48:
                cols.append(p)
    cn_m = re.search(r'(?:只|仅)(?:列出|列|输出|返回|展示|显示|保留)([^。；\n]+)', text)
    if cn_m:
        ev.append(cn_m.group(0).strip())
        raw = cn_m.group(1)
        for stop in ('，允许', ',允许', '，不允许', '，并', '，按'):
            if stop in raw:
                raw = raw.split(stop, 1)[0]
        parts = re.split(r'[、,，和及与]', raw)
        for p in parts:
            p = p.strip(' 。"\'`')
            if p and len(p) <= 48:
                cols.append(p)
    return cols, ev


def _extract_negation_filters(text: str) -> list[ConditionSpec]:
    specs: list[ConditionSpec] = []
    patterns = [
        r'(?i)\b(?:(?:not|excluding|except|without|never|neither)\s+|non[-\s])[^,.;\n]{1,60}',
        r'(?:非|不是|不包括|排除|不含|未曾|并非|除了)[^，。；\n]{1,40}',
    ]
    allow_unknown = None
    if re.search(r'(?i)\b(?:including\s+(?:unknown|missing|null|unspecified)|or\s+unknown)\b|包含未知|含缺失|含空值', text):
        allow_unknown = True
    for pat in patterns:
        for m in re.finditer(pat, text):
            snippet = m.group(0).strip()
            specs.append(ConditionSpec(
                kind='negation',
                operator='NOT_IN_OR_NEQ',
                value_hint=snippet,
                allow_unknown=allow_unknown,
                evidence=snippet,
            ))
    for m in re.finditer(
        r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_\u4e00-\u9fff]*)\s*(!=|<>|\bis\s+not\b)\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_][A-Za-z0-9_\-]*))",
        text,
        re.I,
    ):
        col = m.group(1).strip().lower()
        val = (m.group(3) or m.group(4) or m.group(5) or '').strip()
        snippet = m.group(0).strip()
        specs.append(ConditionSpec(
            kind='negation',
            column_hint=col,
            operator='!=',
            value_hint=val,
            allow_unknown=allow_unknown,
            evidence=snippet,
        ))
    return specs


def parse_solver_contract_annotations(solver_code: str) -> dict[str, Any]:
    """Parse optional structured `# @contract ...` JSON/key-value hints inside solver.py."""
    if not solver_code:
        return {}
    for line in solver_code.splitlines():
        s = line.strip()
        if s.startswith('# @contract'):
            body = s[len('# @contract'):].strip()
            if body.startswith('{'):
                try:
                    parsed = json.loads(body)
                    if isinstance(parsed, dict):
                        return parsed
                except ValueError:
                    pass
    return {}


def extract_minimal_contract(
    question: str,
    knowledge: str = '',
    task_id: str = '',
    explicit_spec: dict[str, Any] | None = None,
) -> OutputContract:
    """Deterministically extract minimal executable output contract from question & knowledge."""
    text = (question or '').strip()
    full_text = f'{text}\n{knowledge or ""}'.strip()
    snippets: list[str] = []
    unknowns: list[str] = []

    # 1. Explicit duplicates & null preferences
    allow_duplicates: bool | None = None
    if re.search(r'(?i)\b(?:allow(?:ing)?\s+duplicates?|keep\s+duplicates?|do\s+not\s+deduplicate|record[-\s]level)\b|允许重复|保留重复|不去重', text):
        allow_duplicates = True
        m = re.search(r'(?i)\b(?:allow(?:ing)?\s+duplicates?|keep\s+duplicates?|do\s+not\s+deduplicate|record[-\s]level)\b|允许重复|保留重复|不去重', text)
        if m:
            snippets.append(m.group(0))
    elif re.search(r'(?i)\b(?:distinct|unique|deduplicate|without\s+duplicates)\b|去重|不重复|唯一', text):
        allow_duplicates = False
        m = re.search(r'(?i)\b(?:distinct|unique|deduplicate|without\s+duplicates)\b|去重|不重复|唯一', text)
        if m:
            snippets.append(m.group(0))

    keep_nulls: bool | None = None
    if re.search(r'(?i)\b(?:keep\s+nulls?|include\s+nulls?|retain\s+missing)\b|保留空值|保留NULL', full_text):
        keep_nulls = True
    elif re.search(r'(?i)\b(?:exclude\s+nulls?|drop\s+nulls?|non-null\s+only)\b|过滤空值|排除NULL|排除空值', text):
        keep_nulls = False

    # 2. Grouping & Ranking & Count & Entity & Raw record classification
    has_group = bool(re.search(
        r'(?i)\b(?:(?:for|to|by|of)\s+each|per\s+(?:year|month|day|company|fund|store|category|group|entity|shareholder|patient|customer|manager)|grouped\s+by|by\s+(?:each|category|group|year|type))\b'
        r'|按.{1,16}(?:分组|统计|汇总)|各.{1,12}(?:的|数量|总数|均值|总额)|每个.{1,12}(?:的|数量|次数)',
        text,
    ))
    has_explicit_count = bool(re.search(
        r'(?i)\b(?:how\s+many|count\s+of|total\s+number\s+of|what\s+is\s+the\s+number\s+of)\b'
        r'|(?:一共|共有|总共)?(?:有多少|多少(?:个|家|条|次|只|名|笔|项)|有?几(?:个|家|条|次|只|名|笔|项)|数量|总数|总次数|个数|次数)',
        text,
    ))
    has_duration_or_measure_how_many = bool(re.search(
        r'(?i)\b(?:how\s+many|number\s+of)\s+(?:(?:distinct|unique|total|calendar|business|working|trading)\s+)*'
        r'(?:days?|weeks?|months?|years?|hours?|minutes?|seconds?|milliseconds?|'
        r'shares?|dollars?|yuan|rmb|percent|percentage\s+points?|basis\s+points?|bps|points?|meters?|km|kg|mg|ml)\b'
        r'|(?:相差|间隔|持续|历时)?(?:多少|几)(?:个)?(?:天|日|周|个月|月|年|小时|分钟|秒|元|万元|亿元|股|万股|亿股|%|个百分点)',
        text,
    ))
    has_countable_entity_phrase = bool(re.search(
        r'(?i)\b(?:how\s+many\s+(?:distinct\s+|unique\s+|total\s+)?'
        r'(?:records?|rows?|companies?|funds?|entities?|transactions?|patients?|stays?|visits?|filings?|times?|events?|items?|products?|stores?|managers?|shareholders?|stocks?)|'
        r'count\s+of\s+(?:records?|rows?|entities?))\b'
        r'|(?:多少|几)(?:条|家|个|只|名|笔|项|次)(?:记录|公司|基金|交易|病人|患者|机构|股票|经理)',
        text,
    ))
    has_loose_number_of = (
        bool(re.search(r'(?i)\bnumber\s+of\b', text))
        and not re.search(r'(?i)\b(?:what\s+are\s+the\b.*\bnumber\s+of|actual\s+and\s+expected\s+number\s+of)\b', text)
    )
    has_count = has_explicit_count or has_loose_number_of
    if has_duration_or_measure_how_many and not has_countable_entity_phrase:
        has_count = False
    top_n, top_ev = _extract_top_n(text)
    if top_ev:
        snippets.append(top_ev)

    has_entity_list = bool(re.search(
        r'(?i)\b(?:which|what)\s+(?:companies|funds|entities|stores|hospitals|patients|products|stocks|managers|organizations)\b'
        r'|\b(?:find|list|identify|show)\s+all\s+(?:[\w-]+\s+){0,3}(?:companies|funds|entities|stores|hospitals|patients|products|stocks|managers|organizations)\b'
        r'|哪些(?:公司|基金|机构|门店|医院|产品|股票|经理|实体|主体|人|地区)',
        text,
    ))
    has_raw_records = bool(re.search(
        r'(?i)\b(?:show|retrieve|list|display)\s+(?:all\s+)?(?:the\s+)?(?:records|rows|transactions|values|metrics|data|entries)\b'
        r'|(?:列出|展示|查询|获取|检索)(?:所有|全部)?(?:记录|明细|交易|数据|数值|指标)',
        text,
    ))

    answer_type = 'unknown'
    granularity = 'unknown'

    if top_n is not None and not has_count:
        answer_type = 'ranked_list'
        if re.search(r'条(?:交易|记录|明细)|records|transactions|rows', text, re.I):
            granularity = 'record'
            if allow_duplicates is None:
                allow_duplicates = True
        elif has_entity_list or re.search(r'(?i)companies|funds|stores|entities|家|名|公司|基金|门店', text):
            granularity = 'entity'
        else:
            granularity = 'record' if allow_duplicates is True else 'unknown'
    elif has_count and not has_group:
        answer_type = 'scalar_count'
        granularity = 'scalar'
    elif has_group:
        answer_type = 'grouped_agg'
        granularity = 'group'
    elif has_entity_list and not has_raw_records:
        answer_type = 'entity_list'
        granularity = 'entity'
        if allow_duplicates is None:
            allow_duplicates = False
    elif has_raw_records:
        answer_type = 'raw_records'
        granularity = 'record'
        if allow_duplicates is None:
            allow_duplicates = True
        if keep_nulls is None:
            keep_nulls = True

    # 3. Ties handling
    keep_ties: bool | None = None
    if top_n is not None:
        if re.search(r'(?i)\b(?:the\s+one|exactly\s+\d+|strictly\s+top|only\s+one)\b|仅取一条|严格前', text):
            keep_ties = False
        else:
            keep_ties = True

    # 4. Only-list target columns & auxiliary allowance
    only_cols, col_ev = _extract_only_list_columns(text)
    snippets.extend(col_ev)
    target_cols = [ColumnRequirement(name=c, role='target', evidence=col_ev[0] if col_ev else '') for c in only_cols]
    auxiliary_allowed: bool | None = False if only_cols else None

    if answer_type == 'scalar_count' and not target_cols:
        auxiliary_allowed = False

    # 5. Negation filters
    neg_filters = _extract_negation_filters(text)
    for nf in neg_filters:
        snippets.append(nf.evidence)

    if answer_type == 'unknown':
        unknowns.append('answer_type')
    if granularity == 'unknown':
        unknowns.append('granularity')
    if not target_cols and answer_type != 'scalar_count':
        unknowns.append('target_columns')

    contract = OutputContract(
        task_id=task_id,
        answer_type=answer_type,
        granularity=granularity,
        target_columns=target_cols,
        auxiliary_allowed=auxiliary_allowed,
        allow_duplicates=allow_duplicates,
        keep_nulls=keep_nulls,
        preserve_number_format=_preserve_number_format(text),
        top_n=top_n,
        keep_ties=keep_ties,
        negation_filters=neg_filters,
        evidence_snippets=list(dict.fromkeys(s for s in snippets if s)),
        unknown_items=unknowns,
        revision=1,
        source='question_rules',
    )

    if explicit_spec:
        contract = merge_explicit_spec(contract, explicit_spec)
    return contract


def _preserve_number_format(text: str) -> bool:
    for clause in re.split(r'[，。；,;\n]', text):
        if re.search(r'(?i)\b(?:without|omit|remove|no|not)\b|不要|无需|不带|不含|去掉|去除|禁止', clause):
            continue
        if re.search(r'(?i)\b(?:with\s+(?:units?|commas)|formatted\s+as|thousands?\s+separators?|'
                     r'(?:original|displayed)\s+format)\b|带单位|含单位|千分位|逗号分隔|保留原格式', clause):
            return True
    return False


def render_projection_hint(contract: OutputContract) -> str:
    parts = [
        '\n\n## 输出投影与格式检查\n'
        '- 严格只输出题面明确索要的目标列：排序依据（Top-N/最高/最低/最频繁的指标值或排名）、'
        '筛选条件列（阈值、日期范围、类别）以及内部编码/主键（如 ICD9_CODE、SecuCode、InnerCode）'
        '仅放进 WHERE/ORDER BY/GROUP BY/CTE，除非题面显式要求返回该列，否则不要放进最终 SELECT。\n'
        '- 数值结果按题意统一单位，默认输出纯数字。明确要求保留格式时遵从题面。文本编码、前导零和日期保持原意。\n'
        '- 整体极值或统计汇总直接输出所求指标，分组汇总每组一行。只在明确要求时附带明细。'
        '日期间隔计算日期差，金额和份额按指标计算，不用记录数代替。\n'
        '- 英文是非题输出规范：英文是非问句（如 Was/Is/Are/Did/Does/Has/Have ...?）'
        "统一输出标准首字母大写的 'Yes' 或 'No'（不要输出 'True'/'False' 或全小写 'yes'/'no'）。\n"
    ]
    if contract.answer_type == 'entity_list' or (contract.answer_type == 'ranked_list' and contract.granularity == 'entity'):
        parts.append(
            '\n## 实体名单输出检查\n'
            '- 仅要求实体名单时，返回指定的名称或标识。明确要求多个字段时逐项保留，不附带额外排序或筛选列。\n'
            '- 在中资金融/证券/公募基金库中，若同表或关联主表同时存在法定全称（如 `ChiName`/`中文名称`）与市场简称'
            '（如 `SecuAbbr`/`ChiNameAbbr`/`证券简称`/`基金简称`/`公司简称`），且题面未明确要求“全称/full legal name”时，'
            '须核对同域主表与表结构，不要盲目默认输出冗长法定全称或混用不同表的名称列。\n'
            '- 否定条件遇到空值要逐条检查同一实体的其他资料，只有明确证据或题意允许才纳入，不能仅凭缺失推断。'
            '按实体键判断重复，保留不同实体之间的并列。核对最终 CSV 列数后再结束。\n'
        )
    return ''.join(parts)


def render_logic_guardrail_hint() -> str:
    """Render concise universal SQL correctness guardrails when 'logic' is enabled."""
    return (
        '\n\n## 逻辑与连接保真检查\n'
        '- JOIN 行数保真：主表与较小维度表/文档抽取表做 JOIN 前，先用 explore_data 核对主表行数与 JOIN 后行数；'
        '除非题面明确限定“仅保留在另一表中存在的记录”，否则不要用 INNER JOIN 静默丢弃主表大部分行（补全展示字段或对外代码优先用 LEFT JOIN + COALESCE）。\n'
        '- 否定筛选先核实 NULL 的语义。要求已知值时显式排空，仅当题意允许未知值时才用 COALESCE 将其纳入。\n'
        '- 明确数值筛选：对文本型数值列要求“有明确数值”时，'
        "使用 TRY_CAST(REPLACE(TRIM(col), ',', '') AS DOUBLE) IS NOT NULL，同时过滤空串与 'approximately ...' 等非数值描述。\n"
        '- 批量聚合优先：需要按实体/省份/类别分组计数时，必须用一条 SQL `JOIN`/`GROUP BY` 完成，'
        '避免逐个枚举。先完成可执行的 `solver.py` 并用 `run_solver` 验证，再针对错误补查。\n'
    )


def merge_explicit_spec(contract: OutputContract, spec: dict[str, Any]) -> OutputContract:
    """Overlay explicit structured solver/caller spec onto rule-extracted contract."""
    data = contract.to_dict()
    if spec.get('answer_type') in ANSWER_TYPES:
        data['answer_type'] = spec['answer_type']
    if spec.get('granularity') in GRANULARITIES:
        data['granularity'] = spec['granularity']
    if isinstance(spec.get('target_columns'), list) and spec['target_columns']:
        data['target_columns'] = [
            item if isinstance(item, dict) else {'name': str(item), 'role': 'target', 'evidence': 'solver_spec'}
            for item in spec['target_columns']
        ]
    if isinstance(spec.get('auxiliary_columns'), list):
        data['auxiliary_columns'] = [str(x) for x in spec['auxiliary_columns']]
    for k in ('auxiliary_allowed', 'allow_duplicates', 'keep_nulls', 'top_n', 'keep_ties'):
        if k in spec and spec[k] is not None:
            data[k] = spec[k]
    if isinstance(spec.get('sort_spec'), list):
        data['sort_spec'] = spec['sort_spec']
    data['revision'] = int(data.get('revision', 1)) + 1
    data['source'] = f"{contract.source}+explicit"
    unknowns = []
    if data['answer_type'] == 'unknown':
        unknowns.append('answer_type')
    if data['granularity'] == 'unknown':
        unknowns.append('granularity')
    if not data['target_columns'] and data['answer_type'] != 'scalar_count':
        unknowns.append('target_columns')
    data['unknown_items'] = unknowns
    return OutputContract.from_dict(data)


TECHNICAL_AUX_TOKENS = frozenset({
    'recordid',
    'entitykey',
    'sortkey',
    'rank',
    'rownum',
    'rn',
})


def normalize_column_token(name: str) -> str:
    """Normalize a column header to a lowercase alphanumeric/CJK token."""
    return re.sub(r'[\s_\-()（）%]+', '', str(name).strip()).lower()


def is_technical_aux_column(col: str) -> bool:
    """Return True only for pure technical helper columns (record_id, _sort_key, etc.)."""
    raw = str(col).strip().lower()
    if raw in {'record_id', '_record_id', '_entity_key', 'entity_key', '_sort_key', 'sort_key', '_rank', '_row_num', '_rn'}:
        return True
    return normalize_column_token(raw) in TECHNICAL_AUX_TOKENS


def column_semantic_role(col: str) -> str:
    """Classify a column header into a coarse semantic role without hardcoding task IDs."""
    tok = normalize_column_token(col)
    if not tok:
        return 'other'
    if tok in {'recordid', 'recid'}:
        return 'record_id'
    if tok in {'secuabbr', 'tradeabbr', 'tradingabbr', '证券简称', '基金简称', '交易简称', 'fundabbr', 'companyabbr', '公司简称'}:
        return 'trading_abbr'
    if tok in {'chinameabbr', '基金中文简称', '中文简称', '中文名称缩写', '公司中文简称', 'fundshortname', 'shortname'}:
        return 'short_name'
    if tok in {'chiname', '基金中文名称', '中文名称', '公司中文名称', '公司全称', '基金全称', 'fundfullname', 'fullname', 'companyname', 'longtitle', 'fullterm'}:
        return 'full_name'
    if tok in {'secucode', 'securitycode', 'fundcode', 'companycode', 'innercode', 'icd9code', '证券代码', '基金代码', '公司代码', '代码', '编码', '序号', '编号'} or tok.endswith('code'):
        return 'code'
    if tok in {'n', 'cnt', 'count', 'recordcount', 'totalcount'} or re.search(r'(?:cnt|count|次数|数量)$', tok):
        return 'count'
    if re.search(r'enddate|reportdate|reportingdate|截止日期|报告[日期]|date$', tok):
        return 'date'
    return 'other'


def requested_column_semantics(question: str) -> set[str]:
    """Identify column semantic roles explicitly requested by the question text."""
    q = (question or '').strip()
    if not q:
        return set()
    roles: set[str] = set()
    if re.search(
        r'中文简称|基金中文简称|公司中文简称|中文名称缩写|中文缩写|缩写|\bchinese\s+(?:short\s+name|abbreviation)\b|\bchi\s*name\s*abbr\b',
        q,
        re.I,
    ):
        roles.add('short_name')
    if re.search(
        r'证券简称|基金简称|交易简称|公司简称|\btrading\s+abbr|\bsecu\s*abbr|\bsecurity\s+abbr|\bfund\s+abbr|\bshort\s+name\b',
        q,
        re.I,
    ):
        roles.add('trading_abbr')
    if re.search(
        r'全称|中文名称|中文全称|完整名称|\bfull\s+(?:legal\s+)?name\b|\bfull\s+term\b',
        q,
        re.I,
    ):
        roles.add('full_name')
    if re.search(
        r'代码|编码|编号|序号|\bcodes?\b|\bticker\b|\bsymbol\b|\bidentifier\b|\brecord_?id\b',
        q,
        re.I,
    ):
        roles.add('code')
    if re.search(
        r'次数|数量|总数|个数|几(?:次|笔|个|家|条)|多少(?:次|条|个|家)|\bhow\s+many\b|\bcounts?\b|\bfrequency\b',
        q,
        re.I,
    ):
        roles.add('count')
    return roles


def question_requests_multiple_outputs(question: str) -> bool:
    """Return True when the question explicitly requests multiple distinct output columns/attributes."""
    q = (question or '').strip()
    if not q:
        return False
    roles = requested_column_semantics(q)
    if len(roles & {'short_name', 'trading_abbr', 'full_name', 'code'}) >= 2:
        return True
    # English additive conjunctions requesting extra output attributes
    if re.search(
        r'(?i)\b(?:plus|as\s+well\s+as|along\s+with|together\s+with|and\s+(?:their|its)|with\s+(?:their|its))\b',
        q,
    ):
        return True
    if re.search(
        r'(?i)\b(?:return|list|show|give|output|display|provide|include|report)\b[^?.!\n]{1,90}'
        r'\b(?:and|&)\b[^?.!\n]{1,70}'
        r'\b(?:returns?|rates?|amounts?|values?|objectives?|targets?|codes?|names?|abbreviations?|dates?|periods?|ratios?|counts?|assets?|liabilities?|types?|categories?|titles?|prices?|revenues?|profits?|shares?|growth|margins?|scores?)\b',
        q,
    ):
        # Avoid false trigger on "return ... maximum and minimum" or "list ... records with X and Y"
        if not re.search(r'(?i)\b(?:with|where|whose|having|that\s+have)\b[^?.!\n]{1,60}\band\b', q):
            return True
    if re.search(r'(?i)\b(?:and\s+)?give\s+(?:the|their)\s+[a-z][a-z\s]{2,40}\b', q):
        return True
    # Chinese multi-column conjunctions in output clauses
    if re.search(
        r'(?:列出|返回|输出|展示|给出|显示|查询|提供)[^。？！\n]{1,40}(?:[和及与、]|以及)[^。？！\n]{1,35}'
        r'(?:简称|名称|全称|代码|编号|回报率|收益率|金额|数值|比例|投资目标|目标|日期|报告期|资产|负债|增长率|数量|次数|类型|方式|省份|地区|经理)',
        q,
    ):
        return True
    if re.search(r'(?:并|同时|以及|附带)(?:列出|返回|输出|展示|给出|说明|提供)', q):
        return True
    return False


def protected_column_indices(
    question: str,
    headers: list[str],
    contract: OutputContract | None = None,
) -> set[int]:
    """Return 0-based column indices that must be protected from accidental projection removal."""
    q = (question or '').strip()
    q_low = q.lower()
    protected: set[int] = set()
    roles = requested_column_semantics(q)
    multi = question_requests_multiple_outputs(q)
    explicit_targets = {
        normalize_column_token(c.name)
        for c in (contract.target_columns if contract is not None else [])
        if c.role in ('target', '') and normalize_column_token(c.name)
    }

    for idx, raw_col in enumerate(headers):
        tok = normalize_column_token(raw_col)
        role = column_semantic_role(raw_col)
        if tok in explicit_targets:
            protected.add(idx)
            continue
        if role == 'record_id':
            if re.search(r'(?i)\brecord_?id\b|\bidentifier\b|记录号|序号|编号', q):
                protected.add(idx)
            continue
        if role in roles:
            protected.add(idx)
            continue
        # Protect any non-technical attribute column when question explicitly requests multiple outputs
        # (excluding clearly unrequested ranking count/code helpers unless requested)
        if multi and not is_technical_aux_column(raw_col) and role not in ('code', 'count'):
            protected.add(idx)
            continue
        # Protect a column whose substantive English/CJK header words appear directly in an output clause
        words = [w for w in re.split(r'[\s_\-()（）]+', str(raw_col).strip().lower()) if len(w) >= 4]
        if words and role == 'other':
            if any(re.search(rf'(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])', q_low) for w in words):
                # Only protect if the word appears in an output verb / conjunction context, not pure filter
                if multi or re.search(rf'(?i)\b(?:return|list|show|give|output|display|include|plus)\b[^?.!\n]{{0,80}}{re.escape(words[-1])}', q_low):
                    protected.add(idx)
    return protected


def save_requirements(
    log_dir: Path,
    contract: OutputContract,
    attempt: int = 1,
    task_identity: str = '',
) -> Path:
    """Atomically write temp/logs/<task>/requirements.json."""
    out_path = log_dir / 'requirements.json'
    payload = contract.to_dict()
    payload.update({
        'attempt': int(attempt),
        'task_identity': task_identity,
        'saved_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
    })
    atomic_json(out_path, payload)
    return out_path
