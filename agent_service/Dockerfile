FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY agent_service/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home --uid 10001 agent && install -d -m 700 -o agent -g agent /exchange
COPY agent_service/ agent_service/
COPY tests/ tests/
USER agent
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "agent_service.server:app", "--host", "0.0.0.0", "--port", "8000"]
