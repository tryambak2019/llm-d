FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

WORKDIR /app
COPY poc/__init__.py poc/events.py poc/tool_actor.py /app/poc/
RUN mkdir /data && chown 65532:65532 /data
USER 65532:65532
ENTRYPOINT ["python3", "-m", "poc.tool_actor"]
