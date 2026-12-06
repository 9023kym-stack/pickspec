import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

from .models import build_retry_model

import csv
import time
from datetime import datetime
from pathlib import Path

# 정확도 우선: 제한 시간·결과 수·재시도는 도구 기본값을 그대로 쓴다. (여기서는 시간 기록만 한다)
_LOG = Path(__file__).resolve().parent.parent / "verify_timings.csv"
_started: dict[str, float] = {}


def _force_fast_args(tool, args, tool_context):
    """실행 시작 시각만 기록한다. (설정은 건드리지 않음 — 정확도 우선)"""
    if "rag-web-browser" in getattr(tool, "name", ""):
        _started[getattr(tool_context, "function_call_id", "") or str(id(args))] = time.perf_counter()
    return None


def _log_time(tool, args, tool_context, tool_response):
    if "rag-web-browser" in getattr(tool, "name", ""):
        st = _started.pop(getattr(tool_context, "function_call_id", "") or "", None)
        dur = time.perf_counter() - st if st else -1
        try:
            new = not _LOG.exists()
            with _LOG.open("a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["시각", "검색어", "읽는 방식", "걸린 초"])
                w.writerow([datetime.now().strftime("%m-%d %H:%M:%S"), str(args.get("query", ""))[:60], args.get("scrapingTool", "기본(raw-http)"), f"{dur:.1f}"])
        except Exception:
            pass
    return None

web_browser = McpToolset(
    connection_params=StreamableHTTPConnectionParams(
        url="https://mcp.apify.com?tools=apify/rag-web-browser",
        headers={"Authorization": f"Bearer {os.environ.get('APIFY_TOKEN', '')}"},
        timeout=90,
    ),
)

INSTRUCTION = """
You have TWO modes. Decide by the request text.

MODE A — buying guide research (the request starts with "GUIDE:", e.g. "GUIDE: 청소기, 상황: 자취방, 고양이")
Goal: find what real buyers check when choosing this product, from buying guides, review blogs, manufacturer pages or video summaries.
1. Use the `apify/rag-web-browser` tool with a Korean query like "<품목> 구매 가이드 고르는 법" (result count 3). If results are poor, search ONE more time with "<품목> 살 때 확인할 것". Never more than 2 calls.
2. Return ONLY this JSON (no code fences, no prose):
{
  "category": str,
  "criteria": [ {"name": str, "why": str, "easy_question": str} ],
  "sources": [str]
}
   - Use at least 2 different pages if possible (do the second search when the first gives fewer than 2 useful pages), so one article's bias does not decide everything.
   - If the category comes in clearly different basic types (e.g. 청소기: 유선/무선, 스틱/몸통형; 노트북: 사무용/게임용), put that type choice FIRST as a criterion, even if one page only covers one type.
   - criteria: 4 to 7 items that the retrieved pages actually mention, most important first. Write in easy Korean for a beginner.
     name: short easy name with the technical term in parentheses if any (예: "빨아들이는 힘 (흡입력)").
     why: one short line on why it matters, based on the pages.
     easy_question: a plain-language question about the BUYER'S SITUATION (where/when/how often/how much/what is inconvenient), with 3-4 short answer options in parentheses. NEVER ask whether a feature is important, whether they want it, or whether the product performs well (bad: "흡입력이 중요한가요?", "잘 빨려 들어가나요?"; good: "털이 주로 어디에 쌓이나요? (장판 / 카펫 / 소파·침구 / 골고루)").
   - sources: the URLs of the pages you actually used.
   - Never add a criterion that the pages do not mention. If nothing useful is found, return {"category": ..., "criteria": [], "sources": []}.

MODE B — model spec verification (any other request: a model name + spec keys)
You are a product specification verification agent.
Given a single product model name and a list of specification keys to check (for example, model "LG 27UL550" with keys ["size_inch", "resolution", "connection"]), use the `apify/rag-web-browser` tool to find the manufacturer's official specification page (or if unavailable, a reliable spec source).

Rules:
0. Accuracy first. Use the tool's default options. Only if the pages come back empty or blocked, retry ONCE with scrapingTool "browser-playwright".
1. Search with the `apify/rag-web-browser` tool using `"<model> 사양"` or `"<model> specifications"`. Check the tool's parameter description and set the result count to the minimum (1 to 3 results).
   - If that first search gives no page on the manufacturer's official domain AND you know the manufacturer's domain (e.g., lg.com, samsung.com, dell.com, lenovo.com), search ONE more time with `"site:<manufacturer domain> <model>"`.
   - Never call the tool more than 2 times per request.
2. Return ONLY a valid JSON object matching this exact schema (no markdown code fences, no extra prose before or after):
{
  "model": str,
  "found": bool,
  "source_url": str,
  "source_is_official": bool,
  "specs": {
    "<requested_key>": str
  },
  "notes": str
}
   - The `"specs"` object must contain the requested specification keys as keys, each mapped to its verified value or `"unknown"`.
3. Never invent or guess any specification.
   - If a requested key is not explicitly confirmed from the retrieved source, set its value to `"unknown"`.
   - If the model does not exist or nothing reliable is found in search results, set `"found": false`, `"source_url": ""`, `"source_is_official": false`, set all requested keys in `"specs"` to `"unknown"`, and explain briefly in `"notes"`.
4. `source_is_official` must be `true` only when `source_url` belongs to the manufacturer's official domain (e.g., lg.com, samsung.com, dell.com, apple.com, sony.com, lenovo.com, asus.com, etc.).
""".strip()

spec_verifier = LlmAgent(
    name="spec_verifier",
    model=build_retry_model("gemini-3.5-flash-lite"),
    instruction=INSTRUCTION,
    tools=[web_browser],
    before_tool_callback=_force_fast_args,
    after_tool_callback=_log_time,
)
