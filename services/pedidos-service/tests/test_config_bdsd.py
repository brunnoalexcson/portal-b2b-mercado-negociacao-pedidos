import pytest

from app.adaptadores.bdsd import PostgresRepositorioBdsd
from app.adaptadores.postgres import PostgresRepositorio
from app.main import criar_app_real


@pytest.mark.parametrize("modo,tipo", [(None, PostgresRepositorio), ("1", PostgresRepositorioBdsd)])
def test_factory_seleciona_modelo_bdsd_pela_configuracao(monkeypatch, modo, tipo):
    monkeypatch.setattr("app.main.configurar_logs", lambda: None)
    monkeypatch.setenv("DATABASE_URL", "postgresql://teste@localhost/portal_b2b")
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "broker:9092")
    if modo is None:
        monkeypatch.delenv("PEDIDOS_BDSD_HIBRIDO", raising=False)
    else:
        monkeypatch.setenv("PEDIDOS_BDSD_HIBRIDO", modo)
    app = criar_app_real()
    assert type(app.state.repositorio) is tipo
