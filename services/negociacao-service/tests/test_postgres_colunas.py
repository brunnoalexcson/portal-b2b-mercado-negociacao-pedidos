import re
from collections import defaultdict
from pathlib import Path

from app.adaptadores.postgres import FORNECIMENTO, LANCE, OFERTA_LEILAO, PROPOSTA, _gravadas

DEMO = Path(__file__).resolve().parents[1] / "demo"


def colunas_sql(arquivo, tabela):
    corpo = re.search(rf"CREATE TABLE {re.escape(tabela)} \((.*?)\n\);", (DEMO / arquivo).read_text(), re.S).group(1)
    return {linha.split()[0] for linha in corpo.strip().splitlines()
            if not linha.split()[0].startswith(("CONSTRAINT", "--"))}


def test_processo_negociacao_usa_so_as_colunas_da_tabela_do_banco():
    processo, _, _ = _gravadas(defaultdict(lambda: None))
    # public.processo_negociacao do 01_estrutura.sql de zzMaverick/BDSD
    assert {"id", *processo} == {"id", "produto_id", "modo", "status", "data_inicio", "data_fim", "valor_reserva"}


def test_tabelas_do_banco_tem_as_colunas_que_o_adaptador_grava():
    _, detalhe, _ = _gravadas(defaultdict(lambda: None))
    assert {"id", "demanda_id", *detalhe} == colunas_sql("006_negociacao.sql", "public.negociacao_detalhe")
    assert set(LANCE.values()) == colunas_sql("006_negociacao.sql", "public.negociacao_lance")
    assert set(PROPOSTA.values()) == colunas_sql("006_negociacao.sql", "public.negociacao_proposta")


def test_schema_negociacao_tem_as_colunas_que_o_adaptador_grava():
    _, _, interno = _gravadas(defaultdict(lambda: None))
    assert {"id", *interno} == colunas_sql("negociacao_schema.sql", "negociacao.negociacao")
    assert {"fornecimento_id", *OFERTA_LEILAO.values()} == colunas_sql("negociacao_schema.sql",
                                                                       "negociacao.oferta_leilao")


def test_item_do_leilao_grava_colunas_de_public_fornecimento():
    # public.fornecimento do 01_estrutura.sql de zzMaverick/BDSD; id e ativo ficam com o padrão
    assert {"id", "produto_id", "ativo", *FORNECIMENTO.values()} == {
        "id", "negociacao_id", "fornecedor_id", "produto_id", "preco_unitario", "quantidade_disponivel", "ativo"}
