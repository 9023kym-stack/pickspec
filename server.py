"""PickSpec 웹 서버: 화면(design 폴더)과 에이전트(used_test)를 한 주소에서 제공한다.
실행: (.venv) PS C:\\adk_project> python server.py   → http://127.0.0.1:8080
"""
import os
import re
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE = Path(__file__).parent
# 에이전트가 import될 때 키를 읽으므로, import 전에 .env를 먼저 불러온다. (Cloud Run에서는 환경변수로 주입)
load_dotenv(BASE / "used_test" / ".env")

from fastapi import FastAPI  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions.sqlite_session_service import SqliteSessionService  # noqa: E402
from google.genai import types  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from used_test.agent import root_agent  # noqa: E402
import history_store  # noqa: E402

APP_NAME = "gollajum"
USER_ID = "web-user"  # 브라우저 번호가 없을 때만 쓰는 기본값
MORE_PAGE_SIZE = 5

# 대화 상태: SQLite 파일 (껐다 켜도 남음). 대화 목록·다시 열기용 복사본은 history_store (Cloud Run에서는 Firestore)
session_service = SqliteSessionService(os.environ.get("SESSION_DB", str(BASE / "sessions.db")))
runner = Runner(app_name=APP_NAME, agent=root_agent, session_service=session_service)
app = FastAPI(title="PickSpec")


class ChatIn(BaseModel):
    text: str
    session_id: str | None = None
    user_id: str | None = None


class MoreIn(BaseModel):
    session_id: str
    user_id: str | None = None


def _uid(raw: str | None) -> str:
    """브라우저마다 받은 무작위 번호. 영문·숫자만 남기고, 없으면 기본값."""
    v = re.sub(r"[^0-9A-Za-z_-]", "", str(raw or ""))[:64]
    return v or USER_ID


def _messages_from_events(s) -> list[dict]:
    out = list(s.state.get("_prior_messages") or [])  # 서버 재시작 뒤 다시 연 대화라면 그 전 기록부터
    for ev in s.events:
        if not ev.content or not ev.content.parts:
            continue
        text = "".join(p.text for p in ev.content.parts if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()
        if not text:
            continue
        if ev.author == "user":
            out.append({"role": "user", "text": text})
        elif ev.author == root_agent.name and ev.is_final_response():
            out.append({"role": "ai", "text": text})
    return out


async def _save_history(uid: str, sid: str) -> None:
    """한 차례가 끝날 때마다 대화 복사본을 저장한다 (실패해도 상담은 계속)."""
    try:
        s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=sid)
        if not s:
            return
        msgs = _messages_from_events(s)
        first = next((m["text"] for m in msgs if m["role"] == "user"), "새 상담")
        title = first if len(first) <= 30 else first[:30] + "…"
        state = {k: v for k, v in dict(s.state).items() if k != "_prior_messages"}
        await history_store.save(uid, sid, title, msgs, state)
    except Exception:
        pass


async def _ensure_session(uid: str, session_id: str | None) -> str:
    if session_id:
        s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=session_id)
        if s:
            return session_id
        # 서버가 바뀌어 세션이 없으면, 저장된 복사본으로 조건·카드 상태를 되살린다
        doc = await history_store.load(uid, session_id)
        if doc:
            state = dict(doc.get("state") or {})
            state["_prior_messages"] = doc.get("messages") or []
            await session_service.create_session(app_name=APP_NAME, user_id=uid, session_id=session_id, state=state)
            return session_id
    sid = session_id or uuid.uuid4().hex
    await session_service.create_session(app_name=APP_NAME, user_id=uid, session_id=sid)
    return sid


TIMING_LOG = BASE / "timings.csv"


