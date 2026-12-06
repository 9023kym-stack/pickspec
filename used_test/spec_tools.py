"""질문 구체화 단계에서 쓰는 도구들. 질문지 검증·스펙 저장·종료 조건 판단은 코드가 한다."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TEMPLATE_DIR = Path(__file__).parent / "templates"
# 품목별 '구매 가이드 조사' 결과를 저장해 두는 곳. 같은 품목은 다시 검색하지 않고 재사용한다(빠르고 비용 0).
GUIDE_DIR = Path(__file__).parent / "guides"
# 질문이 길어져도 이 횟수를 넘기면 코드가 강제로 다음 단계로 넘긴다.
MAX_STATUS_CALLS = 8
MAX_TOTAL_FIELDS = 8
MAX_REQUIRED_FIELDS = 4


def _load_templates() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(TEMPLATE_DIR.glob("*.json"))]


def _normalize_template(template: dict[str, Any]) -> dict[str, Any]:
    """파일 템플릿의 필드에 priority가 없으면 required 기준으로 must/nice를 채운다."""
    normalized_fields = []
    for f in template.get("fields", []):
        item = dict(f)
        if "priority" not in item or item["priority"] not in ("must", "nice"):
            item["priority"] = "must" if item.get("required") else "nice"
        normalized_fields.append(item)
    return {
        "category": template.get("category", ""),
        "aliases": list(template.get("aliases", [])),
        "fields": normalized_fields,
        "exclude_keywords": list(template.get("exclude_keywords", [])),
    }


def _find_template(category: str | None) -> dict[str, Any] | None:
    """별명 정확 일치 또는 대표 이름(category)이 문장에 포함된 경우만 매칭한다."""
    c = (category or "").strip().lower()
    if not c:
        return None
    for t in _load_templates():
        rep_name = t["category"].strip().lower()
        aliases = [a.strip().lower() for a in t.get("aliases", [])]
        if c == rep_name or c in aliases or (rep_name and rep_name in c):
            return _normalize_template(t)
    return None


def _load_example_template() -> dict[str, Any]:
    monitor_path = TEMPLATE_DIR / "monitor.json"
    if monitor_path.exists():
        return _normalize_template(json.loads(monitor_path.read_text(encoding="utf-8")))
    templates = _load_templates()
    return _normalize_template(templates[0]) if templates else {"category": "", "fields": [], "exclude_keywords": []}


def _missing(template: dict[str, Any], fields: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"key": f["key"], "label": f["label"], "ask_hint": f.get("ask_hint", "")}
        for f in template.get("fields", [])
        if f.get("required") and f["key"] not in fields
    ]



def _guide_path(category: str) -> Path:
    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "_", (category or "").strip().lower()).strip("_")[:40] or "unknown"
    return GUIDE_DIR / f"{slug}.json"


def _load_guide(category: str) -> dict[str, Any] | None:
    try:
        p = _guide_path(category)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except Exception:
        return None


def save_buying_guide(category: str, criteria: list[dict[str, Any]], sources: list[str], tool_context) -> dict[str, Any]:
    """구매 가이드 조사 결과(품목별로 사람들이 확인하는 기준)를 저장한다. spec_verifier의 GUIDE 결과를 그대로 넘긴다.

    Args:
        category: 품목명 (예: 청소기)
        criteria: [{name: 기준 이름(쉬운 말), why: 왜 중요한지 한 줄, easy_question: 사용자에게 물을 쉬운 질문}]
        sources: 근거가 된 페이지 주소 목록
    """
    clean, errors = [], []
    for i, c in enumerate(criteria or []):
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            errors.append(f"criteria[{i}]에 name이 없습니다.")
            continue
        clean.append({
            "name": str(c.get("name")).strip(),
            "why": str(c.get("why") or "").strip(),
            "easy_question": str(c.get("easy_question") or "").strip(),
        })
    urls = [str(u).strip() for u in (sources or []) if str(u).strip().startswith("http")]
    if not clean:
        return {"saved": False, "errors": errors or ["criteria가 비어 있습니다."]}
    if not urls:
        return {"saved": False, "errors": ["출처(sources)가 없는 기준은 저장하지 않습니다. 찾은 페이지 주소를 넣으세요."]}
    guide = {"category": (category or "").strip(), "criteria": clean[:8], "sources": urls[:5],
             "saved_at": datetime.now(timezone.utc).isoformat()}
    tool_context.state["buying_guide"] = guide
    try:
        GUIDE_DIR.mkdir(exist_ok=True)
        _guide_path(category).write_text(json.dumps(guide, ensure_ascii=False, indent=2), encoding="utf-8")
        stored = True
    except Exception:
        stored = False  # 파일 저장이 안 되는 환경이어도 이번 대화에서는 쓸 수 있다
    return {"saved": True, "stored_for_reuse": stored, "criteria_count": len(guide["criteria"]), "errors": errors}

def get_template(category: str, tool_context) -> dict[str, Any]:
    """품목의 참고 템플릿 또는 예시를 가져온다. 어떤 품목이든 지원하며, 다른 품목으로 바뀌면 상태를 초기화한다.

    Args:
        category: 사용자가 말한 품목 (예: 모니터, 노트북, 커피머신)
    """
    t = _find_template(category)
    resolved_category = t["category"] if t else (category or "").strip()

    prev_spec = dict(tool_context.state.get("spec") or {})
    prev_cat = (prev_spec.get("category") or "").strip().lower()
    changed = bool(prev_cat) and prev_cat != resolved_category.lower()

    if changed:
        tool_context.state["template"] = None
        tool_context.state["status_calls"] = 0
        tool_context.state["confirmed"] = False
        spec = {
            "category": resolved_category,
            "fields": {},
            "trade": {},
            "approved": False,
        }
    else:
        spec = {
            "category": resolved_category,
            "fields": dict(prev_spec.get("fields") or {}),
            "trade": dict(prev_spec.get("trade") or {}),
            "approved": bool(prev_spec.get("approved", False)),
        }
    tool_context.state["spec"] = spec

    guide = _load_guide(resolved_category)
    tool_context.state["buying_guide"] = guide
    if t:
        # 기존 모니터 등 매칭된 파일 템플릿은 set_question_plan 없이도 동작하도록 기본값으로 저장한다.
        tool_context.state["template"] = t
        return {"supported": True, "matched": True, "reference": t, "buying_guide": guide, "guide_needed": False}

    return {
        "supported": True,
        "matched": False,
        "category": resolved_category,
        "example": _load_example_template(),
        "buying_guide": guide,
        # 저장된 가이드가 없으면, 질문지를 만들기 전에 구매 가이드를 먼저 조사해야 한다.
        "guide_needed": guide is None,
    }


def set_question_plan(
    category: str,
    fields: list[dict[str, Any]],
    exclude_keywords: list[str],
    tool_context,
) -> dict[str, Any]:
    """품목과 사용자 상황에 맞는 질문지(템플릿)를 검증하고 state['template']에 저장한다.

    재호출하면 기존 질문지의 같은 key는 수정하고 새 key는 추가한다.

    Args:
        category: 품목명 (예: 노트북)
        fields: 질문 항목 목록. 각 항목은 key, label, ask_hint, required, priority(must|nice), map(선택), guide(선택: 이 질문이 나온 구매 가이드 기준의 name 그대로)
        exclude_keywords: 제목에 들어가면 제외할 부속품/비관련 키워드 목록
    """
    cat = (category or "").strip()
    errors: list[str] = []
    if not cat:
        errors.append("category가 비어 있습니다.")

    if not isinstance(fields, list) or not fields:
        errors.append("fields는 1개 이상의 항목 리스트여야 합니다.")
        return {"saved": False, "errors": errors}

    incoming_keys: set[str] = set()
    normalized_incoming: list[dict[str, Any]] = []
    for idx, raw in enumerate(fields):
        if not isinstance(raw, dict):
            errors.append(f"fields[{idx}]는 dict여야 합니다.")
            continue
        key = str(raw.get("key") or "").strip()
        label = str(raw.get("label") or "").strip()
        ask_hint = str(raw.get("ask_hint") or "").strip()
        required = bool(raw.get("required", False))
        priority = str(raw.get("priority") or ("must" if required else "nice")).strip().lower()

        if not key:
            errors.append(f"fields[{idx}]에 key가 없습니다.")
            continue
        if key in incoming_keys:
            errors.append(f"중복된 key가 있습니다: {key}")
            continue
        incoming_keys.add(key)

        if not label:
            errors.append(f"{key}: label이 비어 있습니다.")
        if not ask_hint:
            errors.append(f"{key}: ask_hint(쉬운 질문)가 필수입니다.")
        if priority not in ("must", "nice"):
            errors.append(f"{key}: priority는 'must' 또는 'nice'여야 합니다.")

        entry: dict[str, Any] = {
            "key": key,
            "label": label,
            "ask_hint": ask_hint,
            "required": required,
            "priority": priority,
        }
        if isinstance(raw.get("map"), dict):
            entry["map"] = dict(raw["map"])
        if str(raw.get("guide") or "").strip():
            entry["guide"] = str(raw.get("guide")).strip()  # 구매 가이드 기준 name (그 기준에서 나온 질문일 때)
        normalized_incoming.append(entry)

    # 같은 품목의 기존 질문지가 있으면 key 기준으로 추가/수정한다.
    existing_tpl = tool_context.state.get("template")
    if isinstance(existing_tpl, dict) and (existing_tpl.get("category") or "").strip().lower() == cat.lower():
        merged_map: dict[str, dict[str, Any]] = {
            f["key"]: dict(f) for f in existing_tpl.get("fields", []) if isinstance(f, dict) and f.get("key")
        }
        for entry in normalized_incoming:
            merged_map[entry["key"]] = entry
        final_fields = list(merged_map.values())
    else:
        final_fields = normalized_incoming

    if len(final_fields) > MAX_TOTAL_FIELDS:
        errors.append(f"전체 항목 수는 최대 {MAX_TOTAL_FIELDS}개까지 가능합니다 (현재 {len(final_fields)}개).")

    required_count = sum(1 for f in final_fields if f.get("required"))
    if required_count > MAX_REQUIRED_FIELDS:
        errors.append(f"required 항목은 최대 {MAX_REQUIRED_FIELDS}개까지 가능합니다 (현재 {required_count}개).")

    budget_field = next((f for f in final_fields if f["key"] == "budget_max"), None)
    if not budget_field or not budget_field.get("required"):
        errors.append("budget_max 항목이 필수이며 required=True여야 합니다.")

    if errors:
        return {"saved": False, "errors": errors}

    clean_excludes = [str(kw).strip() for kw in (exclude_keywords or []) if str(kw).strip()]
    new_template = {
        "category": cat,
        "fields": final_fields,
        "exclude_keywords": clean_excludes,
    }
    tool_context.state["template"] = new_template

    spec = dict(tool_context.state.get("spec") or {})
    spec["category"] = cat
    spec.setdefault("fields", {})
    spec.setdefault("trade", {})
    spec.setdefault("approved", False)
    tool_context.state["spec"] = spec

    return {"saved": True, "template": new_template}


def save_spec_field(
    field_key: str,
    value: str,
    user_words: str,
    tool_context,
    confidence: str = "확인됨",
) -> dict[str, Any]:
    """사용자의 답을 전문 용어 값으로 바꿔 주문서(스펙)에 저장한다.

    Args:
        field_key: 질문지의 필드 key (예: connection)
        value: 전문 용어로 바꾼 값 (예: USB-C). 예산은 원 단위 숫자 문자열
        user_words: 사용자가 실제로 한 말 원문
        confidence: '확인됨' 또는 '추정' (기본값 '확인됨')
    """
    template = tool_context.state.get("template")
    if not isinstance(template, dict):
        return {"saved": False, "error": "먼저 get_template 또는 set_question_plan을 호출하세요."}

    valid = {f["key"] for f in template.get("fields", [])}
    if field_key not in valid:
        return {"saved": False, "error": f"알 수 없는 필드: {field_key}", "valid_fields": sorted(valid)}

    conf = confidence if confidence in ("확인됨", "추정") else "확인됨"
    spec = dict(tool_context.state.get("spec") or {})
    spec.setdefault("category", template.get("category", ""))
    fields = dict(spec.get("fields") or {})
    fields[field_key] = {"value": value, "user_words": user_words, "confidence": conf}
    spec["fields"] = fields
    spec.setdefault("trade", {})
    spec.setdefault("approved", False)
    tool_context.state["spec"] = spec
    return {"saved": True, "missing_required": _missing(template, fields)}


def save_trade_field(
    tool_context,
    region: str = "",
    shipping: str = "",
    condition: str = "",
) -> dict[str, Any]:
    """거래 조건(지역, 배송/직거래 방식, 제품 상태)을 선택적으로 저장한다.

    Args:
        region: 희망 거래 지역 (예: 서울 강남구)
        shipping: 거래 방식 (예: 직거래, 택배, 무관)
        condition: 희망 상태 (예: 미개봉, S급, 사용감 무관)
    """
    spec = dict(tool_context.state.get("spec") or {})
    trade = dict(spec.get("trade") or {})
    if region.strip():
        trade["region"] = region.strip()
    if shipping.strip():
        trade["shipping"] = shipping.strip()
    if condition.strip():
        trade["condition"] = condition.strip()
    spec["trade"] = trade
    tool_context.state["spec"] = spec
    return {"saved": True, "trade": trade}


def get_spec_status(tool_context) -> dict[str, Any]:
    """주문서가 다 채워졌는지(질문을 끝내도 되는지) 코드로 판단한다. 사용자 답을 받을 때마다 호출한다."""
    template = tool_context.state.get("template")
    if not isinstance(template, dict):
        return {"done": False, "error": "먼저 get_template 또는 set_question_plan을 호출하세요."}

    calls = int(tool_context.state.get("status_calls", 0)) + 1
    tool_context.state["status_calls"] = calls

    spec = tool_context.state.get("spec") or {}
    fields = spec.get("fields") or {}
    missing = _missing(template, fields)
    done = (not missing) or calls >= MAX_STATUS_CALLS
    return {
        "category": template.get("category", ""),
        "filled": {k: v["value"] for k, v in fields.items()},
        "missing_required": missing,
        "done": done,
        "stopped_by_limit": bool(missing) and done,
        "turn": calls,
    }


def confirm_spec(tool_context, exclude_type_words: list[str] | None = None) -> dict[str, Any]:
    """사용자가 정리된 내용이 맞다고 확인했을 때 호출한다. must/nice를 나눈 최종 스펙을 돌려준다.
    exclude_type_words: 사용자가 고른 기본 종류와 '다른 종류'를 뜻하는 제목 단어 (예: 스틱형을 골랐으면 다른 종류 이름들). 제목에 있으면 무조건 뺀다."""
    template = tool_context.state.get("template")
    if not isinstance(template, dict):
        return {"confirmed": False, "error": "먼저 get_template 또는 set_question_plan을 호출하세요."}
    words = [str(w).strip() for w in (exclude_type_words or []) if len(str(w).strip()) >= 2][:12]
    template = dict(template)
    template["exclude_type_words"] = words
    tool_context.state["template"] = template

    spec = dict(tool_context.state.get("spec") or {})
    spec["approved"] = True
    tool_context.state["spec"] = spec
    tool_context.state["confirmed"] = True

    fields = spec.get("fields") or {}
    priority_map = {f["key"]: f.get("priority", "nice") for f in template.get("fields", [])}

    must_specs: dict[str, Any] = {}
    nice_specs: dict[str, Any] = {}
    for k, v in fields.items():
        if priority_map.get(k) == "must":
            must_specs[k] = v
        else:
            nice_specs[k] = v

    return {
        "confirmed": True,
        "approved": True,
        "category": template.get("category", ""),
        "must": must_specs,
        "nice": nice_specs,
        "spec": {k: v["value"] for k, v in fields.items()},
        "trade": spec.get("trade") or {},
        "exclude_keywords": template.get("exclude_keywords", []),
        "exclude_type_words": words,
    }
