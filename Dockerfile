# Image for the Fuel Finder collector Cloud Run jobs.
# The base image comes from Google's copy of Docker Hub, which avoids Docker Hub pull limits.
# Built in Cloud Shell and pushed to Artifact Registry (see deploy/README.md).
FROM mirror.gcr.io/library/python:3.12-slim

# Print logs straight away, and don't write .pyc files.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY collector/requirements.txt collector/requirements.txt
RUN pip install --no-cache-dir -r collector/requirements.txt

COPY collector/ collector/

# Run as a normal user, not root.
RUN useradd --create-home collector
USER collector

# The mode (changes, snapshot or stations) is passed by each Cloud Run job.
ENTRYPOINT ["python", "collector/cloud_job.py"]
