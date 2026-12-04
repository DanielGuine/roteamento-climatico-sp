# Imagem de produção para o Hugging Face Spaces (Docker SDK).
# O Space serve a aplicação na porta 7860 (padrão do HF).
FROM python:3.12-slim

# Dependências de sistema exigidas por geopandas/shapely/pyrosm/scikit-learn.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libspatialindex-dev \
    libgeos-dev \
    gdal-bin \
    libgdal-dev \
    && rm -rf /var/lib/apt/lists/*

# HF Spaces executa o container como usuário não-root (uid 1000).
RUN useradd -m -u 1000 appuser
ENV HOME=/home/appuser \
    PATH=/home/appuser/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=7860

WORKDIR /app

# Instala as dependências primeiro para aproveitar o cache de camadas do Docker.
COPY --chown=appuser:appuser requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copia o restante do projeto (inclui o sao_paulo.pkl versionado via Git LFS).
COPY --chown=appuser:appuser . .

USER appuser

EXPOSE 7860

# 1 worker (o grafo pesado é carregado uma vez na RAM) + threads para concorrência leve.
# timeout alto cobre a construção dos índices espaciais no primeiro boot.
CMD ["gunicorn", "app:app", \
     "--bind", "0.0.0.0:7860", \
     "--workers", "1", \
     "--threads", "4", \
     "--timeout", "180", \
     "--graceful-timeout", "30", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
