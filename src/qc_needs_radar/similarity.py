"""Rigorous hybrid similarity retrieval & ranking engine for QuantClass needs.

Combines:
1. Quant domain synonym canonicalization (e.g. 大饼/比特币 -> btc, 持仓天数/换仓周期 -> 持有期).
2. Intent stopword stripping + generic container-word specificity downweighting
   (prevents false-positive matches on generic words like '合约', '策略', '研究', '优化').
3. Multi-probe search query extraction for `qc bbs needs search`.
4. Fielded BM25F (title 2.6x, body 1.0x) + specific concept coverage + contiguous phrase bonus,
   with a strict specificity gate that filters low-signal tail noise.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Any

# Canonical concept -> surface variants (all lowercase)
SYNONYM_GROUPS: dict[str, tuple[str, ...]] = {
    "btc": ("btc", "大饼", "比特币", "bitcoin"),
    "eth": ("eth", "二饼", "以太坊"),
    "山寨币": ("山寨币", "山寨", "小币", "小币种", "其他币", "altcoin"),
    "持有期": ("持有期", "持仓周期", "换仓周期", "持仓天数", "持仓时间", "hold_period", "调仓周期"),
    "挂单": ("挂单", "限价单", "被动成交", "maker"),
    "市价单": ("市价单", "吃单", "主动成交", "taker"),
    "拆单": ("拆单", "分批下单", "冰山委托", "twap", "vwap", "算法交易"),
    "滑点": ("滑点", "冲击成本", "打穿盘口", "成交滑点"),
    "资金费率": ("资金费率", "费率套利", "funding", "funding_rate"),
    "手续费": ("手续费", "佣金", "交易费率"),
    "低流动性": ("低流动性", "低成交量", "低成交额", "小成交额", "盘口薄", "深度差"),
    "资金容量": ("资金容量", "容量上限", "承载资金", "大资金"),
    "反t": ("反t", "做反t", "低位割肉", "追涨买回", "卖飞追高", "日内磨损"),
    "过拟合": ("过拟合", "参数敏感", "样本外失效", "参数高原", "参数平原"),
    "未来函数": ("未来函数", "前视偏差", "偷价"),
    "实盘一致性": ("实盘一致性", "回测与实盘", "实盘对账", "回测实盘差异"),
    "最大回撤": ("最大回撤", "回撤控制", "mdd"),
    "止损": ("止损", "止盈", "移动止损", "风控拦截"),
    "小市值": ("小市值", "微盘", "微盘股"),
    "连板": ("连板", "涨停", "打板", "断板"),
    "高开": ("高开", "集合竞价", "隔夜溢价"),
    "网格": ("网格", "破网"),
    "期权": ("期权", "保护性看跌", "领口策略"),
    "回购燃烧": ("回购", "燃烧", "销毁", "通缩"),
    "全天候": ("全天候", "永久组合", "风险平价", "资产配置"),
    "事件策略": ("事件策略", "事件驱动", "跟随上涨", "补涨", "轮动跟进", "全市场跟进", "跟随"),
    "中性策略": ("中性策略", "多空对冲", "多空平衡", "纯空头"),
    "选币": ("选币", "选币策略"),
    "选股": ("选股", "选股策略"),
    "择时": ("择时", "择时信号", "逃顶", "抄底"),
    "仓位管理": ("仓位管理", "动态仓位", "子策略权重", "资金分配"),
}

# Build longest-match-first surface -> canonical lookup
_SURFACE_TO_CANONICAL: list[tuple[str, str]] = sorted(
    [(surf, canon) for canon, surfs in SYNONYM_GROUPS.items() for surf in surfs],
    key=lambda kv: len(kv[0]),
    reverse=True,
)

# Primary QuantClass forum search expansions per canonical concept (for high server-side recall)
SEARCH_EXPANSION_PRIMARY: dict[str, tuple[str, ...]] = {
    "btc": ("大饼", "BTC"),
    "eth": ("ETH", "以太坊"),
    "山寨币": ("山寨",),
    "持有期": ("持有期", "持仓周期"),
    "挂单": ("挂单", "限价单"),
    "市价单": ("吃单", "市价"),
    "拆单": ("拆单", "TWAP"),
    "滑点": ("滑点",),
    "资金费率": ("资金费率", "费率"),
    "低流动性": ("流动性", "成交量"),
    "资金容量": ("资金容量", "容量"),
    "反t": ("反T",),
    "过拟合": ("过拟合", "参数高原"),
    "未来函数": ("未来函数",),
    "实盘一致性": ("实盘", "对账"),
    "最大回撤": ("回撤",),
    "事件策略": ("事件策略", "事件"),
    "中性策略": ("中性策略", "多空"),
    "仓位管理": ("仓位管理", "仓位"),
}

DISPLAY_LABELS: dict[str, str] = {
    "btc": "BTC",
    "eth": "ETH",
    "反t": "反T",
    "etf": "ETF",
    "icir": "ICIR",
    "twap": "TWAP",
    "vwap": "VWAP",
    "okx": "OKX",
    "mcp": "MCP",
}

# High-value domain phrases for explicit segmentation (prevents breaking domain words into noisy bigrams)
DOMAIN_PHRASES: tuple[str, ...] = tuple(
    sorted(
        {
            *(surf for _, surfs in SYNONYM_GROUPS.items() for surf in surfs if len(surf) >= 2),
            "盘口", "深度", "做市商", "成交量", "成交额", "换手率", "夏普", "卡玛", "收益回撤比",
            "分箱", "相关性", "共线性", "动量", "反转", "波动率", "偏度", "偏离度", "均线",
            "凌烟阁", "都江堰", "沧浪亭", "浪淘沙", "黄果树", "保温杯", "落单狗",
            "客户端", "网页版", "回放", "模拟交易", "模拟盘", "多参数", "多偏移", "fill_lag",
            "okx", "币安", "binance", "etf", "icir", "polars", "joblib", "mcp", "skill",
        },
        key=len,
        reverse=True,
    )
)

# Conversational / request boilerplate stopwords (zero topical value)
STOPWORDS: set[str] = {
    "希望", "建议", "能否", "能不能", "可以", "是否", "支持", "新增", "增加", "添加",
    "加上", "加入", "功能", "需求", "问题", "一下", "一个", "一些", "目前", "现在",
    "关于", "请问", "大家", "老师", "老板", "如何", "怎么", "怎样", "什么", "哪些",
    "如果", "因为", "所以", "但是", "或者", "以及", "通过", "进行", "实现", "提供",
    "使用", "做个", "做成", "研究", "分析", "优化", "改进", "提升", "构建", "开发",
    "梳理", "估算", "看看", "比如", "例如", "往往", "经常", "容易", "导致", "情况",
    "时候", "觉得", "个人", "比较", "非常", "一定", "没有", "不要", "不能", "需要",
    "想要", "想把", "对比", "展示", "显示", "查看", "确定", "最佳", "基于", "全市场",
}

# Broad container words: useful as secondary context, but NEVER sufficient on their own to claim similarity
BROAD_CONTAINER_TERMS: set[str] = {
    "策略", "量化", "回测", "实盘", "框架", "工具", "数据", "指标", "因子", "模型",
    "系统", "合约", "现货", "市场", "标的", "币圈", "b圈", "a股", "股票", "收益",
    "风险", "交易", "信号", "参数", "组合", "选币", "选股", "择时", "持仓", "进场",
    "出场", "报告", "统计", "导出", "接口", "模块", "平台", "方法", "逻辑",
}

PUNCT_SPLIT_RE = re.compile(r"[^\w\u4e00-\u9fff\+\-\.]+")
ASCII_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_\-\.]{1,23}")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")

CRYPTO_DOMAIN_CUES = (
    "合约", "永续", "大饼", "比特币", "btc", "eth", "以太坊", "山寨", "小币",
    "选币", "资金费率", "u本位", "币本位", "币安", "binance", "okx", "b圈", "币圈",
)
STOCK_DOMAIN_CUES = (
    "a股", "选股", "涨停", "跌停", "连板", "打板", "沪深", "科创", "创业板",
    "北交所", "股指期货", "ctp", "财报", "分红",
)


def _infer_explicit_market(norm_text: str) -> int | None:
    has_crypto = any(c in norm_text for c in CRYPTO_DOMAIN_CUES)
    has_stock = any(c in norm_text for c in STOCK_DOMAIN_CUES)
    if has_crypto and not has_stock:
        return 2
    if has_stock and not has_crypto:
        return 1
    return None


def normalize_text(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"\s+", " ", norm).strip()


def extract_features(text: str) -> tuple[Counter[str], list[str], set[str]]:
    """Extract weighted retrieval features:
    Returns:
      - tf: Counter of canonical concepts, domain phrases, ASCII tokens, and clean CJK bigrams
      - specific_concepts: ordered list of high-specificity matched domain concepts/phrases (for UI display & queries)
      - clean_bigrams: set of non-stopword CJK 2-grams
    """
    norm = normalize_text(text)
    if not norm:
        return Counter(), [], set()

    tf: Counter[str] = Counter()
    specific_concepts: list[str] = []

    # 1. Canonical synonym & domain phrase extraction
    for surf, canon in _SURFACE_TO_CANONICAL:
        if surf in norm:
            count = norm.count(surf)
            tf[f"c:{canon}"] += count * 2
            if canon not in BROAD_CONTAINER_TERMS and canon not in STOPWORDS and canon not in specific_concepts:
                specific_concepts.append(canon)

    for phrase in DOMAIN_PHRASES:
        if phrase in norm:
            canon = next((c for s, c in _SURFACE_TO_CANONICAL if s == phrase), phrase)
            key = f"c:{canon}"
            if key not in tf:
                tf[key] += norm.count(phrase) * 2
            if canon not in BROAD_CONTAINER_TERMS and canon not in STOPWORDS and canon not in specific_concepts:
                specific_concepts.append(canon)

    # 2. Alphanumeric technical tokens (e.g., 1h, 5d, etf, fill_lag, v1.5)
    for m in ASCII_TOKEN_RE.finditer(norm):
        tok = m.group(0)
        if tok in STOPWORDS or tok.isdigit():
            continue
        tf[f"a:{tok}"] += 2
        if tok not in BROAD_CONTAINER_TERMS and tok not in specific_concepts:
            specific_concepts.append(tok)

    # 3. Clean CJK 2-grams (stripping boilerplate stopwords)
    clean_bigrams: set[str] = set()
    for run in CJK_RUN_RE.findall(norm):
        # Remove common 2-char stopwords inside runs before bigramming
        stripped = run
        for sw in STOPWORDS:
            if len(sw) >= 2 and sw in stripped:
                stripped = stripped.replace(sw, " ")
        for sub in stripped.split():
            if len(sub) < 2:
                continue
            for i in range(len(sub) - 1):
                bg = sub[i : i + 2]
                if bg in STOPWORDS:
                    continue
                tf[f"b:{bg}"] += 1
                if bg not in BROAD_CONTAINER_TERMS:
                    clean_bigrams.add(bg)

    return tf, specific_concepts, clean_bigrams


def _feature_specificity(feat: str) -> float:
    raw = feat.split(":", 1)[-1]
    if raw in STOPWORDS:
        return 0.05
    if raw in BROAD_CONTAINER_TERMS:
        return 0.25
    if feat.startswith("c:") or feat.startswith("a:"):
        return 1.35
    return 0.85


def format_concept_label(term: str) -> str:
    return DISPLAY_LABELS.get(term.lower(), term)


def build_search_queries(user_idea: str, max_queries: int = 4) -> list[str]:
    """Generate 1..4 high-specificity search probes for `qc bbs needs search`."""
    norm = normalize_text(user_idea)
    if not norm:
        return []

    _, specific_concepts, _ = extract_features(norm)
    probes: list[str] = []
    matched_pairs: list[tuple[str, str]] = []

    for surf, canon in _SURFACE_TO_CANONICAL:
        if surf in norm and canon not in BROAD_CONTAINER_TERMS and canon not in STOPWORDS:
            if all(existing_canon != canon for _, existing_canon in matched_pairs):
                matched_pairs.append((surf, canon))

    # Pass 1: breadth-first across distinct concepts using primary forum term or user surface term
    for surf, canon in matched_pairs:
        expansions = SEARCH_EXPANSION_PRIMARY.get(canon, ())
        primary = expansions[0] if expansions else surf
        if primary not in probes:
            probes.append(primary)
        if len(probes) >= max_queries:
            return probes[:max_queries]

    # Pass 2: include user's exact surface phrase or canonical synonym when different from Pass 1
    for surf, canon in matched_pairs:
        for cand in (surf, canon, *SEARCH_EXPANSION_PRIMARY.get(canon, ())):
            if len(cand) >= 2 and cand not in probes:
                probes.append(cand)
                if len(probes) >= max_queries:
                    return probes[:max_queries]

    for c in specific_concepts:
        if len(c) >= 2 and c not in probes:
            probes.append(format_concept_label(c))
        if len(probes) >= max_queries:
            return probes[:max_queries]

    # Fallback: extract non-stopword clause chunks if no known domain concepts matched
    chunks = [p.strip() for p in PUNCT_SPLIT_RE.split(norm) if len(p.strip()) >= 2]
    for ch in chunks:
        cleaned = ch
        for sw in sorted(STOPWORDS, key=len, reverse=True):
            cleaned = cleaned.replace(sw, " ")
        for sub in cleaned.split():
            tok = sub[:16]
            if len(tok) >= 2 and tok not in BROAD_CONTAINER_TERMS and tok not in probes:
                probes.append(tok)
                if len(probes) >= max_queries:
                    return probes[:max_queries]

    # Last resort: broad container term present in query or raw prefix
    for bt in sorted(BROAD_CONTAINER_TERMS, key=len, reverse=True):
        if bt in norm and bt not in probes:
            probes.append(bt)
            if len(probes) >= max_queries:
                return probes[:max_queries]
    if not probes:
        probes.append(norm[:18])
    return probes[:max_queries]


def extract_primary_topic_keyword(raw_topic: str) -> str:
    """Normalize a topic input (even if user clicked a full sentence title) into a crisp search keyword."""
    clean = raw_topic.strip()
    if len(clean) <= 6 and not PUNCT_SPLIT_RE.search(clean):
        return clean
    probes = build_search_queries(clean, max_queries=1)
    return probes[0] if probes else clean[:10]


def _longest_shared_phrase_len(q_norm: str, doc_norm: str) -> int:
    q_cjk = "".join(CJK_RUN_RE.findall(q_norm))
    d_cjk = "".join(CJK_RUN_RE.findall(doc_norm))
    if len(q_cjk) < 3 or len(d_cjk) < 3:
        return 0
    best = 0
    for length in range(min(8, len(q_cjk)), 2, -1):
        for i in range(len(q_cjk) - length + 1):
            sub = q_cjk[i : i + length]
            if sub in STOPWORDS or sub in BROAD_CONTAINER_TERMS:
                continue
            if sub in d_cjk:
                return length
    return best


def _extract_best_evidence_sentence(query_features: Counter[str], title: str, body: str) -> str:
    text = (body or "").strip()
    if not text:
        return title
    sentences = [s.strip() for s in re.split(r"[\n。！？；]+", text) if len(s.strip()) >= 6]
    if not sentences:
        return text[:180]
    best_sent = sentences[0]
    best_score = -1.0
    for sent in sentences[:20]:
        s_tf, _, _ = extract_features(sent)
        overlap = sum(_feature_specificity(f) for f in query_features if f in s_tf)
        if overlap > best_score:
            best_score = overlap
            best_sent = sent
    return best_sent[:180]


def rank_similar_needs(
    user_idea: str,
    candidates: list[dict[str, Any]],
    *,
    corpus_extras: list[dict[str, Any]] | None = None,
    min_similarity: float = 0.28,
    max_results: int = 8,
) -> dict[str, Any]:
    """Rank candidate needs with hybrid BM25F + specific concept coverage + noise gate.

    Returns:
      {
        "verdict": "support_existing" | "needs_review" | "create_new",
        "ranked": [...],       # filtered & sorted candidates with similarity_pct, match_level, matched_terms, evidence
        "filtered_noise_count": int,
        "query_concepts": [...],
      }
    """
    q_norm = normalize_text(user_idea)
    q_tf, q_concepts, q_bigrams = extract_features(q_norm)
    q_market = _infer_explicit_market(q_norm)
    if not q_tf:
        return {"verdict": "create_new", "ranked": [], "filtered_noise_count": 0, "query_concepts": []}

    # Deduplicate candidates + corpus for accurate IDF statistics
    by_id: dict[str, dict[str, Any]] = {}
    for item in candidates:
        nid = str(item.get("id") or "").strip()
        if nid:
            by_id[nid] = dict(item)

    if not by_id:
        return {"verdict": "create_new", "ranked": [], "filtered_noise_count": 0, "query_concepts": q_concepts}

    all_docs_for_idf: dict[str, dict[str, Any]] = dict(by_id)
    for extra in corpus_extras or []:
        eid = str(extra.get("id") or "").strip()
        if eid and eid not in all_docs_for_idf:
            all_docs_for_idf[eid] = extra

    doc_features: dict[str, tuple[Counter[str], Counter[str], list[str], set[str]]] = {}
    df_counter: Counter[str] = Counter()
    total_len = 0

    for did, doc in all_docs_for_idf.items():
        t_tf, t_conc, t_bg = extract_features(str(doc.get("title") or ""))
        b_text = str(doc.get("description") or doc.get("snippet") or "")
        b_tf, b_conc, b_bg = extract_features(b_text)
        combined = Counter()
        for f, v in t_tf.items():
            combined[f] += v * 3  # title field boost 3x
        for f, v in b_tf.items():
            combined[f] += v
        for f in combined:
            df_counter[f] += 1
        total_len += sum(combined.values())
        merged_conc = list(dict.fromkeys([*t_conc, *b_conc]))
        doc_features[did] = (t_tf, combined, merged_conc, t_bg | b_bg)

    n_docs = max(1, len(all_docs_for_idf))
    avgdl = max(8.0, total_len / n_docs)

    # Compute raw BM25F scores across candidate set
    k1 = 1.5
    b_param = 0.72
    raw_bm25: dict[str, float] = {}
    for nid in by_id:
        _, doc_tf, _, _ = doc_features[nid]
        dl = max(1, sum(doc_tf.values()))
        score = 0.0
        for feat, q_weight in q_tf.items():
            tf_val = doc_tf.get(feat, 0)
            if tf_val <= 0:
                continue
            df = df_counter.get(feat, 0)
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            spec = _feature_specificity(feat)
            denom = tf_val + k1 * (1.0 - b_param + b_param * (dl / avgdl))
            score += idf * spec * ((tf_val * (k1 + 1.0)) / denom) * min(2.0, 0.7 + 0.3 * q_weight)
        raw_bm25[nid] = score

    # Ideal self-BM25 ceiling (what an exact document matching all query terms in title would score)
    ideal_bm25 = 0.0
    for feat, q_weight in q_tf.items():
        df = min(df_counter.get(feat, 1), max(1, n_docs // 3))
        idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
        spec = _feature_specificity(feat)
        tf_val = 4.0
        denom = tf_val + k1
        ideal_bm25 += idf * spec * ((tf_val * (k1 + 1.0)) / denom) * min(2.0, 0.7 + 0.3 * q_weight)
    ideal_bm25 = max(1.0, ideal_bm25)

    scored_items: list[dict[str, Any]] = []
    noise_count = 0

    for nid, item in by_id.items():
        t_tf, doc_tf, d_concepts, d_bigrams = doc_features[nid]
        title_norm = normalize_text(str(item.get("title") or ""))
        body_norm = normalize_text(str(item.get("description") or item.get("snippet") or ""))

        # 1. Specific concept recall & matched readable tags
        matched_concepts = [c for c in q_concepts if f"c:{c}" in doc_tf or f"a:{c}" in doc_tf or c in title_norm or c in body_norm]
        title_concept_hits = [c for c in q_concepts if f"c:{c}" in t_tf or f"a:{c}" in t_tf or c in title_norm]

        # 2. Non-stopword bigram coverage (handles novel terms outside synonym dictionary)
        shared_bigrams = q_bigrams & d_bigrams
        bigram_recall = (len(shared_bigrams) / len(q_bigrams)) if q_bigrams else 0.0
        concept_recall = (
            (len(matched_concepts) + 0.35 * len(title_concept_hits)) / (len(q_concepts) * 1.35)
            if q_concepts
            else bigram_recall
        )

        # CRITICAL NOISE GATE:
        # If the user's idea contains specific concepts, a candidate that matches ZERO specific concepts
        # AND has weak non-stopword bigram overlap (<0.30) only matched generic container words -> reject!
        if q_concepts and not matched_concepts and bigram_recall < 0.30:
            noise_count += 1
            continue

        bm25_norm = min(1.0, raw_bm25[nid] / (ideal_bm25 * 0.78))
        phrase_len = max(_longest_shared_phrase_len(q_norm, title_norm), _longest_shared_phrase_len(q_norm, body_norm))
        phrase_bonus = 0.14 if phrase_len >= 5 else (0.08 if phrase_len >= 3 else 0.0)
        exact_sub_bonus = 0.20 if (len(q_norm) >= 4 and q_norm in title_norm) else 0.0
        effective_lexical = max(bigram_recall, concept_recall * 0.85) if len(matched_concepts) >= 2 else bigram_recall

        sim = min(0.99, 0.46 * bm25_norm + 0.34 * concept_recall + 0.20 * effective_lexical + phrase_bonus + exact_sub_bonus)

        # Title-anchor & cross-market discipline:
        # If the candidate's title has ZERO overlap with query concepts/bigrams (incidental body sub-bullet mention),
        # discount mildly; if it also belongs to a conflicting explicit market (e.g. A股 CTP vs B圈合约), penalize strongly.
        _, _, title_bigrams = extract_features(title_norm)
        has_title_signal = bool(title_concept_hits or (q_bigrams & title_bigrams) or exact_sub_bonus)
        if not has_title_signal:
            sim *= 0.84
            doc_cat = item.get("category")
            doc_market = (
                int(doc_cat)
                if isinstance(doc_cat, (int, str)) and str(doc_cat) in ("1", "2")
                else _infer_explicit_market(f"{title_norm} {body_norm}")
            )
            if q_market is not None and doc_market is not None and q_market != doc_market:
                sim *= 0.62

        # Vague container-only queries (zero specific concepts, <=6 chars) shouldn't claim high duplicate certainty
        if not q_concepts and len(q_norm) <= 6 and not exact_sub_bonus:
            sim = min(sim, 0.55)
        sim = round(sim, 3)

        if sim < min_similarity:
            noise_count += 1
            continue

        # Readable matched terms for UI chips (use clean domain concepts first; fall back to bigrams ONLY if none)
        display_terms = [format_concept_label(c) for c in matched_concepts]
        if not display_terms:
            for bg in sorted(shared_bigrams):
                display_terms.append(bg)
                if len(display_terms) >= 3:
                    break

        sim_pct = max(1, min(99, int(round(sim * 100))))
        match_level = "high" if sim >= 0.58 else "medium"
        evidence = _extract_best_evidence_sentence(
            q_tf,
            str(item.get("title") or ""),
            str(item.get("description") or item.get("snippet") or ""),
        )

        enriched = dict(item)
        enriched["similarity"] = sim
        enriched["similarity_pct"] = sim_pct
        enriched["match_level"] = match_level
        enriched["matched_terms"] = display_terms[:5]
        enriched["evidence_excerpt"] = evidence
        enriched["similarity_note"] = (
            f"重合度 {sim_pct}%（共同点：{'、'.join(display_terms[:4])}）"
            if display_terms
            else f"重合度 {sim_pct}%"
        )
        scored_items.append(enriched)

    scored_items.sort(
        key=lambda x: (
            1 if x["match_level"] == "high" else 0,
            float(x["similarity"]),
            math.log1p(int(x.get("support_count") or 0)) * 0.02,
        ),
        reverse=True,
    )

    ranked = scored_items[:max_results]
    if not ranked:
        verdict = "create_new"
    elif ranked[0]["similarity"] >= 0.58:
        verdict = "support_existing"
    else:
        verdict = "needs_review"

    return {
        "verdict": verdict,
        "ranked": ranked,
        "filtered_noise_count": noise_count,
        "query_concepts": q_concepts,
    }
