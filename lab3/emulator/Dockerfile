FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY emulator.py .

# Non-root user
RUN useradd --create-home emulator
USER emulator

# Configuration is passed via environment variables (docker run --env-file .env)
ENTRYPOINT ["python", "emulator.py"]
