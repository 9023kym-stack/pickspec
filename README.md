# 픽스펙 (PICKSPEC)

**잘 몰라도, 잘 살 수 있도록.** 일상의 언어와 전문 지식을 연결하는 AI 중고 전자제품 구매 에이전트

전자제품 사양을 잘 모르는 사람이 "과제용 가벼운 노트북 50만 원"처럼 평소 말로 요청하면, 구매 가이드를 조사해 상황에 맞는 질문을 하고, 번개장터 실제 매물을 찾아 모델별 사양을 확인한 뒤 근거와 함께 추천합니다.

## 구조
- **화면**: HTML · CSS · JavaScript (`design/`)
- **서버**: Python · FastAPI (`server.py`), 진행 상황 SSE 스트리밍
- **에이전트**: Google ADK + Gemini (`used_test/`)
  - 구매 상담 에이전트 (`agent.py`): 대화, 질문, 조건 정리, 제목 분류, 모델 판정, 추천 카드
  - 매물 검색 에이전트 (`search_agent.py`): Apify MCP `kdatafactory/bunjang-scraper`
  - 제품 검증 에이전트 (`verify_agent.py`): Apify MCP `apify/rag-web-browser`
- **원칙**: 판단은 AI, 걸러내기·계산·순서는 코드

## 실행
```bash
pip install -r requirements.txt
cp .env.example used_test/.env   # 키 값 입력
python server.py                 # http://127.0.0.1:8080
```

AI Agent Master Camp × 제주대학교 개인 프로젝트 · 건축공학과 강유민
