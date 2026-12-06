"""화면(웹 UI)에 카드로 그릴 수 있게 추천 결과를 정리된 데이터로 저장하는 도구."""
from typing import Any

VALID_STATUS = {"met", "unmet", "unknown"}


def _find_listing(state, product_id: str) -> dict[str, Any] | None:
    for key in ("listings", "listings_all"):
        for item in state.get(key) or []:
            if str(item.get("product_id")) == str(product_id):
                return item
    return None


def present_cards(cards: list[dict[str, Any]], tool_context, mode: str = "top", stage: str = "final") -> dict[str, Any]:
    """추천 카드(최대 5개)를 화면용 데이터로 저장한다. 4단계에서 글로 설명하기 직전에 한 번 호출한다.

    Args:
        cards: 카드 목록. 각 항목:
            product_id: 매물 id (get_ranked_listings 결과의 product_id 그대로)
            badge: 추천 유형 (예: 종합 추천, 가성비, 거래 편의)
            checks: [{label: 조건 이름(쉬운 말), status: met|unmet|unknown, note: 짧은 근거}]
            caution: 주의할 점 한 줄
            questions: 판매자에게 물어볼 질문 2~3개
        mode: 'top'(상위 추천 카드, 기본) 또는 'more'(더 보기로 보여 준 매물의 상세 카드)
        stage: 'draft'(검증 전 초안, 화면에 먼저 표시) 또는 'final'(검증 반영, 기본)
    """
    saved, errors = [], []
    for i, c in enumerate(cards or []):
        if not isinstance(c, dict):
            errors.append(f"cards[{i}]는 객체여야 합니다.")
            continue
        listing = _find_listing(tool_context.state, c.get("product_id", ""))
        if not listing:
            errors.append(f"cards[{i}]: product_id '{c.get('product_id')}'를 매물 목록에서 찾을 수 없습니다. get_ranked_listings 결과의 product_id를 쓰세요.")
            continue
        checks = []
        for ch in c.get("checks") or []:
            if isinstance(ch, dict):
                st = str(ch.get("status") or "unknown").lower()
                checks.append({"label": str(ch.get("label") or ""), "status": st if st in VALID_STATUS else "unknown", "note": str(ch.get("note") or "")})
        saved.append({
            # 제목·가격·사진·링크는 AI가 아니라 실제 매물 데이터에서 가져온다(지어내기 방지).
            "product_id": listing.get("product_id"),
            "title": listing.get("name"),
            "price": listing.get("price_krw"),
            "image": listing.get("image_url"),
            "url": listing.get("url"),
            "status": listing.get("status"),
            "badge": str(c.get("badge") or "종합 추천"),
            "checks": checks,
            "caution": str(c.get("caution") or ""),
            "questions": [str(q) for q in (c.get("questions") or [])][:3],
            "verifying": stage == "draft",
        })
    if mode == "more":
        more = {c["product_id"]: c for c in (tool_context.state.get("more_cards") or [])}
        for c in saved:
            more[c["product_id"]] = c
        tool_context.state["more_cards"] = list(more.values())
        return {"saved": len(saved), "mode": "more", "errors": errors}
    if stage == "final" and mode != "more":
        # AI가 카드를 일부만 만들면 나머지가 상세 없이 목록으로만 보이므로, 받은 후보 수만큼 만들게 한다
        expected = min(5, len(tool_context.state.get("listings") or []))
        if len(saved) < expected:
            errors.append(f"카드가 {len(saved)}개뿐이에요. get_ranked_listings로 받은 매물 {expected}개를 모두 카드로 만들어 다시 present_cards를 호출하세요. 조건이 안 맞거나 확인 불가여도 빼지 말고 checks에 unmet/unknown으로 표시하세요 (빼기와 순서는 코드 몫).")
    if stage == "final":
        # 조건 '불충족'이 있는 카드는 뒤로 (순서만 바꿈, 빼지는 않음). 같은 그룹 안에서는 원래 순서 유지
        saved.sort(key=lambda c: sum(1 for ch in c.get("checks") or [] if ch.get("status") == "unmet"))
    tool_context.state["cards"] = saved[:5]
    return {"saved": len(saved[:5]), "errors": errors}
