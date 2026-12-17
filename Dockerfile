FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-agent.txt \
    && pip check
COPY app ./app
USER 10001:10001
RUN python -c "import app.main, app.scheduler, app.agent, app.contact_agent, app.discovery.enrich; from app.bot.preferences import local_now; local_now()"
CMD ["python", "-m", "app.main"]
