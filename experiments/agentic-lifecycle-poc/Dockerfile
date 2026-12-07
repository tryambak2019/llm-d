FROM python:3.13-slim

WORKDIR /app
COPY poc /app/poc
RUN mkdir /data && chown 65532:65532 /data
USER 65532:65532
ENTRYPOINT ["python3", "-m"]
CMD ["poc.actor"]
