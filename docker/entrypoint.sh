#!/bin/sh
# MailMind container entrypoint.
#   api        (default) run migrations, then the FastAPI server (also serves the web UI)
#   streamlit  the original Streamlit UI
#   migrate    only apply database migrations
#   anything else is executed as a command (e.g. "pytest", "python scripts/run_evaluation.py")
set -e
cd /app

migrate() {
  echo "Applying database migrations..."
  alembic upgrade head
}

case "${1:-api}" in
  api)
    migrate
    # X-Forwarded-For is trusted only from FORWARDED_ALLOW_IPS (default: none but localhost). Behind a reverse
    # proxy set it to the proxy's address; on platforms where only the proxy can reach the container
    # (Render, Fly, Cloud Run) "*" is safe. Never use "*" when port 8000 is reachable directly.
    # One worker by default: the optional scheduler and the in-process rate limiter are per process.
    # Scale out with more containers/instances rather than more workers.
    exec uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
      --workers "${WEB_CONCURRENCY:-1}" --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --no-server-header
    ;;
  streamlit)
    migrate
    exec streamlit run app.py --server.port "${PORT:-8501}" --server.address 0.0.0.0 \
      --server.headless true --browser.gatherUsageStats false
    ;;
  migrate)
    migrate
    ;;
  *)
    exec "$@"
    ;;
esac
