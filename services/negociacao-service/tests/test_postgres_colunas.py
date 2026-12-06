import re
from pathlib import Path

from app.adaptadores.postgres import DETALHE, PROCESSO

SQL = Path(__file__).resolve().parents[1] / "demo" / "001_negociacao.sql"


def test_processo_negociacao_usa_so_as_colunas_da_tabela_do_banco():
    # public.processo_negociacao do 01_estrutura.sql de zzMaverick/BDSD
    assert set(PROCESSO.values()) == {"id", "produto_id", "modo", "status", "data_inicio", "data_fim", "valor_reserva"}


def test_negociacao_detalhe_tem_as_colunas_do_sql_pedido_ao_banco():
    tabela = re.search(r"CREATE TABLE public\.negociacao_detalhe \((.*?)\n\);", SQL.read_text(), re.S).group(1)
    colunas = {linha.split()[0] for linha in tabela.strip().splitlines() if not linha.strip().startswith("CONSTRAINT")}
    assert set(DETALHE.values()) == colunas
