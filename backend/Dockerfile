FROM python:3.11-slim

WORKDIR /app

# Install dependencies first so Docker can cache this layer when only code changes.
COPY requirements.txt requirements-face.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The face model (InsightFace) is large and needs a compiler to install, so it is optional:
#   WITH_FACE=true in .env, then: docker compose build backend
# Without it the real face factor answers "model_unavailable" and logins fall back to other factors.
ARG WITH_FACE=false
RUN if [ "$WITH_FACE" = "true" ]; then       apt-get update && apt-get install -y --no-install-recommends g++ libgl1 libglib2.0-0       && pip install --no-cache-dir -r requirements-face.txt       && apt-get purge -y g++ && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*;     fi

COPY . .

EXPOSE 8000

# --reload restarts the server when code changes (development only).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
