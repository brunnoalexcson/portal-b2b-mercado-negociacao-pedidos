FROM python:3.12-slim AS deps
WORKDIR /srv/pedidos
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM deps AS test
COPY requirements-test.txt .
RUN pip install --no-cache-dir -r requirements-test.txt
COPY app app
COPY tests tests
COPY migracoes migracoes

FROM deps AS runtime
COPY app app
USER 65532:65532
EXPOSE 8107
# O schema vem das migrations do BDSD (zzMaverick/BDSD), aplicadas pelo workflow do Banco; o serviço não migra.
CMD ["sh", "-c", "exec uvicorn app.main:criar_app_real --factory --host 0.0.0.0 --port ${PORT:-8107}"]
