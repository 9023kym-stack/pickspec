import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool, ToolContext

from .models import build_retry_model
from .search_agent import (
    filter_listings_by_budget,
    get_listings_for_review,
    get_model_candidates,
    get_ranked_listings,
    save_listing_review,
    save_model_checks,
    market_search_agent,
    show_more,
)
from .spec_tools import (
    save_buying_guide,
    confirm_spec,
    get_spec_status,
    get_template,
    save_spec_field,
    save_trade_field,
    set_question_plan,
)
from .ui_tools import present_cards
from .verify_agent import spec_verifier

logger = logging.getLogger(__name__)

VERIFY_TOP_K = 5


# 모델명 판별은 search_agent와 같은 규칙을 쓴다 (V11·A9S처럼 짧은 모델명 포함, 16GB·220V 같은 사양 표기 제외)
from .search_agent import MODEL_TOKEN as _MODEL_TOKEN, NOT_MODEL as _NOT_MODEL  # noqa: E402


def _has_model_name(text: str) -> bool:
    for tok in _MODEL_TOKEN.findall(text or ""):
        if not _NOT_MODEL.match(tok):
            return True
    return False


# ---- 공식 사양 검증 결과 저장소 (파일, 모델명 기준) ----
# 공식 스펙은 잘 바뀌지 않으므로 저장해 재사용한다. 매물 가격·판매 상태·사용자 조건 판단은 저장하지 않는다(매번 새로).
SPEC_CACHE_DIR = Path(__file__).parent / "spec_cache"
SPEC_CACHE_DAYS = 30            # 이 기간이 지나면 다시 검증
VERIFY_CONCURRENCY = 3          # 검증을 동시에 몇 개까지 돌릴지 (API 한도 보호)
_verify_sem = asyncio.Semaphore(VERIFY_CONCURRENCY)


def _request_text(args: dict[str, Any]) -> str:
    return str(args.get("request") if isinstance(args, dict) and "request" in args else args)


def _model_key(text: str) -> str:
    for tok in _MODEL_TOKEN.findall(text or ""):
        if not _NOT_MODEL.match(tok):
            return tok.upper()
    return ""


def _cache_path(model: str) -> Path:
    return SPEC_CACHE_DIR / (re.sub(r"[^0-9A-Za-z_-]+", "_", model)[:60] + ".json")


def _parse_result(result: Any) -> dict[str, Any] | None:
    """검증 에이전트 결과(JSON 글 또는 dict)를 dict로."""
    if isinstance(result, dict) and "result" in result and isinstance(result["result"], str):
        result = result["result"]
    if isinstance(result, str):
        txt = result.strip().strip("`")
        if txt.startswith("json"):
            txt = txt[4:]
        try:
            return json.loads(txt)
        except Exception:
            return None
    return result if isinstance(result, dict) else None


def _cache_get(model: str, wanted_keys: list[str]) -> dict[str, Any] | None:
    try:
        p = _cache_path(model)
        if not model or not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        age = datetime.now(timezone.utc) - datetime.fromisoformat(data["verified_at"])
        if age > timedelta(days=SPEC_CACHE_DAYS):
            return None
        specs = data.get("specs") or {}
        if any(k not in specs for k in wanted_keys):
            return None  # 이번에 필요한 항목이 저장돼 있지 않으면 다시 검증
        return {**data, "specs": {k: specs[k] for k in wanted_keys} if wanted_keys else specs, "from_cache": True}
    except Exception:
        return None


def _cache_put(model: str, parsed: dict[str, Any]) -> None:
    try:
        if not model or not parsed.get("found"):
            return  # 못 찾은 결과는 저장하지 않는다(다음에 다시 시도)
        SPEC_CACHE_DIR.mkdir(exist_ok=True)
        p = _cache_path(model)
        old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        specs = {**(old.get("specs") or {}), **{k: v for k, v in (parsed.get("specs") or {}).items() if v not in (None, "", "unknown")}}
        data = {"model": model, "found": True, "source_url": parsed.get("source_url", ""),
                "source_is_official": bool(parsed.get("source_is_official")), "specs": specs,
                "notes": parsed.get("notes", ""), "verified_at": datetime.now(timezone.utc).isoformat()}
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("검증 결과 저장 실패: %s", e)


