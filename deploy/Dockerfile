# AdPilot on AWS Lambda: the same local server, behind the Lambda Web Adapter.
FROM public.ecr.aws/docker/library/python:3.13-slim
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 /lambda-adapter /opt/extensions/lambda-adapter

WORKDIR /app
COPY deploy/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY agent agent
COPY scripts scripts
COPY dist dist
COPY dataset dataset
COPY deploy/seed-cache seed-cache
# The "See how it works" video, served at /api/film.
COPY demo/AdPilot-Iceberg.mp4 demo/AdPilot-Iceberg.mp4

ENV PORT=8080 \
    AWS_LWA_INVOKE_MODE=response_stream \
    AWS_LWA_READINESS_CHECK_PATH=/api/health \
    ADPILOT_PUBLIC=1 \
    ADPILOT_RUNS_DIR=/tmp/runs \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
CMD ["python", "agent/server.py"]
