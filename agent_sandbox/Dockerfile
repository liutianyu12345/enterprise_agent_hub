FROM python:3.11-slim
RUN useradd --uid 10001 --no-create-home rehearsal && install -d -m 700 -o rehearsal -g rehearsal /exchange
WORKDIR /sandbox
COPY check.py runner.py ./
USER rehearsal
ENTRYPOINT ["python", "-I", "-B", "/sandbox/runner.py"]
