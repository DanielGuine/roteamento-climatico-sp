# Imagem de produção para o Google Cloud Run.
# O Cloud Run injeta a porta via variável de ambiente PORT (padrão 8080) e
# espera que o processo escute em 0.0.0.0 nessa porta.
FROM python:3.12-slim

# Dependências de sistema exigidas por geopandas/shapely/pyrosm/scikit-learn.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libspatialindex-dev \
    libgeos-dev \
    gdal-bin \
    libgdal-dev \
    && rm -rf /var/lib/apt/lists/*

# Executa como usuário não-root (boa prática de segurança no container).
RUN useradd -m -u 1000 appuser
ENV HOME=/home/appuser \
    PATH=/home/appuser/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

WORKDIR /app

# Instala as dependências primeiro para aproveitar o cache de camadas do Docker.
COPY --chown=appuser:appuser requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copia o restante do projeto (inclui o sao_paulo.pkl versionado via Git LFS).
COPY --chown=appuser:appuser . .

USER appuser

EXPOSE 8080

# Forma "shell" para que ${PORT} seja expandido em tempo de execução pelo
# Cloud Run (a forma exec com colchetes NÃO expande variáveis de ambiente).
# 1 worker: o grafo pesado é carregado uma vez na RAM, e 1 worker evita
# duplicar esse consumo de memória. threads para concorrência leve.
# timeout alto cobre a construção dos índices espaciais no primeiro boot (cold start).
CMD exec gunicorn app:app \
    --bind "0.0.0.0:${PORT}" \
    --workers 1 \
    --threads 8 \
    --timeout 0 \
    --access-logfile - \
    --error-logfile -
