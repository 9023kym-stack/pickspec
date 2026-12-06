import json
import os
import re
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

from .models import build_retry_model

# 확실히 판매완료/예약중/비노출인 상태만 제외하고, 비어 있거나 모르는 값은 남긴다.
UNAVAILABLE_STATUSES = {
    "sold",
    "sold_out",
    "soldout",
    "reserved",
    "deleted",
    "hidden",
    "판매완료",
    "거래완료",
    "예약중",
    "판매중지",
    "삭제",
    "품절",
}

# A단계: 제목에 포함되면 무조건 제외하는 키워드
RULE_A_EXCLUDE_KEYWORDS = (
    "삽니다",
    "구해요",
    "구합니다",
    "매입",
    "고장",
    "부품용",
    "수리필요",
    "액정파손",
)

# B단계: 부속품 단독 판매 판별용 키워드 및 가격 비율 상수
ACCESSORY_ONLY_KEYWORDS = ("단품", "만 팝니다", "호환", "교체용", "정품 부품", "개별판매", "개별 판매", "단독판매", "단독 판매", "부품만", "부속품")
# '포함'은 '나사포함'처럼 부속품 글에도 쓰여서 빼고, 본체가 함께라는 뜻이 분명한 말만 남긴다.
BUNDLE_ALLOW_KEYWORDS = ("본체", "세트", "풀박스", "풀박", "구성품", "풀구성")
# AI가 만든 부속품 단어가 빠져도 거를 수 있게, 전 품목 공통 부속품 단어를 항상 함께 쓴다.
COMMON_ACCESSORY_KEYWORDS = ("거치대", "어댑터", "충전기", "충전독", "도킹", "케이블", "젠더", "필터", "배터리", "케이스", "파우치", "커버", "필름", "리모컨", "브러시", "브러쉬", "노즐", "헤드")
ACCESSORY_PRICE_RATIO = 0.3
MAX_ACTOR_CALLS = 4
MORE_PAGE_SIZE = 5

W_MATCH = 1.0
W_VALUE = 1.0
W_DEAL = 1.0
VALUE_SUSPECT_RATIO = 0.3

used_market = McpToolset(
    connection_params=StreamableHTTPConnectionParams(
        url="https://mcp.apify.com?tools=kdatafactory/bunjang-scraper",
        headers={"Authorization": f"Bearer {os.environ.get('APIFY_TOKEN', '')}"},
        timeout=90,
    ),
)


def _parse_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else 0


