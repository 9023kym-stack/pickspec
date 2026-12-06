"""대화 기록 복사본 저장소.

에이전트 실행은 ADK 세션(SQLite)이 맡고, 여기서는 '대화 목록·다시 열기'용 복사본만 저장한다.
- Cloud Run: 환경변수 HISTORY_BACKEND=firestore 이면 Firestore에 저장 (서버가 재시작돼도 남음)
- 내 컴퓨터: 기본값은 history/ 폴더의 JSON 파일
저장에 실패해도 상담은 계속되도록 모든 함수는 예외를 밖으로 던지지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BACKEND = os.environ.get("HISTORY_BACKEND", "file").strip().lower()
COLLECTION = os.environ.get("HISTORY_COLLECTION", "pickspec_conversations")
FILE_DIR = Path(__file__).parent / "history"
_client = None


def _safe(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "", str(s or ""))[:64]


def _fs():
    global _client
    if _client is None:
        from google.cloud import firestore  # Cloud Run에서만 필요 (google-cloud-firestore)
        _client = firestore.Client()
    return _client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save_sync(user_id: str, session_id: str, title: str, messages: list[dict], state: dict) -> None:
    doc = {
        "user_id": user_id,
        "session_id": session_id,
        "title": title,
        "updated_at": _now(),
        "messages": messages[-200:],
        "state_json": json.dumps(state, ensure_ascii=False, default=str),
    }
    if BACKEND == "firestore":
        _fs().collection(COLLECTION).document(session_id).set(doc)
    else:
        d = FILE_DIR / _safe(user_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{_safe(session_id)}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _load_sync(user_id: str, session_id: str) -> dict | None:
    if BACKEND == "firestore":
        snap = _fs().collection(COLLECTION).document(session_id).get()
        doc = snap.to_dict() if snap.exists else None
    else:
        p = FILE_DIR / _safe(user_id) / f"{_safe(session_id)}.json"
        doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    if not doc or doc.get("user_id") != user_id:  # 다른 브라우저의 대화는 열 수 없다
        return None
    doc["state"] = json.loads(doc.get("state_json") or "{}")
    return doc


def _list_sync(user_id: str, limit: int) -> list[dict]:
    rows: list[dict] = []
    if BACKEND == "firestore":
        from google.cloud.firestore_v1.base_query import FieldFilter
        q = _fs().collection(COLLECTION).where(filter=FieldFilter("user_id", "==", user_id)).select(["session_id", "title", "updated_at"])
        rows = [s.to_dict() for s in q.stream()]
    else:
        d = FILE_DIR / _safe(user_id)
        if d.exists():
            for p in d.glob("*.json"):
                try:
                    doc = json.loads(p.read_text(encoding="utf-8"))
                    rows.append({k: doc.get(k) for k in ("session_id", "title", "updated_at")})
                except Exception:
                    continue
    rows.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return rows[:limit]


def _delete_sync(user_id: str, session_id: str) -> None:
    if BACKEND == "firestore":
        ref = _fs().collection(COLLECTION).document(session_id)
        snap = ref.get()
        if snap.exists and (snap.to_dict() or {}).get("user_id") == user_id:
            ref.delete()
    else:
        p = FILE_DIR / _safe(user_id) / f"{_safe(session_id)}.json"
        if p.exists():
            p.unlink()


async def save(user_id: str, session_id: str, title: str, messages: list[dict], state: dict) -> None:
    try:
        await asyncio.to_thread(_save_sync, user_id, session_id, title, messages, state)
    except Exception as e:
        logger.warning("대화 기록 저장 실패(%s): %s", BACKEND, e)


async def load(user_id: str, session_id: str) -> dict | None:
    try:
        return await asyncio.to_thread(_load_sync, user_id, session_id)
    except Exception as e:
        logger.warning("대화 기록 불러오기 실패(%s): %s", BACKEND, e)
        return None


async def list_conversations(user_id: str, limit: int = 30) -> list[dict]:
    try:
        return await asyncio.to_thread(_list_sync, user_id, limit)
    except Exception as e:
        logger.warning("대화 목록 불러오기 실패(%s): %s", BACKEND, e)
        return []


async def delete(user_id: str, session_id: str) -> None:
    try:
        await asyncio.to_thread(_delete_sync, user_id, session_id)
    except Exception as e:
        logger.warning("대화 기록 삭제 실패(%s): %s", BACKEND, e)
