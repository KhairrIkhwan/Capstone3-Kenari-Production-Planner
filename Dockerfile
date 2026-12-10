FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=10001:10001 app/ app/
COPY --chown=10001:10001 planner/ planner/
COPY --chown=10001:10001 scenarios/ scenarios/
COPY --chown=10001:10001 history/ history/
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin factory
USER factory