def _parse_budget_max(value: Any) -> int | None:
    """예산 값을 원 단위 정수로 변환한다. '미정'이거나 0 이하이면 None을 돌려준다."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "미정":
        return None
    parsed = _parse_int(text)
    return parsed if parsed > 0 else None


def _compute_percentile(sorted_vals: list[int], q: float) -> int | None:
    """정렬된 정수 목록에서 q(0.0~1.0) 분위수를 선형 보간으로 계산한다."""
    n = len(sorted_vals)
    if n == 0:
        return None
    idx = (n - 1) * q
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    frac = idx - lo
    return int(round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac))


def _compute_price_stats(prices: list[int]) -> dict[str, int | None]:
    """예산 필터 전 본체 매물 가격 목록으로 시세 통계를 계산한다."""
    if not prices:
        return {"count": 0, "median": None, "p25": None, "p75": None}
    sorted_prices = sorted(prices)
    def r(v):  # 읽기 쉽게 천 원 단위로 반올림
        return int(round(v / 1000.0)) * 1000 if v is not None else None
    return {
        "count": len(sorted_prices),
        "median": r(_compute_percentile(sorted_prices, 0.5)),
        "p25": r(_compute_percentile(sorted_prices, 0.25)),
        "p75": r(_compute_percentile(sorted_prices, 0.75)),
    }


def _compute_budget_suggestion(body_prices: list[int], over_budget_count: int, final_count: int | None = None) -> int | None:
    """후보가 5개 미만이고 예산 초과 매물이 있을 때만, 최소 5개가 들어오는 예산을 1만 원 단위로 올림해 제안한다.
    이미 예산 안에 5개 이상 있으면 제안하지 않는다(None)."""
    if over_budget_count <= 0 or not body_prices:
        return None
    if final_count is not None and final_count >= 5:
        return None
    sorted_prices = sorted(body_prices)
    target_idx = min(4, len(sorted_prices) - 1)
    target_price = sorted_prices[target_idx]
    return ((target_price + 9999) // 10000) * 10000


def _extract_preference_tokens(spec: dict[str, Any], template: dict[str, Any]) -> tuple[set[str], set[str]]:
    """confirm_spec의 must/nice 값과 user_words에서 제목 매칭용 핵심 단어를 추출한다."""
    fields = spec.get("fields") or {}
    priority_map = {
        f["key"]: f.get("priority", "nice")
        for f in (template.get("fields") or [])
        if isinstance(f, dict) and f.get("key")
    }
    must_tokens: set[str] = set()
    nice_tokens: set[str] = set()
    skip_values = {"미정", "무관", "상관없음", "모름", "없음"}

    for key, entry in fields.items():
        if key == "budget_max" or not isinstance(entry, dict):
            continue
        target_set = must_tokens if priority_map.get(key) == "must" else nice_tokens
        for raw_text in (entry.get("value"), entry.get("user_words")):
            text = str(raw_text or "").strip()
            if not text or text in skip_values:
                continue
            for token in re.split(r"[\s,/·()]+", text):
                cleaned = token.strip().lower()
                if len(cleaned) >= 2 and cleaned not in skip_values:
                    target_set.add(cleaned)

    return must_tokens, nice_tokens


def _score_listing(name: str, must_tokens: set[str], nice_tokens: set[str]) -> int:
    """선호 키워드가 제목에 포함된 정도에 따라 가산점을 계산한다."""
    name_lower = (name or "").lower()
    score = 0
    for tok in must_tokens:
        if tok in name_lower:
            score += 2
    for tok in nice_tokens:
        if tok in name_lower:
            score += 1
    return score


def _compute_value_score(price_krw: int, median_price: int | None) -> float:
    """본체 중간 가격 대비 싼 정도를 계산한다. 중간 가격의 30% 미만은 의심 매물로 가산하지 않는다."""
    if not median_price or median_price <= 0 or price_krw <= 0:
        return 0.0
    if price_krw < median_price * VALUE_SUSPECT_RATIO or price_krw >= median_price:
        return 0.0
    return round(((median_price - price_krw) / median_price) * 4.0, 3)


def _compute_deal_score(item: dict[str, Any], trade: dict[str, Any]) -> float:
    """희망 거래 지역 일치 여부와 택배 희망 시 무료배송 여부에 따라 거래 편의 점수를 계산한다."""
    score = 0.0
    trade_region = str(trade.get("region") or "").strip().lower()
    item_region = str(item.get("region") or "").strip().lower()
    if trade_region and item_region:
        region_tokens = [tok for tok in re.split(r"[\s,/]+", trade_region) if len(tok) >= 2]
        if trade_region in item_region or any(tok in item_region for tok in region_tokens):
            score += 1.5

    trade_shipping = str(trade.get("shipping") or "").strip()
    if "택배" in trade_shipping and bool(item.get("free_shipping")):
        score += 1.0
    return round(score, 3)


def _score_and_rank_listings(
    items: list[dict[str, Any]],
    spec: dict[str, Any],
    template: dict[str, Any],
    median_price: int | None,
) -> list[dict[str, Any]]:
    """매물 목록에 match/value/deal/rank 점수를 부여하고 rank_score 순으로 정렬한다."""
    must_tokens, nice_tokens = _extract_preference_tokens(spec, template)
    trade = spec.get("trade") or {}
    # 예산 활용: 예산을 넉넉히 말했는데 너무 싼 매물만 올라오지 않게, 예산의 60% 이상이면 가산점, 30% 미만이면 감점
    budget = _parse_budget_max(((spec.get("fields") or {}).get("budget_max") or {}).get("value"))
    ranked: list[dict[str, Any]] = []
    for item in items:
        scored = dict(item)
        match_score = _score_listing(item.get("name", ""), must_tokens, nice_tokens)
        value_score = _compute_value_score(_parse_int(item.get("price_krw")), median_price)
        deal_score = _compute_deal_score(item, trade)
        price = _parse_int(item.get("price_krw"))
        budget_fit = 0.0
        if budget and price > 0:
            if price >= budget * 0.6:
                budget_fit = 2.0
            elif price < budget * 0.3:
                budget_fit = -2.0
        scored["budget_fit"] = budget_fit
        rank_score = round(W_MATCH * match_score + W_VALUE * value_score + W_DEAL * deal_score + budget_fit, 3)
        scored["match_score"] = match_score
        scored["value_score"] = value_score
        scored["deal_score"] = deal_score
        scored["rank_score"] = rank_score
        ranked.append(scored)

    ranked.sort(
        key=lambda x: (x.get("rank_score", 0.0), x.get("match_score", 0), x.get("listed_at") or ""),
        reverse=True,
    )
    return ranked


def _normalize_bunjang_item(raw: dict[str, Any]) -> dict[str, Any]:
    """번개장터 스크래퍼 결과를 공통 매물 스키마로 정리한다."""
    product_id = str(raw.get("pid") or raw.get("product_id") or raw.get("id") or "").strip()
    url = str(raw.get("url") or raw.get("product_url") or "").strip()
    if not url and product_id:
        url = f"https://m.bunjang.co.kr/products/{product_id}"
    raw_free = raw.get("free_shipping") if raw.get("free_shipping") is not None else raw.get("is_free_shipping")
    free_shipping = raw_free in (True, 1, "1", "true", "True", "Y", "y")
    return {
        "source": "bunjang",
        "product_id": product_id,
        "name": str(raw.get("name") or raw.get("title") or "").strip(),
        "price_krw": _parse_int(raw.get("price_krw") if raw.get("price_krw") is not None else raw.get("price")),
        "status": str(raw.get("status") or raw.get("sale_status") or raw.get("product_status") or "").strip(),
        "url": url,
        "image_url": str(raw.get("image_url") or raw.get("product_image") or raw.get("image") or "").strip(),
        "region": str(raw.get("region") or raw.get("location") or raw.get("area") or "").strip(),
        "free_shipping": free_shipping,
        "listed_at": str(
            raw.get("listed_at") or raw.get("update_time") or raw.get("updated_at") or raw.get("created_at") or ""
        ).strip(),
    }


# 나중에 당근마켓 등 다른 소스를 추가할 때 여기에 정리 함수를 등록한다.
SOURCE_NORMALIZERS = {
    "bunjang": _normalize_bunjang_item,
}


def _extract_items(tool_response: Any) -> list[dict[str, Any]]:
    """MCP 도구 응답에서 매물 dict 목록을 꺼낸다."""
    if isinstance(tool_response, list):
        return [x for x in tool_response if isinstance(x, dict)]
    if not isinstance(tool_response, dict):
        return []

    for key in ("items", "data", "results"):
        val = tool_response.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]

    content = tool_response.get("content")
    if isinstance(content, list):
        items: list[dict[str, Any]] = []
        for part in content:
            if not isinstance(part, dict):
                continue
            text = part.get("text")
            if not isinstance(text, str):
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                items.extend(x for x in parsed if isinstance(x, dict))
            elif isinstance(parsed, dict):
                nested = parsed.get("items") or parsed.get("data")
                if isinstance(nested, list):
                    items.extend(x for x in nested if isinstance(x, dict))
                else:
                    items.append(parsed)
        return items
    return []


def _reset_listings_on_new_search(callback_context) -> None:
    """새 검색을 시작할 때마다 이전 검색 목록과 필터·시세·호출 횟수 상태를 비운다."""
    callback_context.state["listings"] = []
    callback_context.state["listings_all"] = []
    callback_context.state["cards"] = []
    callback_context.state["more_cards"] = []
    callback_context.state["shown_count"] = 0
    callback_context.state["model_checks"] = {}
    callback_context.state["listing_review"] = {}
    callback_context.state["_seen_ids"] = []
    callback_context.state["_actor_call_count"] = 0
    callback_context.state["_filter_counts"] = {
        "raw": 0,
        "excluded_rule_A": 0,
        "excluded_accessory": 0,
        "excluded_status": 0,
        "over_budget": 0,
    }
    callback_context.state["market_stats"] = None
    return None


def _strip_proxy_keys(obj: Any) -> None:
    """args(중첩 dict 포함)에서 proxy 관련 키를 제자리에서 제거한다."""
    if isinstance(obj, dict):
        for key in [k for k in obj if "proxy" in str(k).lower()]:
            obj.pop(key, None)
        for val in obj.values():
            _strip_proxy_keys(val)
    elif isinstance(obj, list):
        for item in obj:
            _strip_proxy_keys(item)


_SEARCH_TERMS: dict[str, list[str]] = {}


def _find_query(obj):
    """액터 입력에서 검색어를 찾아낸다 (입력 구조가 달라도 찾도록 재귀)."""
    if isinstance(obj, dict):
        for k in ("query", "keyword", "keywords", "search", "searchQuery", "searchTerm"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, list) and v and isinstance(v[0], str):
                return v[0].strip()
        for v in obj.values():
            q = _find_query(v)
            if q:
                return q
    return None


def _limit_actor_calls_and_strip_proxy(tool, args, tool_context):
    """액터 실행 횟수를 최대 4회로 제한하고 proxy 관련 입력 키를 제거한다."""
    tool_name = getattr(tool, "name", "")
    if "get-dataset-items" in tool_name:
        return None

    if isinstance(args, dict):
        _strip_proxy_keys(args)

    calls = int(tool_context.state.get("_actor_call_count", 0))
    if calls >= MAX_ACTOR_CALLS:
        return {
            "error": "SEARCH_LIMIT",
            "message": "이번 검색의 실행 횟수 한도에 도달함. 지금까지 결과로 답하거나 SEARCH_FAILED로 반환",
        }
    tool_context.state["_actor_call_count"] = calls + 1
    q = _find_query(args)
    if q:
        terms = _SEARCH_TERMS.setdefault(getattr(tool_context, "invocation_id", "") or "x", [])
        if q not in terms:
            terms.append(q)
    return None


def _filter_and_store_listings(tool, args, tool_context, tool_response):
    """get-dataset-items 결과를 3단계로 필터링·정렬하고 시세 통계를 계산해 state에 저장한다."""
    tool_name = getattr(tool, "name", "")
    if "get-dataset-items" not in tool_name:
        return None

    raw_items = _extract_items(tool_response)
    spec = tool_context.state.get("spec", {}) or {}
    fields = spec.get("fields", {}) or {}

    template = tool_context.state.get("template") or {}
    exclude_keywords = sorted({kw.lower() for kw in list(template.get("exclude_keywords", [])) + list(COMMON_ACCESSORY_KEYWORDS) if kw})
    budget_max = _parse_budget_max((fields.get("budget_max") or {}).get("value"))

    normalizer = SOURCE_NORMALIZERS["bunjang"]
    listings_all = list(tool_context.state.get("listings_all") or [])
    seen_ids = {
        tuple(pair)
        for pair in (tool_context.state.get("_seen_ids") or [])
        if isinstance(pair, (list, tuple)) and len(pair) == 2
    }
    counts = dict(
        tool_context.state.get("_filter_counts")
        or {
            "raw": 0,
            "excluded_rule_A": 0,
            "excluded_accessory": 0,
            "excluded_status": 0,
            "over_budget": 0,
        }
    )
    counts["raw"] += len(raw_items)

    # 순서: A(무조건 제외) -> 중복 -> 상태 -> 가격0
    # 사용자가 고른 종류와 다른 종류 단어(예: 스틱형을 골랐는데 '침구', '핸디')가 제목에 있으면 A단계에서 뺀다.
    type_excludes: list[str] = []  # 단어 기반 종류 제외는 쓰지 않음: '스틱 핸디 2in1'처럼 맞는 매물도 빠짐 → AI 제목 분류(save_listing_review)로 대체
    stage_a_passed: list[dict[str, Any]] = []
    for raw in raw_items:
        item = normalizer(raw)
        name_lower = item["name"].lower()
        if not name_lower or any(kw in name_lower for kw in RULE_A_EXCLUDE_KEYWORDS) or any(w in name_lower for w in type_excludes):
            counts["excluded_rule_A"] += 1
            continue

        pid = item["product_id"]
        if pid:
            key = (item["source"], pid)
            if key in seen_ids:
                continue
            seen_ids.add(key)

        status_lower = item["status"].strip().lower()
        if status_lower in UNAVAILABLE_STATUSES:
            counts["excluded_status"] += 1
            continue

        price = item["price_krw"]
        if not price or price <= 0:
            continue

        stage_a_passed.append(item)

    # B단계 중간 가격은 '이번 get-dataset-items 결과 중 A·중복·상태·가격0을 통과한 매물' 기준으로 계산한다.
    # 매물이 5개 미만이면 B의 가격 기준(30%)은 쓰지 않고 단어 기준만 적용한다.
    batch_median: int | None = None
    if len(stage_a_passed) >= 5:
        batch_median = _compute_percentile(sorted(x["price_krw"] for x in stage_a_passed), 0.5)

    for item in stage_a_passed:
        name_lower = item["name"].lower()
        has_exclude_kw = any(kw in name_lower for kw in exclude_keywords)
        has_bundle_kw = any(kw in name_lower for kw in BUNDLE_ALLOW_KEYWORDS)
        if has_exclude_kw and not has_bundle_kw:
            is_acc_kw = any(kw in name_lower for kw in ACCESSORY_ONLY_KEYWORDS)
            is_acc_price = (batch_median is not None) and (item["price_krw"] < batch_median * ACCESSORY_PRICE_RATIO)
            if is_acc_kw or is_acc_price:
                counts["excluded_accessory"] += 1
                continue
        listings_all.append(item)

    # 시세 통계는 예산 필터 전 '부속품·제외 처리 후 남은 본체 매물' 기준으로 계산한다.
    body_prices = [x["price_krw"] for x in listings_all]
    price_stats = _compute_price_stats(body_prices)

    # 예산 필터 + C단계(rank_score 순, 같으면 match_score·최신순 정렬)
    budget_passed: list[dict[str, Any]] = []
    over_budget_count = 0
    for item in listings_all:
        if budget_max is not None and item["price_krw"] > budget_max:
            over_budget_count += 1
            continue
        budget_passed.append(item)

    filtered = _score_and_rank_listings(budget_passed, spec, template, price_stats.get("median"))
    counts["over_budget"] = over_budget_count

    filter_report = {
        "raw": counts["raw"],
        "excluded_rule_A": counts["excluded_rule_A"],
        "excluded_accessory": counts["excluded_accessory"],
        "excluded_status": counts["excluded_status"],
        "over_budget": over_budget_count,
        "final": len(filtered),
    }
    budget_suggestion = _compute_budget_suggestion(body_prices, over_budget_count, len(filtered))
    market_stats = {
        "search_terms": list(_SEARCH_TERMS.get(getattr(tool_context, "invocation_id", "") or "x", [])),
        "price_stats": price_stats,
        "filter_report": filter_report,
        "budget_suggestion": budget_suggestion,
    }

    tool_context.state["listings"] = filtered
    tool_context.state["listings_all"] = listings_all
    tool_context.state["shown_count"] = 0
    tool_context.state["_seen_ids"] = [list(k) for k in seen_ids]
    tool_context.state["_filter_counts"] = counts
    tool_context.state["market_stats"] = market_stats

    return {
        "total_filtered": len(filtered),
        "returned_count": min(15, len(filtered)),
        "listings": filtered[:15],
        "market_stats": market_stats,
    }


def filter_listings_by_budget(budget_max: str | int, tool_context) -> dict[str, Any]:
    """이미 가져온 예산 필터 전 본체 매물(listings_all)에서 budget_max 이하만 다시 골라 state['listings']를 갱신하고 상위 15개를 돌려준다."""
    parsed_budget = _parse_budget_max(budget_max)
    listings_all = list(tool_context.state.get("listings_all") or tool_context.state.get("listings") or [])
    spec = tool_context.state.get("spec", {}) or {}
    template = tool_context.state.get("template") or {}

    body_prices = [_parse_int(x.get("price_krw")) for x in listings_all if _parse_int(x.get("price_krw")) > 0]
    prev_stats = dict(tool_context.state.get("market_stats") or {})
    price_stats = prev_stats.get("price_stats") or _compute_price_stats(body_prices)

    budget_passed: list[dict[str, Any]] = []
    over_budget_count = 0
    for item in listings_all:
        price = _parse_int(item.get("price_krw"))
        if parsed_budget is not None and price > parsed_budget:
            over_budget_count += 1
            continue
        budget_passed.append(item)

    matched = _score_and_rank_listings(budget_passed, spec, template, price_stats.get("median"))
    tool_context.state["listings"] = matched
    tool_context.state["shown_count"] = 0

    prev_report = dict(prev_stats.get("filter_report") or {})
    updated_report = {
        "raw": prev_report.get("raw", len(listings_all)),
        "excluded_rule_A": prev_report.get("excluded_rule_A", 0),
        "excluded_accessory": prev_report.get("excluded_accessory", 0),
        "excluded_status": prev_report.get("excluded_status", 0),
        "over_budget": over_budget_count,
        "final": len(matched),
    }
    updated_stats = {
        "search_terms": list(prev_stats.get("search_terms") or []),
        "price_stats": price_stats,
        "filter_report": updated_report,
        "budget_suggestion": _compute_budget_suggestion(body_prices, over_budget_count, len(matched)),
    }
    tool_context.state["market_stats"] = updated_stats

    return {
        "budget_max": parsed_budget,
        "total_filtered": len(matched),
        "returned_count": min(15, len(matched)),
        "listings": matched[:15],
        "market_stats": updated_stats,
    }


def get_ranked_listings(offset: int = 0, limit: int = 3, tool_context=None) -> dict[str, Any]:
    """저장된 정렬 매물(state['listings'])에서 offset부터 limit개를 API 호출 없이 반환한다.
    예산을 '모르겠다'고 한 상태면 후보를 주지 않고, 먼저 시세를 알려 주고 예산을 물어보라고 돌려준다."""
    spec = tool_context.state.get("spec") or {}
    budget_val = str(((spec.get("fields") or {}).get("budget_max") or {}).get("value") or "").strip()
    if budget_val in ("미정", "모름", "모르겠음", ""):
        return {
            "listings": [],
            "need_budget": True,
            "message": "예산이 아직 정해지지 않았어요. 후보를 보여 주기 전에 price_stats로 시세를 쉬운 말로 알려 주고 예산을 물어보세요. "
                       "사용자가 예산을 정하면 save_spec_field 후 filter_listings_by_budget, 예산 상관없다고 하면 budget_max를 '상관없음'으로 저장한 뒤 다시 호출하세요.",
        }
    listings, _removed = _apply_model_checks(list(tool_context.state.get("listings") or []), tool_context.state.get("model_checks") or {}, tool_context.state.get("listing_review") or {})
    tool_context.state["listings"] = listings
    start = max(0, int(offset))
    count = max(0, int(limit))
    page = listings[start : start + count]
    total = len(listings)
    end = start + len(page)
    prev_shown = int(tool_context.state.get("shown_count") or 0)
    tool_context.state["shown_count"] = max(prev_shown, end)
    return {
        "listings": page,
        "offset": start,
        "returned_count": len(page),
        "total": total,
        "has_more": end < total,
        "remaining": max(0, total - end),
    }


# ---- 모델 단위 판단 ----
# 제목 글자만으로는 조건(흡입력 등)을 알 수 없으므로, 제목에서 모델명을 뽑아 모델별로 공식 스펙을 확인하고
# 꼭 필요한 조건에 '안 맞음'으로 확인된 모델의 매물은 코드가 뺀다. 판정은 AI, 빼기·순서는 코드.
MODEL_TOKEN = re.compile(r"(?<![A-Za-z0-9-])(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{2,}(?![A-Za-z0-9-])")
NOT_MODEL = re.compile(r"^(\d+(gb|tb|mb|hz|w|v|a|l|mah|mm|cm|kg|g|ms|k|p|t|in1)|i[3579](-\w+)?|r[3579]|rtx\d+|gtx\d+|ddr\d|usb\d?|win\d+|gen\d+|m[1-4]\w*|[a-z]?\d{4,})$", re.I)
MODEL_CANDIDATE_LIMIT = 5


def extract_model(text: str) -> str:
    for tok in MODEL_TOKEN.findall(text or ""):
        if not NOT_MODEL.match(tok):
            return tok.upper()
    return ""


def _apply_model_checks(listings: list[dict[str, Any]], checks: dict[str, Any], review: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], int]:
    """AI 제목 분류에서 '다른 종류'·'부속품'인 매물과 '안 맞음' 모델 매물은 빼고, '맞음' 모델을 앞으로(원래 순위 유지), 나머지는 그 뒤로."""
    review = review or {}
    ok, rest, no_model, removed = [], [], [], 0
    for item in listings:
        kind = review.get(str(item.get("product_id")))
        if kind in ("다른 종류", "부속품"):
            removed += 1
            continue
        m = extract_model(item.get("name", ""))
        verdict = (checks.get(m) or {}).get("verdict") if m else None
        item = dict(item)
        item["model"] = m
        item["model_check"] = verdict or "미확인"
        if verdict == "안 맞음":
            removed += 1
        elif verdict == "맞음":
            ok.append(item)
        elif not m or kind == "애매":
            no_model.append(item)  # 모델명이 없어 공식 스펙으로 확인할 수 없는 매물은 맨 뒤로
        else:
            rest.append(item)
    return ok + rest + no_model, removed


REVIEW_LIMIT = 40


def get_listings_for_review(tool_context) -> dict[str, Any]:
    """아직 AI가 분류하지 않은 매물의 제목·가격을 최대 40개 돌려준다 (API 호출 없음)."""
    listings = list(tool_context.state.get("listings") or [])
    done = tool_context.state.get("listing_review") or {}
    todo = [
        {"product_id": str(x.get("product_id")), "title": x.get("name", ""), "price_krw": x.get("price_krw")}
        for x in listings if str(x.get("product_id")) not in done
    ][:REVIEW_LIMIT]
    spec = tool_context.state.get("spec") or {}
    template = tool_context.state.get("template") or {}
    return {
        "category": template.get("category", ""),
        "user_conditions": {k: (v or {}).get("value") for k, v in (spec.get("fields") or {}).items() if isinstance(v, dict)},
        "listings": todo,
    }


def save_listing_review(reviews: list[dict[str, Any]], tool_context) -> dict[str, Any]:
    """제목 분류 저장. reviews: [{product_id, kind: '맞음'|'다른 종류'|'부속품'|'애매'}]. '다른 종류'·'부속품'은 코드가 뺀다."""
    store = dict(tool_context.state.get("listing_review") or {})
    errors = []
    for r in reviews or []:
        pid = str(r.get("product_id") or "").strip()
        kind = str(r.get("kind") or "").strip()
        if not pid or kind not in ("맞음", "다른 종류", "부속품", "애매"):
            errors.append(f"{r}: product_id와 kind('맞음'|'다른 종류'|'부속품'|'애매')가 필요해요")
            continue
        store[pid] = kind
    tool_context.state["listing_review"] = store
    listings, removed = _apply_model_checks(list(tool_context.state.get("listings") or []), tool_context.state.get("model_checks") or {}, store)
    tool_context.state["listings"] = listings
    return {"reviewed": len(store), "removed_listings": removed, "remaining_listings": len(listings), "errors": errors}


def get_model_candidates(tool_context) -> dict[str, Any]:
    """정렬된 매물에서 모델명을 뽑아 모델별로 묶고, 아직 판정 안 한 상위 모델 5개를 돌려준다(API 호출 없음)."""
    listings = list(tool_context.state.get("listings") or [])
    checks = tool_context.state.get("model_checks") or {}
    groups: dict[str, dict[str, Any]] = {}
    no_model = 0
    for item in listings:
        m = extract_model(item.get("name", ""))
        if not m:
            no_model += 1
            continue
        g = groups.setdefault(m, {"model": m, "count": 0, "example_title": item.get("name", "")})
        g["count"] += 1
    todo = [g for m, g in groups.items() if m not in checks][:MODEL_CANDIDATE_LIMIT]
    return {
        "models": todo,
        "already_checked": {m: c.get("verdict") for m, c in checks.items()},
        "total_models": len(groups),
        "listings_without_model": no_model,
    }


def save_model_checks(checks: list[dict[str, Any]], tool_context) -> dict[str, Any]:
    """모델별 판정을 저장하고 매물 목록을 다시 정리한다. checks: [{model, verdict: '맞음'|'안 맞음'|'확인 불가', reason}]"""
    store = dict(tool_context.state.get("model_checks") or {})
    errors = []
    for c in checks or []:
        m = str(c.get("model") or "").strip().upper()
        v = str(c.get("verdict") or "").strip()
        if not m or v not in ("맞음", "안 맞음", "확인 불가"):
            errors.append(f"{c}: model과 verdict('맞음'|'안 맞음'|'확인 불가')가 필요해요")
            continue
        store[m] = {"verdict": v, "reason": str(c.get("reason") or "")[:200]}
    tool_context.state["model_checks"] = store
    listings, removed = _apply_model_checks(list(tool_context.state.get("listings") or []), store, tool_context.state.get("listing_review") or {})
    tool_context.state["listings"] = listings
    return {
        "saved": len(store),
        "removed_listings": removed,
        "remaining_listings": len(listings),
        "errors": errors,
    }


def show_more(tool_context) -> dict[str, Any]:
    """이미 보여준 개수(state['shown_count']) 이후부터 MORE_PAGE_SIZE(5)개를 반환하고 shown_count를 증가시킨다."""
    listings = list(tool_context.state.get("listings") or [])
    start = max(0, int(tool_context.state.get("shown_count") or 0))
    page = listings[start : start + MORE_PAGE_SIZE]
    total = len(listings)
    new_shown = start + len(page)
    tool_context.state["shown_count"] = new_shown
    remaining = max(0, total - new_shown)
    return {
        "listings": page,
        "shown_count": new_shown,
        "returned_count": len(page),
        "total": total,
        "has_more": remaining > 0,
        "remaining": remaining,
    }


SEARCH_INSTRUCTION = """
너는 중고 전자제품 매물 검색 에이전트야.
전달받은 구매 조건을 바탕으로 번개장터 검색 도구를 사용해 매물을 찾아와.

