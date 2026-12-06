# 픽스펙 Cloud Run 이미지: 화면(design) + FastAPI 서버 + ADK 에이전트를 한 컨테이너로
FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PORT=8080
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "server.py"]