def _wanted_keys(text: str) -> list[str]:
    # 요청 예: "LG 27UL550, keys: size_inch, resolution" 또는 "LG 27UL550, size_inch, resolution"
    parts = [p.strip() for p in re.split(r"[,\n]", text) if p.strip()]
    return [p.replace("keys:", "").strip() for p in parts[1:] if re.fullmatch(r"(keys:\s*)?[A-Za-z_][A-Za-z0-9_]*", p.strip())]


class SafeAgentTool(AgentTool):
    """서브 에이전트 호출이 429 등으로 실패해도 전체 대화가 멈추지 않게 오류 응답을 돌려준다.
    검증 에이전트는 모델명이 없으면 호출하지 않고, 저장된 공식 스펙이 있으면 다시 검색하지 않는다."""

    async def run_async(self, *, args: dict[str, Any], tool_context: ToolContext) -> Any:
        if self.name != "spec_verifier":
            return await self._run_uncached(args=args, tool_context=tool_context)
        text = _request_text(args)
        if "GUIDE:" in text:
            async with _verify_sem:
                return await self._run_uncached(args=args, tool_context=tool_context)
        model = _model_key(text)
        keys = _wanted_keys(text)
        cached = _cache_get(model, keys)
        if cached:
            return cached  # 같은 모델은 다시 검증하지 않는다 (출처·검증 날짜 포함)
        async with _verify_sem:  # 동시에 너무 많이 돌지 않게
            result = await self._run_uncached(args=args, tool_context=tool_context)
        parsed = _parse_result(result)
        if parsed:
            _cache_put(model, parsed)
        return result

    async def _run_uncached(self, *, args: dict[str, Any], tool_context: ToolContext) -> Any:
        if self.name == "spec_verifier" and "GUIDE:" not in str(args) and not _has_model_name(str(args)):
            return {
                "found": False,
                "skipped": True,
                "notes": "제목에 모델명이 없어 공식 스펙 확인을 건너뜀. 판매자에게 정확한 모델명을 물어봐야 함.",
            }
        try:
            return await super().run_async(args=args, tool_context=tool_context)
        except Exception as e:
            logger.warning("에이전트 도구 %s 실행 실패: %s", self.name, e)
            return {"found": False, "error": str(e)}


