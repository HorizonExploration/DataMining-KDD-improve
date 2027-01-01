"""Question and column semantics for deterministic offline refinement."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class OutputContract:
    answer_type: str
    granularity: str
    target_columns: tuple[str, ...]
    allow_duplicates: bool | None
    top_n: int | None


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


def _strip_sort_clauses(text: str) -> str:
    """Remove pure ordering/sorting clauses so sort keys are not misread as requested outputs."""
    out = re.sub(r'(?i)\bin\s+(?:ascending|descending)\s+[^.;,\n]+?\s+order\b', ' ', text)
    out = re.sub(r'(?i)\b(?:ordered|sorted)\s+by\s+[^.;,\n]+', ' ', out)
    out = re.sub(r'按[^，。；\n]{1,24}?(?:升序|降序|从早到晚|从晚到早|从高到低|从低到高|排序)', ' ', out)
    return out


def _extract_sort_clauses(text: str) -> list[tuple[str, str]]:
    """Return list of (direction, phrase) for explicit sort clauses ('asc'/'desc'/'any')."""
    clauses: list[tuple[str, str]] = []
    for m in re.finditer(r'(?i)\bin\s+(ascending|descending)\s+([^.;,\n]+?)\s+order\b', text):
        clauses.append(('asc' if m.group(1).lower() == 'ascending' else 'desc', m.group(2).strip()))
    for m in re.finditer(r'(?i)\b(?:ordered|sorted)\s+by\s+([^.;,\n]+)', text):
        phrase = m.group(1).strip()
        direction = 'desc' if re.search(r'(?i)\bdesc(?:ending)?\b', phrase) else ('asc' if re.search(r'(?i)\basc(?:ending)?\b', phrase) else 'any')
        phrase = re.sub(r'(?i)\b(?:asc(?:ending)?|desc(?:ending)?)\b', '', phrase).strip()
        if phrase:
            clauses.append((direction, phrase))
    for m in re.finditer(r'按([^，。；\n]{1,24}?)(升序|降序|排序)', text):
        direction = 'asc' if m.group(2) == '升序' else ('desc' if m.group(2) == '降序' else 'any')
        clauses.append((direction, m.group(1).strip()))
    return clauses


def _split_identifier_words(col: str) -> list[str]:
    """Split snake_case / camelCase / common concatenated ID/name suffixes into words."""
    raw = str(col or '').strip()
    if not raw:
        return []
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', raw)
    parts = [p.lower() for p in re.split(r'[\s_\-()（）%]+', spaced) if p]
    words: list[str] = []
    for part in parts:
        # Peel common concatenated schema suffixes such as treatmentid -> treatment, id
        m = re.fullmatch(r'([a-z]{3,}?)(id|name|time|date|code|abbr|cnt|count|title)$', part)
        if m:
            words.extend([m.group(1), m.group(2)])
        else:
            words.append(part)
    return words


_WORD_SYNONYMS: dict[str, tuple[str, ...]] = {
    'treatment': ('procedure', 'procedures', 'treatment', 'treatments', '治疗'),
    'procedure': ('procedure', 'procedures', 'treatment', 'treatments', '操作', '治疗'),
    'reserve': ('reserve', '储备'),
    'assets': ('assets', 'asset', '资产'),
    'short': ('short', '简称'),
    'title': ('title', 'name', '名称'),
    'manager': ('manager', 'managers', '经理'),
    'bench': ('benchmark', 'bench', '基准'),
    'gr': ('growth', 'return', '增长率', '增长幅度'),
    'week': ('week', 'weekly', '本周', '周'),
    'year': ('year', 'annual', '年'),
}


def _extract_only_list_columns(text: str) -> tuple[list[str], list[str]]:
    cols: list[str] = []
    ev: list[str] = []
    # Explicit English / Chinese "only list/output/return/show X" patterns
    en_m = re.search(r'(?i)\b(?:only\s+(?:list|output|return|show|include|display)|(?:list|output|return|show|include|display)\s+only|just\s+(?:list|output|return|show))\s+([^.;\n]+)', text)
    if en_m:
        ev.append(en_m.group(0).strip())
        raw = re.sub(r'(?i)\s+(?:in\s+(?:ascending|descending)|ordered\s+by|sorted\s+by).*$', '', en_m.group(1)).strip()
        parts = re.split(r'\s*(?:,|and|&)\s*', raw)
        for p in parts:
            p = re.sub(r'(?i)^the\s+', '', p).strip(' ."\'`')
            if p and len(p) <= 48:
                cols.append(p)
    cn_m = re.search(r'(?:只|仅)(?:需要|要|列出|列|输出|返回|展示|显示|保留)([^，。；\n]+)', text)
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


def column_matches_phrase(col: str, phrase: str) -> bool:
    """Return True when a column header semantically matches a phrase (EN/CN)."""
    c_tok = normalize_column_token(col)
    p_tok = normalize_column_token(phrase)
    if not c_tok or not p_tok:
        return False
    if c_tok == p_tok:
        return True
    p_low = phrase.lower()
    words = _split_identifier_words(col)
    if not words:
        return False
    # Check ID/编号 explicitly: when phrase is an ID target without name/value terms, do not match non-ID cols
    if words[-1] == 'id' or c_tok.endswith('id'):
        if re.search(r'(?i)\bid\b|\bids\b|编号|序号', p_low):
            stem = words[0] if len(words[0]) >= 4 else ''
            if not stem or stem in p_low or any(s in p_low for s in _WORD_SYNONYMS.get(stem, ())):
                return True
            for id_ent in re.findall(r'(?i)\b([a-z]{4,})\s+ids?\b', p_low):
                if stem.startswith(id_ent.lower()) or id_ent.lower() in stem:
                    return True
        return False
    if re.search(r'(?i)\bids?\b|编号|序号', p_low) and not re.search(
        r'(?i)\bnames?\b|\btitles?\b|\bamounts?\b|\btimes?\b|\bdates?\b|名称|简称|全称|金额|时间|日期',
        p_low,
    ):
        return False
    matched_hits = 0
    for w in words:
        if len(w) < 4 and w not in _WORD_SYNONYMS:
            continue
        syns = _WORD_SYNONYMS.get(w, (w,))
        if any(s in p_low for s in syns):
            matched_hits += 1
    return matched_hits >= 1


def extract_minimal_contract(question: str) -> OutputContract:
    text = (question or '').strip()
    allow_duplicates: bool | None = None
    if re.search(r'(?i)\b(?:allow(?:ing)?\s+duplicates?|keep\s+duplicates?|do\s+not\s+deduplicate|record[-\s]level)\b|允许重复|保留重复|不去重', text):
        allow_duplicates = True
    elif re.search(r'(?i)\b(?:distinct|unique|deduplicate|without\s+duplicates)\b|去重|不重复|唯一', text):
        allow_duplicates = False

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
    top_n, _ = _extract_top_n(text)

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

    targets, _ = _extract_only_list_columns(text)
    return OutputContract(answer_type, granularity, tuple(targets), allow_duplicates, top_n)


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
    if tok.endswith('id') and tok not in {'valid', 'paid'}:
        return 'entity_id'
    if tok in {'n', 'cnt', 'count', 'recordcount', 'totalcount'} or re.search(r'(?:cnt|count|次数|数量)$', tok):
        return 'count'
    if re.search(r'enddate|reportdate|reportingdate|截止日期|报告[日期]|time$|date$', tok):
        return 'date'
    return 'other'


def requested_column_semantics(question: str) -> set[str]:
    """Identify column semantic roles explicitly requested by the question text."""
    q = (question or '').strip()
    if not q:
        return set()
    q_non_sort = _strip_sort_clauses(q)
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
        r'代码|编码|编号|序号|\bcodes?\b|\bticker\b|\bsymbol\b|\bidentifier\b|\brecord[\s_]?id\b|\bentity[\s_]?id\b',
        q_non_sort,
        re.I,
    ):
        roles.add('code')
    if re.search(
        r'(?i)\bids?\b|\bidentifiers?\b|\brecord[\s_]?id\b|\bentity[\s_]?id\b|记录号|记录编号|序号|编号',
        q_non_sort,
    ):
        roles.add('id')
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


def requests_record_total(question: str, contract: OutputContract) -> bool:
    """Only additive row counts, never counts of entities, grouped results or multiple outputs."""
    if (contract.answer_type != 'scalar_count' or contract.granularity != 'scalar'
            or contract.allow_duplicates is False or contract.top_n or contract.target_columns
            or question_requests_multiple_outputs(question) or requested_column_semantics(question) - {'count'}):
        return False
    if re.search(
        r'分组|分别|明细|列出|不同|去重|各|每|按|逐|和|及|与|并|、|同时|小计|分项|分布|分列|细分|分类|分开|分年|分月|分季'
        r'|\b(?:each|per|by|grouped|breakdown|broken\s+down|separately|split|subtotals?|unique|distinct|different|annual|yearly|monthly|'
        r'and|plus|also|include|including|list|details?)\b', question, re.I,
    ):
        return False
    return bool(re.search(
        r'(?:记录总数|数据行总数|总记录数)\s*[。？！?!.]?$|\btotal\s+(?:number|count)\s+of\s+(?:records|rows)\b',
        question, re.I,
    ))


def requests_numeric_amount(question: str, header: str) -> bool:
    """Require monetary semantics on both sides. Explicit representations and scales win."""
    if question_requests_multiple_outputs(question) or not re.search(
        r'\bamounts?\b|金额|总额|价款|费用', question, re.I,
    ):
        return False
    if re.search(
        r'单位|千分位|币种|货币|符号|字符串|文本|逗号|小数位|[万亿千百]元|美元|人民币|[%％$¥￥€£]'
        r'|\b(?:units?|currency|currencies|commas?|symbols?|separators?|strings?|text|decimals?|percent|'
        r'thousands?|millions?|billions?|yuan|dollars?|cny|rmb|usd|eur|gbp)\b',
        question + ' ' + header, re.I,
    ):
        return False
    words = _split_identifier_words(header)
    if not words or column_semantic_role(header) != 'other':
        return False
    if words[-1] == 'total':
        words.pop()
    return bool(words and re.search(
        r'^(?:amounts?|amt|assets?|liabilities|balance|price|cost|revenue|expenses?|fees?|payments?)$'
        r'|(?:金额|总额|价款|费用|余额|资产|负债|收入)$', words[-1],
    ))


def requests_polar_answer(question: str, header: str) -> bool:
    """A single English polar question plus a boolean-like column, without literal labels."""
    if question_requests_multiple_outputs(question) or re.search(
        r'\b(?:yes|no|or|why|how|what|when|which|where|who|lowercase|uppercase|case|literal|labels?|'
        r'explain|answer|respond|return|output|true|false)\b', question, re.I,
    ):
        return False
    aux = r'(?:is|are|was|were|do|does|did|has|have|had|can|could|will|would|should)'
    if column_semantic_role(header) != 'other':
        return False
    return bool(
        re.fullmatch(rf'\s*(?:(?:for|in|on|given|among|during)\s+[^,?]+,\s*)?{aux}\s+[^?]+\?\s*',
                     question, re.I)
        and re.match(rf'^(?:{aux}\b|answer$|result$|flag$)', ' '.join(_split_identifier_words(header)))
    )


def protected_column_indices(
    question: str,
    headers: list[str],
    contract: OutputContract | None = None,
) -> set[int]:
    """Return 0-based column indices that must be protected from accidental projection removal."""
    q = (question or '').strip()
    q_non_sort = _strip_sort_clauses(q)
    q_low = q_non_sort.lower()
    protected: set[int] = set()
    roles = requested_column_semantics(q)
    multi = question_requests_multiple_outputs(q)
    explicit_targets = list(contract.target_columns) if contract else []
    explicit_tokens = {normalize_column_token(name) for name in explicit_targets}

    for idx, raw_col in enumerate(headers):
        tok = normalize_column_token(raw_col)
        role = column_semantic_role(raw_col)
        if tok in explicit_tokens or any(column_matches_phrase(raw_col, phrase) for phrase in explicit_targets):
            protected.add(idx)
            continue
        if role == 'record_id':
            if re.search(r'(?i)\brecord[\s_]?id\b|\bidentifier\b|记录号|记录编号|序号|编号', q_non_sort):
                protected.add(idx)
            continue
        if role == 'entity_id':
            if 'id' in roles and column_matches_phrase(raw_col, q_non_sort):
                protected.add(idx)
            continue
        if role in roles:
            protected.add(idx)
            continue
        # Protect any non-technical attribute column when question explicitly requests multiple outputs
        # (excluding clearly unrequested ranking count/code helpers unless requested)
        if multi and not is_technical_aux_column(raw_col) and role not in ('code', 'count', 'entity_id'):
            protected.add(idx)
            continue
        # Protect a column whose substantive English/CJK header words positively match question text
        words = [w for w in _split_identifier_words(raw_col) if len(w) >= 4]
        if words and role == 'other':
            if any(
                re.search(rf'(?<![a-z0-9]){re.escape(s)}(?![a-z0-9])', q_low)
                for w in words
                for s in _WORD_SYNONYMS.get(w, (w,))
            ):
                if multi or re.search(r'(?i)\b(?:return|list|show|give|output|display|include|plus|look|check|what|which)\b', q_low) or re.search(r'列出|返回|展示|显示|输出|查看|看下', q_non_sort):
                    protected.add(idx)
    return protected


def _is_monotonic(values: list[str], direction: str) -> bool:
    """Check whether sequence of strings/numbers is monotonically ordered in direction."""
    if len(values) < 2:
        return True
    parsed: list[float | str] = []
    all_num = True
    for v in values:
        s = v.strip()
        try:
            parsed.append(float(s))
        except ValueError:
            all_num = False
            parsed.append(s)
    if not all_num:
        parsed = [v.strip() for v in values]
    asc_ok = all(parsed[i] <= parsed[i + 1] for i in range(len(parsed) - 1))
    desc_ok = all(parsed[i] >= parsed[i + 1] for i in range(len(parsed) - 1))
    if direction == 'asc':
        return asc_ok
    if direction == 'desc':
        return desc_ok
    return asc_ok or desc_ok


def analyze_projection_helpers(
    question: str,
    headers: list[str],
    rows: list[list[str]],
    contract: OutputContract | None = None,
) -> tuple[set[int], dict[int, str], list[str]]:
    """Identify provably auxiliary columns using positive evidence plus entity-collision guards."""
    q = (question or '').strip()
    c = contract if contract is not None else extract_minimal_contract(q)
    protected = protected_column_indices(q, headers, c)
    req_roles = requested_column_semantics(q)
    multi = question_requests_multiple_outputs(q)
    drop_reasons: dict[int, str] = {}
    blocked: list[str] = []
    h_tok = [normalize_column_token(col) for col in headers]
    roles = [column_semantic_role(col) for col in headers]

    # A. Explicit "only / 只 / 仅 / 只要" column selection when uniquely matching headers
    if c.target_columns:
        matched_only: set[int] = set()
        ambiguous = False
        for target in c.target_columns:
            hits = [i for i, col in enumerate(headers) if column_matches_phrase(col, target)]
            if len(hits) == 1:
                matched_only.add(hits[0])
            elif len(hits) > 1 or not hits:
                ambiguous = True
                break
        unmatched_explicit_roles = {
            i for i in protected
            if i not in matched_only and (
                roles[i] in req_roles
                or any(column_matches_phrase(headers[i], tgt) for tgt in c.target_columns)
            )
        }
        if not ambiguous and matched_only and not unmatched_explicit_roles:
            for i in range(len(headers)):
                if i not in matched_only:
                    drop_reasons[i] = 'only_target_filter'

    # Positive business targets already present in the table (excluding record_id / entity_id / code)
    positive_business_cols = {
        i for i in protected
        if roles[i] not in ('record_id', 'entity_id', 'code')
    } or {
        i for i, col in enumerate(headers)
        if roles[i] not in ('record_id', 'entity_id', 'code', 'count')
        and column_matches_phrase(col, _strip_sort_clauses(q))
    }

    # B1. Technical record_id helper:
    # - For >2 columns: record_id is safely droppable when not requested (ID/group/count).
    # - For 2-column tables: drop ONLY when positive order-helper context exists (e.g. "following the record order")
    #   and the second column positively matches the question, so entity-paired 2-col metrics stay untouched.
    wants_id_or_group = bool(
        re.search(r'\bid\b|identifier|序号|编号|分组|几次|几笔|多少次|多少条', _strip_sort_clauses(q), re.I)
    )
    has_record_order_helper = bool(
        re.search(r'(?i)\b(?:following|in)\s+the\s+record\s+order\b|按(?:原文)?记录顺序', q)
    )
    if not wants_id_or_group:
        for i, tok in enumerate(h_tok):
            if tok == 'recordid' and i not in protected and (
                len(headers) > 2 or (has_record_order_helper and bool(positive_business_cols - {i}))
            ):
                drop_reasons[i] = 'technical_record_id'

    # B2. Ranking count helper (最多/最少/most frequent without count requested)
    if re.search(r'最多|最少|most frequent', q, re.I) and 'count' not in req_roles:
        for i, name in enumerate(h_tok):
            if i not in protected and re.search(r'(?:cnt|count)$', name):
                drop_reasons[i] = 'ranking_metric_helper'

    # B3. Explicit sort key mentioned ONLY in an ordering clause
    sort_clauses = _extract_sort_clauses(q)
    if sort_clauses and positive_business_cols:
        for i, col in enumerate(headers):
            if i in protected or i in drop_reasons:
                continue
            for direction, phrase in sort_clauses:
                if column_matches_phrase(col, phrase):
                    col_vals = [r[i] for r in rows if i < len(r)]
                    if len(rows) < 2 or _is_monotonic(col_vals, direction):
                        drop_reasons[i] = 'explicit_sort_key'
                        break

    # B4. Constant filter context across >=2 rows alongside non-protected entity/code/date helpers
    if len(rows) >= 2 and not multi and positive_business_cols:
        for i, col in enumerate(headers):
            if i in protected or i in drop_reasons:
                continue
            if roles[i] not in ('entity_id', 'code', 'date'):
                continue
            vals = [r[i].strip() for r in rows if i < len(r)]
            if vals and len(set(vals)) == 1 and vals[0] != '':
                drop_reasons[i] = 'constant_filter_context'

    # B5. Redundant security identifier/alias alongside canonical SecuAbbr
    has_secuabbr = any(tok in {'secuabbr', '证券简称', '基金简称'} for tok in h_tok)
    if has_secuabbr and ('基金' in q or 'fund' in q.lower()):
        for i, tok in enumerate(h_tok):
            if i in protected or i in drop_reasons:
                continue
            if tok in {'innercode', 'secucode', 'chinameabbr', 'chiname', '基金代码', '基金中文简称', '基金中文名称'}:
                expected_role = roles[i]
                check_role = 'code' if expected_role in ('entity_id', 'code') else expected_role
                if check_role not in req_roles:
                    drop_reasons[i] = 'redundant_security_alias'

    # C. Mandatory collision / composite-key guard for entity/key/only-target removals
    keep = [k for k in range(len(headers)) if k not in drop_reasons]
    if not keep:
        return protected, {}, ['projection:empty_keep_blocked']
    if rows:
        for j in sorted(list(drop_reasons)):
            reason = drop_reasons[j]
            if reason not in ('redundant_security_alias', 'only_target_filter'):
                continue
            if reason == 'redundant_security_alias':
                check_cols = [
                    k for k in keep if roles[k] in ('trading_abbr', 'short_name', 'full_name', 'entity_id', 'code')
                ] or keep
            else:
                check_cols = keep
            seen_keys: dict[tuple[str, ...], str] = {}
            collision = False
            for row in rows:
                k_tuple = tuple(row[k].strip() if k < len(row) else '' for k in check_cols)
                v_j = row[j].strip() if j < len(row) else ''
                prev = seen_keys.get(k_tuple)
                if prev is not None and prev != v_j:
                    collision = True
                    break
                seen_keys[k_tuple] = v_j
            if collision:
                del drop_reasons[j]
                keep = [k for k in range(len(headers)) if k not in drop_reasons]
                blocked.append(f'projection:blocked_entity_or_composite_key_collision:{headers[j]}')

    return protected, drop_reasons, blocked