규칙:
1. 검색어 전략(단계별 실행):
   - ① 기본: '기본 종류 + 품목'(사용자가 고른 종류, 예: '유선 청소기', '무선 청소기', '로봇청소기')을 판매자 말투로 1개 검색한다. 같은 조건이면 항상 같은 검색어가 되게 해. (예: '무선청소기', '노트북', '모니터 27인치')
   - ② 조건: 필수 조건 1개를 판매자 말투로 1개 검색한다. (예: '펫 청소기', '그램 노트북', 'USB-C 모니터')
   - ③ 보충: ①+② 필터 후 결과(market_stats.filter_report.final)가 10개 미만일 때만, 동의어나 대표 브랜드로 1번 더 검색한다. 10개 이상이면 더 검색하지 않는다.
   - 검색어에 가격, '이하', 사용자 상황, 문장은 절대 넣지 마.
2. 각 검색어마다 번개장터 검색 도구를 mode='search', order='date', maxItems=40으로 실행하고, get-dataset-items로 결과를 가져온다.
   - 빠르게: ①과 ②의 검색 실행은 같은 차례에 한꺼번에 호출해 (동시에 실행됨). 단, 결과 읽기(get-dataset-items)는 한 번에 하나씩 차례로 호출해 (결과를 합치는 계산이 꼬이지 않게).
3. 도구 실행이 실패하면 같은 검색어로 딱 1번만 다시 시도해. 그래도 실패하면 더 시도하지 말고 멈춰. (프록시 등 설정을 바꿔 가며 반복하지 마 — 비용이 든다)
4. get-dataset-items 도구가 돌려주는 목록은 이미 코드로 3단계 필터링·정렬된 상위 15개와 시세 통계(market_stats)다.
5. 끝나면 받은 목록과 market_stats(price_stats, filter_report, budget_suggestion)를 누락이나 왜곡 없이 돌려준다. 실패했으면 'SEARCH_FAILED: <짧은 이유>', 결과가 0개면 'NO_RESULTS'로 시작해서 돌려준다. 매물을 지어내지 마.
""".strip()

market_search_agent = LlmAgent(
    name="market_search_agent",
    model=build_retry_model("gemini-3.5-flash-lite"),
    instruction=SEARCH_INSTRUCTION,
    tools=[used_market],
    before_agent_callback=_reset_listings_on_new_search,
    before_tool_callback=_limit_actor_calls_and_strip_proxy,
    after_tool_callback=_filter_and_store_listings,
)