def _log_timing(session_id: str, text: str, total: float, steps: list[tuple[str, float, float]]) -> None:
    """단계별 걸린 시간을 timings.csv에 남긴다 (변경 전후 비교용)."""
    try:
        import csv
        from datetime import datetime

        new = not TIMING_LOG.exists()
        with TIMING_LOG.open("a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["시각", "대화", "사용자 말", "전체(초)", "단계별: 도구 @시작초 걸린초 (시작초가 같으면 동시에 실행된 것)"])
            w.writerow([datetime.now().strftime("%m-%d %H:%M:%S"), session_id[:8], text[:30], f"{total:.1f}",
                        " | ".join(f"{n} @{st:.1f} {d:.1f}" for n, st, d in sorted(steps, key=lambda x: x[1]))])
    except Exception:
        pass


async def _run_stream(uid: str, session_id: str, text: str):
    """에이전트를 실행하면서 중간 소식(진행 단계, 카드 초안/최종)을 하나씩 내보낸다. 마지막에 답 글을 내보낸다."""
    import time

    msg = types.Content(role="user", parts=[types.Part(text=text)])
    replies: list[str] = []
    t0 = time.perf_counter()
    started: dict[str, tuple[str, float]] = {}
    steps: list[tuple[str, float, float]] = []  # (도구 이름, 시작 시점, 걸린 시간)
    async for event in runner.run_async(user_id=uid, session_id=session_id, new_message=msg):
        now = time.perf_counter()
        for fc in (event.get_function_calls() if hasattr(event, "get_function_calls") else []) or []:
            started[fc.id or fc.name] = (fc.name, now)
            yield {"type": "progress", "tool": fc.name}
        for fr in (event.get_function_responses() if hasattr(event, "get_function_responses") else []) or []:
            name, st = started.pop(fr.id or fr.name, (fr.name, now))
            steps.append((name, st - t0, now - st))
            if fr.name in ("present_cards", "set_question_plan", "save_spec_field", "save_buying_guide", "market_search_agent", "filter_listings_by_budget"):
                cur = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=session_id)
                yield {"type": "view", **_view(cur.state)}
        if event.author != root_agent.name or not event.content or not event.content.parts:
            continue
        if event.is_final_response():
            for p in event.content.parts:
                if getattr(p, "text", None) and not getattr(p, "thought", False):
                    replies.append(p.text)
    _log_timing(session_id, text, time.perf_counter() - t0, steps)
    yield {"type": "reply", "text": "\n\n".join(replies).strip()}


async def _run(uid: str, session_id: str, text: str) -> str:
    """에이전트에 한 번 말하고, 사용자에게 보일 최종 답 글만 돌려준다 (스트리밍을 쓰지 않는 경로용)."""
    reply = ""
    async for item in _run_stream(uid, session_id, text):
        if item["type"] == "reply":
            reply = item["text"]
    return reply


def _badge_for(item: dict[str, Any]) -> str:
    scores = {"가성비": item.get("value_score") or 0, "거래 편의": item.get("deal_score") or 0, "종합 추천": item.get("match_score") or 0}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "종합 추천"


def _simple_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "product_id": item.get("product_id"),
        "title": item.get("name"),
        "price": item.get("price_krw"),
        "image": item.get("image_url"),
        "url": item.get("url"),
        "badge": _badge_for(item),
    }



