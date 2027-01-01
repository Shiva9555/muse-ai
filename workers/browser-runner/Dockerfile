FROM mcr.microsoft.com/playwright/python:v1.49.1-noble

RUN useradd -m -u 1001 pwuser
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY worker.py action_worker.py ./
RUN mkdir -p /artifacts && chown -R pwuser:pwuser /app /artifacts

USER pwuser
CMD ["python", "worker.py"]
