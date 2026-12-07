# syntax=docker/dockerfile:1
FROM python:3.12-slim AS deps
WORKDIR /srv/mercado
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# RNF-26 do kit: aplica as correções de segurança publicadas depois da imagem base, para o Trivy
# do deploy não acusar falha CRITICAL que já tem correção (como no Fornecimento e Produtos).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Contratos de docs/mercado/contratos, fora do contexto deste serviço. Sobrescrito no build com
# --build-context contratos=<repo>/docs/mercado/contratos (ou additional_contexts no Compose).
FROM scratch AS contratos

FROM deps AS test
COPY requirements-test.txt .
RUN pip install --no-cache-dir -r requirements-test.txt
COPY app app
COPY banco banco
COPY tests tests
COPY --from=contratos / /srv/contratos/
ENV MERCADO_CONTRATOS_DIR=/srv/contratos
RUN python -m pytest -q -p no:cacheprovider

FROM deps AS runtime
COPY app app
# banco/001_mercado.sql: usado por `python -m app.banco` fora da AWS (demonstração e Compose do kit). Na AWS a
# tabela vem das migrations do BDSD, aplicadas pela Infra, e o serviço só sobe (DG-73).
COPY banco banco
USER 65532:65532
EXPOSE 8105
CMD ["sh", "-c", "exec uvicorn app.main:criar_app_real --factory --host 0.0.0.0 --port ${PORT:-8105}"]
