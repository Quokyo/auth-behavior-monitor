FROM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS ui
WORKDIR /work
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-fund --no-audit
COPY tsconfig.json .
COPY scripts/check_paths.mjs ./scripts/
COPY web/ ./web/
RUN npm run build

FROM python:3.14-slim-trixie@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 HOME=/tmp
WORKDIR /app
COPY server.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r server.txt \
    && python -m pip check \
    && python -c "import django, psycopg, sklearn, ssl; assert ssl.create_default_context().get_ca_certs()"
COPY --from=ui /work/dist ./dist/
COPY sentinel/ ./sentinel/
COPY manage.py run.py .
COPY deploy/entrypoint.py ./deploy/
RUN test -s sentinel/migrations/0001_initial.py && test -s dist/index.html && test -s sentinel/lab/v2/reference.json
ARG REVISION
RUN printf '%s' "$REVISION" | grep -Eq '^[0-9a-f]{40}$'
ENV ABM_REVISION=$REVISION
LABEL org.opencontainers.image.revision=$REVISION
USER 10001:10001
ENTRYPOINT ["python", "deploy/entrypoint.py"]
CMD ["serve"]
