FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY rules.yml .

RUN useradd --system --uid 1001 app && mkdir /data && chown app /data
USER app
ENV HOOKFLOW_DATABASE_URL=sqlite:////data/hookflow.db

EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