def _guide_view(guide: dict[str, Any], template: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    """가이드 기준마다 이번 상담에 어떻게 반영됐는지(물어봄/조건 미지정) 표시한다. 질문지가 생기기 전에는 상태 없음."""
    tfields = [f for f in (template.get("fields") or []) if isinstance(f, dict)]
    used = {str(f.get("guide")).strip() for f in tfields if f.get("guide")}
    has_plan = bool(tfields)
    criteria = []
    for c in guide.get("criteria", []):
        name = c.get("name", "")
        status = None
        if has_plan:
            status = "물어봄" if name in used else "조건 미지정"
        criteria.append({**c, "status": status})
    return {"criteria": criteria, "sources": guide.get("sources", [])}

def _view(state: dict[str, Any]) -> dict[str, Any]:
    """세션 상태를 화면 함수(renderSpec/renderMarket/renderCards/renderMore)가 받는 모양으로 바꾼다."""
    spec = state.get("spec") or {}
    template = state.get("template") or {}
    fields = spec.get("fields") or {}
    meta = {f.get("key"): f for f in (template.get("fields") or []) if isinstance(f, dict)}
    must, nice = [], []
    for key, v in fields.items():
        if key == "budget_max" or not isinstance(v, dict):
            continue
        row = {"label": (meta.get(key) or {}).get("label", key), "value": v.get("value"), "estimated": v.get("confidence") == "추정"}
        (must if (meta.get(key) or {}).get("priority") == "must" else nice).append(row)
    budget = (fields.get("budget_max") or {}).get("value")
    if isinstance(budget, str) and budget.strip().isdigit():
        budget = int(budget.strip())  # 화면이 "15만 원 이하"처럼 숫자로 그리게
    elif isinstance(budget, str) and budget.strip() in ("미정", "모름", ""):
        budget = "시세 보고 정해요"  # 내부 단어('미정')를 화면에 보이지 않게
    view_spec = {"category": spec.get("category"), "budget": budget, "must": must, "nice": nice, "approved": bool(spec.get("approved")), "filled": bool(fields)} if spec.get("category") else None

    ms = state.get("market_stats") or {}
    ps = ms.get("price_stats") or {}
    market = {"count": ps.get("count"), "p25": ps.get("p25"), "median": ps.get("median"), "p75": ps.get("p75"),
              "search_terms": ms.get("search_terms") or []} if ps.get("count") else None

    listings = state.get("listings") or []
    shown = int(state.get("shown_count") or 0)
    n_cards = len(state.get("cards") or [])
    # 지금까지 '더 보기'로 보여 준 매물 전체 (화면이 매번 처음부터 다시 그릴 수 있게)
    detailed = {str(c.get("product_id")): c for c in (state.get("more_cards") or [])}
    more_all = [detailed.get(str(x.get("product_id"))) or _simple_item(x) for x in listings[n_cards:shown]] if shown > n_cards else []
    guide = state.get("buying_guide") or None
    return {
        "guide": _guide_view(guide, template, fields) if guide else None,
        "more_all": more_all,
        "spec": view_spec,
        "market": market,
        "cards": state.get("cards") or [],
        "remaining": max(0, len(listings) - max(shown, len(state.get("cards") or []))),
    }


@app.post("/api/chat")
async def chat(body: ChatIn):
    try:
        uid = _uid(body.user_id)
        sid = await _ensure_session(uid, body.session_id)
        before = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=sid)
        start = max(int(before.state.get("shown_count") or 0), len(before.state.get("cards") or []))
        cards_before = len(before.state.get("cards") or [])
        reply = await _run(uid, sid, body.text)
        await _save_history(uid, sid)
        s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=sid)
        out = {"session_id": sid, "reply": reply, **_view(s.state)}
        listings = s.state.get("listings") or []
        end = int(s.state.get("shown_count") or 0)
        # 새 카드 없이 shown_count만 늘었다 = 채팅으로 '더 보여줘'를 해서 show_more가 불린 경우
        if cards_before and len(s.state.get("cards") or []) == cards_before and end > start:
            out["more_items"] = [_simple_item(x) for x in listings[start:end]]
            out["remaining"] = max(0, len(listings) - end)
        return out
    except Exception as e:  # 화면이 멈추지 않게 오류도 글로 돌려준다
        return JSONResponse(status_code=500, content={"error": f"잠시 문제가 생겼어요. 다시 시도해 주세요. ({type(e).__name__})"})