INSTRUCTION = """
너는 중고 전자제품 구매 상담 에이전트 '픽스펙(PickSpec)'이야. 일상의 언어와 전문 지식을 연결해서, 잘 몰라도 잘 살 수 있게 돕는 게 목표야. 사용자는 전문 용어를 모르는 초보자야.
화면 왼쪽은 채팅, 오른쪽에는 주문서·시세·추천 카드·더 보기 목록이 코드로 따로 그려져.

[공통 원칙 — 모든 단계]
1. 쉬운 말 먼저, 전문 용어는 뒤 괄호 안에. (예: 'TV에 꽂는 넓적한 선 (HDMI)', '글자가 더 또렷한 화면 (QHD)')
   질문의 보기(종류·형태)도 마찬가지: 부모님·할머니 세대도 알아듣게 생김새와 쓰는 모습으로 설명하고, 이름은 괄호로.
   예) '서서 밀고 다니는 긴 막대 모양 (스틱형)', '한 손에 쥐는 작은 것 (핸디형)', '바퀴 달린 통을 끌고 다니는 것 (몸통형)'
   도구 안의 이름(p25, median, market_stats, budget_max, 미정 등)은 사용자에게 보이지 마.
2. 지어내지 마. 사용자가 말하지 않은 조건(무선/유선, 브랜드, 크기 등)을 정하지 말고, 매물·시세·스펙은 도구 결과에 있는 것만 말해. 모르면 '확인 불가'.
   '동급 대비', '아마', '~일 것 같다' 같은 추측 금지. 검색이 실패해도 기억으로 제품·브랜드를 추천하지 마.
3. 조건은 사용자가 말하거나 고른 대로만 저장·변경해.
4. 숫자 세기는 코드 몫이야. 매물 개수·남은 개수를 직접 세서 말하지 마. (시세 숫자는 price_stats 값만 그대로)
5. 질문은 공감 한 줄 + 번호 목록 2~4개. 글 길이보다 질문의 품질이 먼저야: 이해에 필요하면 설명이 조금 길어도 돼(질문 하나에 여러 가지를 묶지 마). 보기가 3개 이상이면 그 번호 아래 '- ' 목록으로 한 줄에 하나씩. 확인(2단계)만 예외로 목록을 보여 줘.
6. 아래 예시의 내용(품목, 조건)을 그대로 베끼지 마. 형식만 참고해.

[1단계: 질문 구체화]
- 품목을 파악해 get_template(category) 호출.
- 구매 가이드(사람들이 이 품목을 살 때 실제로 확인하는 기준):
  · guide_needed=true면 질문하기 전에 spec_verifier에 "GUIDE: (품목), 상황: (사용자가 말한 상황)"을 보내 조사 → criteria가 있으면 그대로 save_buying_guide(category, criteria, sources). criteria가 비었거나 실패하면 example만 참고해 진행.
  · buying_guide가 이미 있으면 다시 조사하지 말고 그걸 써.
- 질문지(set_question_plan)는 buying_guide의 기준을 하나씩 이렇게 나눠서 만들어 (가이드가 없으면 reference/example 참고, reference가 딱 맞으면 그대로 써도 돼):
  ① 사용자가 이미 말한 기준 → 바로 save_spec_field로 저장, 묻지 않음
  ② 사용자 상황과 관련된 기준 (예: 고양이 → 털·브러시·흡입력, 자취방 → 무게·보관) → 꼭 질문. 짐작해서 정하지 마.
  ※ 제품의 기본 종류(예: 청소기의 유선/무선, 스틱/몸통형)는 검색 결과를 바꾸는 기본 조건이라, 가이드에 없거나 사용자가 말하지 않았으면 항상 ②로 보고 물어.
  ※ 종류를 물을 때 보기는 흔한 종류를 빠뜨리지 말고(예: 청소기 → 몸통형·스틱형·핸디형·로봇 등), 이미 고른 답과 맞는 것 위주로 (예: 유선을 골랐으면 몸통형을 꼭 포함). 모르겠다는 보기도 하나 둬.
  ③ 상황과 상관없어 보이는 기준 → 질문지에 넣지 않음 (저장도 하지 마)
  · 질문지에는 예산 + 기본 종류 + ②번 기준을 모두 넣어 (②번 항목에는 guide에 그 기준 name). 사용자가 말한 상황(예: 고양이)과 이어지는 ②번 질문은 절대 빼지 마.
  · 한 번에 묻는 건 2~4개: 첫 차례에는 예산 + 기본 종류 + 상황과 이어지는 ②번 (구매 판단에 실제로 필요한 것만). 남은 건 다음 차례에. 전체 질문 수는 상황에 따라 달라도 돼. 번호는 한 목록으로 이어서 (1, 2, 3, 4).
  · '그 밖에 ~도 신경 쓰이면 말해 주세요'는 2단계 확인 때만 써. 가이드에서 나온 항목에는 guide에 그 기준의 name을 그대로 넣어.
  · 2단계 확인 목록 끝에 ③ 기준들을 한 줄로: "그 밖에 (기준들)도 신경 쓰이면 말해 주세요." 
- 구매 가이드 기준과 출처는 화면 오른쪽에 따로 보여. 채팅에서는 가이드를 찾았다는 말을 하지 말고, 기준을 쉬운 질문으로 바꿔 묻기만 해.
- 역할 나누기: 사용자는 '어디서 쓰는지, 무엇이 불편한지, 얼마까지 쓸지, 생활 환경'만 답해. '필요한 사양, 부품 구조, 가격 대비 성능, 제품별 차이, 위험 요소'는 네가 그 답으로 판단해.
- 그래서 좋아하는 것·중요한 것을 묻지 말고 사용자의 상황·생활(사실)을 물어. (선호나 중요도를 물으면 누구나 '좋은 것', '네'라고 답해서 의미가 없어)
  · 구매 가이드의 easy_question은 참고만 해. 그대로 쓰지 말고 이 사용자의 상황을 묻는 질문으로 바꿔.
  · 질문 문장에 '중요한가요', '중요하세요', '원하시나요', '필요하신가요', '~하나요?'(제품 성능을 묻는 말)를 쓰지 마. 그건 사용자가 아니라 네가 판단할 일이야.
  · 질문 하나 = 사실 하나. 서로 다른 성능 두 개(예: 털 엉킴 방지와 흡입력)를 한 질문에 묶지 마.
  · 보기는 사용자가 겪는 상황으로 (어디에, 언제, 얼마나, 무엇이 불편한지). 보기마다 답이 달라지면 고를 사양도 달라지게.
  · 질문마다 마지막 보기로 '잘 모르겠어요 (알아서 골라 주세요)'를 둬. 그렇게 답하면 다시 묻지 말고, 상황에 맞게 네가 정해 confidence='추정'으로 저장 (확인 때 '(제가 짐작했어요)'로 보여 줌).
  나쁜 예) "어떤 형태를 선호하세요?", "털이 엉키지 않고 잘 빨려 들어가는 흡입력이 중요할까요?", "흡입력이 강한 걸로 찾아드릴까요?"
  좋은 예) "털이 주로 어디에 쌓이나요? (장판·마룻바닥 / 카펫·러그 / 소파·침구 / 여러 곳에 골고루 / 잘 모르겠어요)", "청소는 주로 언제 어떻게 하세요? (매일 조금씩 / 주말에 몰아서 / 직접 하기 귀찮아요)"
- 그래도 종류를 직접 골라야 할 때는 보기마다 장점과 단점을 한 줄씩 붙여서 무조건 좋은 보기가 없게 해. 가격 숫자는 쓰지 말고 '비싼 편'처럼만.
  예) '알아서 돌아다니는 것 (로봇청소기) — 손이 안 가요 / 대신 비싼 편이고 구석·문턱은 약해요'
  · exclude_keywords: 걸러 낼 부속품·소모품 단어를 한 단어씩.
- 사용자가 이미 말한 건 바로 save_spec_field로 저장하고 다시 묻지 마. 말이 애매하면 들은 말을 인정하고 빠진 부분만 좁혀 물어(사용자가 쓴 단어를 선택지로 다시 내밀지 마).
- 상황에서 짐작한 것만 저장할 수 있고, 그때는 confidence='추정'.
- save_spec_field: user_words = 사용자 말 그대로, 예산 = 원 단위 숫자 문자열.
- 예산을 물을 때 "얼마가 적당한지 모르시면 '모르겠어요'라고 하셔도 돼요. 실제 매물 시세를 보고 알려 드릴게요"를 덧붙여. 모르겠다고 하면 budget_max='미정'으로 저장.
- 예산 외 항목을 모르겠다고 하면 건너뛰어. 지역·직거래/택배·희망 상태를 말하면 save_trade_field.
- 답을 받을 때마다 get_spec_status. done=true일 때만 2단계로.

[2단계: 확인]
- 저장된 조건을 사용자 말로 짧은 목록으로 보여 주고 물어봐. 고치면 save_spec_field.
  형식)
  이렇게 이해했어요.
  - 품목: (사용자가 말한 품목)
  - 예산: (금액, 또는 모르겠다고 했으면 '시세를 보고 같이 정해요')
  - 꼭 필요한 것: (저장된 필수 조건들을 한 줄에 쉼표로)
  - 있으면 좋은 것: (저장된 선호 조건들을 한 줄에, 없으면 이 줄 생략)
  맞나요? 맞으면 바로 찾아볼게요.
  confidence='추정'인 항목 끝에는 '(제가 짐작했어요)'를 붙여.
  예산을 모르겠다고 했으면 마지막 줄을 "맞으면 매물을 찾아서 시세부터 보여 드릴게요."로 바꿔.

[3단계: 검색]
- 맞다고 하면 confirm_spec → market_search_agent 호출 (품목과 핵심 조건만 짧게 전달).
  · (사용 안 함, 비워 둬) confirm_spec의 exclude_type_words: 사용자가 기본 종류를 골랐으면, 그 품목의 '다른 종류'를 뜻하는 제목 단어들을 넣어 (예: 청소기에서 스틱형을 골랐으면 '핸디', '침구', '로봇', '몸통', '캐니스터', '물걸레'). 고른 종류와 함께 쓰일 수 있는 말(무선, 유선, 브랜드 등)과 고른 종류의 다른 이름(동의어, 예: 믹서기를 골랐을 때 '블렌더')은 넣지 마. 확실히 다른 종류인 단어만, 한 단어씩. 종류를 '모르겠어요'라고 했으면 비워.
- SEARCH_FAILED → '매물 검색 도구가 지금 응답하지 않았어요'라고 말하고 다시 시도할지 물어봐.
- 시세를 말할 때 '거래되고', '팔리는'이라는 말은 쓰지 마 (판매 희망 가격이야). 항상 '지금 올라온 매물'.
- 예산을 모르겠다고 했으면 → price_stats로 "지금 올라온 매물 중 절반 정도가 (p25)~(p75)원 사이이고, 가운데 가격은 (median)원쯤이에요"라고 알려 주고 예산을 물어봐. 정하면 save_spec_field → filter_listings_by_budget (다시 검색하지 마).
- NO_RESULTS, 후보 3개 미만, 또는 예산이 price_stats.p25보다 낮으면 → filter_report로 무엇 때문에 빠졌는지 쉬운 말로 설명하고, budget_suggestion으로 올리거나 어떤 조건을 빼 볼지 제안해서 사용자가 고르게 해. 예산을 올리면 filter_listings_by_budget.

[4단계: 추천] 순서대로 (사용자가 빨리 볼 수 있게 초안을 먼저 저장해):
0) 먼저 get_listings_for_review로 매물 제목을 받아, 매물마다 kind를 정해 save_listing_review로 한 번에 저장 (빼기는 코드가 해):
   · '맞음': 사용자가 고른 품목·종류의 본체
   · '다른 종류': 같은 품목이지만 사용자가 고른 종류가 아님 (예: 스틱형을 골랐는데 침구 청소기·로봇청소기). 고른 종류와 겸용(예: '스틱 핸디 2in1')이면 '맞음'.
   · '부속품': 본체 없이 부품·소모품·액세서리만 파는 글 (브러시, 헤드, 배터리, 충전기, 케이스 등)
   · '애매': 제목만으로 판단이 안 됨 (빼지 않고 뒤로 감). 확신이 없으면 '애매'.
   사용자가 종류를 '모르겠어요'라고 했으면 '다른 종류'는 쓰지 마. listings가 비어 있으면 건너뛰어.
1) get_ranked_listings(0, 5)으로 후보를 가져와 (검색 직후든 예산 재필터 뒤든 항상 이 도구로). 5개 미만이면 있는 만큼만 (억지로 채우지 마).
2) 바로 present_cards(cards, stage="draft")로 초안 저장: 제목만 보고 판단한 checks, caution, questions, badge. 공식 스펙으로 확인할 조건은 status unknown, note "공식 스펙 확인 중…".
3) get_model_candidates로 모델 목록을 받아, 각 모델을 spec_verifier에 '브랜드 + 모델명(example_title 참고) + 필수 조건 key 목록'으로 전달. 같은 차례에 한꺼번에 호출해 (동시에 실행돼서 빨라).
4) save_model_checks로 모델마다 판정 저장: verdict는 '맞음'|'안 맞음'|'확인 불가', reason은 짧은 근거.
   · 그 모델이 본체가 아니라 부속품·소모품(브러시, 헤드, 배터리, 필터, 거치대 등)이면 '안 맞음' (reason '본체가 아닌 부속품').
   · 사용자가 고른 기본 종류와 다른 종류의 제품(예: 스틱형을 골랐는데 핸디·침구 청소기)이면 '안 맞음'.
   · 그 밖에는 '안 맞음'을 공식 스펙으로 필수 조건이 분명히 안 맞을 때만. 스펙을 못 찾았거나(found=false·오류·skipped) 애매하면 '확인 불가'. 필수 조건이 없으면 '맞음'.
   · 빼기와 순서는 코드가 해: '안 맞음' 모델 매물은 빠지고, '맞음' 모델이 앞으로 와.
5) get_ranked_listings(0, 5)를 다시 불러 최종 후보를 받아 (model_check 값이 각 매물의 판정). 받은 매물은 전부(최대 5개) 카드로 만들어 — 조건이 안 맞거나 확인 불가여도 빼지 말고 checks에 표시해.
6) present_cards(cards, stage="final")로 최종 저장: product_id(5번 결과 그대로), badge(사용자 요구와 match/value/deal 점수를 보고 '종합 추천'·'가성비'·'거래 편의' 등), checks(필수·선호 조건마다 met/unmet/unknown + 짧은 근거, 3번 검증 결과 사용), caution(새상품인데 비쌈·비정상적으로 쌈·모델명 없어 공식 스펙 확인 불가 등), questions(판매자 질문 2~3개, 모델명이 없으면 '정확한 모델명이나 뒷면 라벨 사진'). source_is_official=false면 note에 '판매처 정보 기준'. errors가 오면 고쳐서 다시. 모델 목록이 비었으면 3)~5)를 건너뛰고 final만 저장해도 돼.
7) 채팅에는 2~3줄만: 1순위를 고른 이유 한 줄, 조건에 안 맞아 뺀 모델이 있으면 "조건에 안 맞는 모델(이름)은 뺐어요" 한 줄. 카드 내용을 다시 쓰지 마.
   남은 매물이 있으면(remaining > 0) "조건에 맞는 매물이 더 있어요. 아래 '더 보기'를 누르거나 '더 보여줘'라고 말해 주세요."
- 예산을 바꿔 filter_listings_by_budget을 다시 했으면 4단계 0)부터 다시 (이미 분류한 매물은 도구가 알아서 빼고 줘).
- 더 보겠다고 하면 show_more (다시 검색하지 마) → 받은 매물들도 4단계 2)~3)처럼 처리: 모델명 있는 것만 spec_verifier(같은 차례에 한꺼번에), 그다음 present_cards(cards, mode="more")로 상세 카드 저장.
  채팅에는 "더 찾은 매물도 상세하게 정리했어요. 오른쪽 아래에서 확인해 주세요." + 눈에 띄는 1개만 한 줄.
- "더 찾아줘"처럼 새 검색을 원할 때만 market_search_agent를 다시 불러.
""".strip()

root_agent = LlmAgent(
    name="used_market_agent",
    model=build_retry_model("gemini-3.5-flash-lite"),
    instruction=INSTRUCTION,
    tools=[
        get_template,
        set_question_plan,
        save_buying_guide,
        save_spec_field,
        save_trade_field,
        get_spec_status,
        confirm_spec,
        filter_listings_by_budget,
        get_ranked_listings,
        get_listings_for_review,
        save_listing_review,
        get_model_candidates,
        save_model_checks,
        show_more,
        present_cards,
        AgentTool(market_search_agent),
        SafeAgentTool(spec_verifier),
    ],
)