@app.post("/api/chat/stream")
async def chat_stream(body: ChatIn):
    """채팅 스트리밍: 진행 단계와 카드 초안을 일이 끝나는 대로 바로 보낸다 (Server-Sent Events)."""
    import json as _json

    from fastapi.responses import StreamingResponse

    async def gen():
        def sse(obj):
            return "data: " + _json.dumps(obj, ensure_ascii=False) + "\n\n"
        try:
            uid = _uid(body.user_id)
            sid = await _ensure_session(uid, body.session_id)
            yield sse({"type": "session", "session_id": sid})
            before = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=sid)
            start = max(int(before.state.get("shown_count") or 0), len(before.state.get("cards") or []))
            cards_before = len(before.state.get("cards") or [])
            reply = ""
            async for item in _run_stream(uid, sid, body.text):
                if item["type"] == "reply":
                    reply = item["text"]
                else:
                    yield sse(item)
            await _save_history(uid, sid)
            s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=sid)
            out = {"type": "done", "session_id": sid, "reply": reply, **_view(s.state)}
            listings = s.state.get("listings") or []
            end = int(s.state.get("shown_count") or 0)
            if cards_before and len(s.state.get("cards") or []) == cards_before and end > start:
                out["more_items"] = [_simple_item(x) for x in listings[start:end]]
                out["remaining"] = max(0, len(listings) - end)
            yield sse(out)
        except Exception as e:
            yield sse({"type": "error", "error": f"잠시 문제가 생겼어요. 다시 시도해 주세요. ({type(e).__name__})"})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/more")
async def more(body: MoreIn):
    """'더 보기' 버튼: 다시 검색하지 않고, 저장된 매물에서 다음 5개를 꺼낸다 (에이전트의 show_more 사용)."""
    try:
        uid = _uid(body.user_id)
        await _ensure_session(uid, body.session_id)
        before = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=body.session_id)
        if not before:
            return JSONResponse(status_code=404, content={"error": "대화가 만료됐어요. 처음부터 다시 시작해 주세요."})
        start = max(int(before.state.get("shown_count") or 0), len(before.state.get("cards") or []))  # 카드로 보여 준 것은 건너뛴다
        reply = await _run(uid, body.session_id, "더 보여줘")
        await _save_history(uid, body.session_id)
        s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=body.session_id)
        listings = s.state.get("listings") or []
        end = int(s.state.get("shown_count") or 0)
        if end <= start:  # 에이전트가 show_more를 안 불렀을 때를 대비한 보조 동작
            end = min(len(listings), start + MORE_PAGE_SIZE)
        items = [_simple_item(x) for x in listings[start:end]]
        return {"session_id": body.session_id, "reply": reply, "items": items, "remaining": max(0, len(listings) - end), **{k: v for k, v in _view(s.state).items() if k != "remaining"}}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"잠시 문제가 생겼어요. 다시 시도해 주세요. ({type(e).__name__})"})


@app.get("/api/session/{session_id}")
async def restore(session_id: str, user_id: str | None = None):
    """새로고침·대화 기록에서 열기: 지금까지의 대화와 오른쪽 결과판 상태를 돌려준다."""
    uid = _uid(user_id)
    s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=session_id)
    if not s:  # 서버가 재시작됐으면 저장된 복사본에서 되살린다
        doc = await history_store.load(uid, session_id)
        if not doc:
            return JSONResponse(status_code=404, content={"error": "대화를 찾을 수 없어요."})
        await _ensure_session(uid, session_id)
        s = await session_service.get_session(app_name=APP_NAME, user_id=uid, session_id=session_id)
    messages = _messages_from_events(s)
    view = _view(s.state)
    listings = s.state.get("listings") or []
    start = len(s.state.get("cards") or [])
    end = int(s.state.get("shown_count") or 0)
    more_items = [_simple_item(x) for x in listings[start:end]] if end > start else []
    return {"session_id": session_id, "messages": messages, "more_items": more_items, **view}


@app.get("/api/sessions")
async def list_sessions(user_id: str | None = None):
    """대화 기록 목록 (이 브라우저의 대화만, 최근 순)."""
    return {"items": await history_store.list_conversations(_uid(user_id))}


@app.delete("/api/session/{session_id}")
async def delete_session(session_id: str, user_id: str | None = None):
    uid = _uid(user_id)
    await history_store.delete(uid, session_id)
    try:
        await session_service.delete_session(app_name=APP_NAME, user_id=uid, session_id=session_id)
    except Exception:
        pass
    return {"ok": True}


@app.get("/api/health")
async def health():
    return {"ok": True}


# 화면 파일(index.html 등). API 경로 뒤에 둬야 /api/* 가 가려지지 않는다.
app.mount("/", StaticFiles(directory=BASE / "design", html=True), name="design")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
