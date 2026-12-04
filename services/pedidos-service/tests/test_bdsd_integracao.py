"""Regressões do runtime de Pedidos sobre PostgreSQL com o modelo do BDSD."""
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.adaptadores.kafka import KafkaEventBus
from app.adaptadores.postgres import PostgresRepositorio
from app.main import create_app
from tests.dubles import Chaves, Relogio
from tests.test_aceitacao import Ambiente, CHAVE, COMP, F1E, F2E, F3E, N, PROD
from tests.test_postgres_integracao import banco_isolado, migrar

pytestmark = pytest.mark.skipif(os.getenv("PEDIDOS_DEMO") != "1", reason="Requer PostgreSQL da demo")

CATEGORIA = "36000000-0000-4000-8000-000000000001"
ENDERECO = "37000000-0000-4000-8000-000000000001"
DDL_MINIMO = """
    CREATE TABLE public.empresa (
        id uuid PRIMARY KEY,
        razao_social varchar(150) NOT NULL,
        cnpj varchar(14) NOT NULL UNIQUE,
        email varchar(150) NOT NULL UNIQUE,
        senha_hash varchar(255) NOT NULL
    );
    CREATE TABLE public.categoria_produto (id uuid PRIMARY KEY, nome varchar(100) NOT NULL);
    CREATE TABLE public.produto (
        id uuid PRIMARY KEY,
        categoria_id uuid NOT NULL REFERENCES public.categoria_produto(id),
        nome varchar(150) NOT NULL
    );
    CREATE TABLE public.processo_negociacao (
        id uuid PRIMARY KEY,
        produto_id uuid NOT NULL REFERENCES public.produto(id)
    );
    CREATE TABLE public.endereco (id uuid PRIMARY KEY, empresa_id uuid NOT NULL REFERENCES public.empresa(id));
    CREATE TABLE public.pedido (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        negociacao_id uuid NOT NULL REFERENCES public.processo_negociacao(id),
        comprador_id uuid NOT NULL REFERENCES public.empresa(id),
        fornecedor_id uuid NOT NULL REFERENCES public.empresa(id),
        produto_id uuid NOT NULL REFERENCES public.produto(id),
        quantidade int NOT NULL CHECK (quantidade > 0),
        valor_unitario numeric(18,4) NOT NULL,
        valor_total numeric(18,4) NOT NULL,
        valor_comissao numeric(18,4),
        endereco_destino_id uuid REFERENCES public.endereco(id),
        status varchar(20),
        data_criacao timestamptz NOT NULL DEFAULT now()
    );
"""


def instalar_publico(ddl):
    baseline = os.getenv("PEDIDOS_BDSD_BASELINE")
    estrutura = Path(baseline).read_text(encoding="utf-8-sig") if baseline else DDL_MINIMO
    with psycopg.connect(ddl, autocommit=True) as conn:
        conn.execute(estrutura)


def conceder_grants(ddl):
    with psycopg.connect(ddl) as conn:
        conn.execute("GRANT USAGE ON SCHEMA public TO svc_pedidos")
        conn.execute("GRANT SELECT, INSERT, UPDATE (status) ON public.pedido TO svc_pedidos")


def criar_negociacao_publica(ddl):
    with psycopg.connect(ddl) as conn:
        conn.execute("INSERT INTO public.processo_negociacao (id, produto_id) VALUES (%s, %s)", (N, PROD))


@pytest.fixture
def banco_bdsd(banco_isolado):
    ddl, _ = banco_isolado
    migrar()
    instalar_publico(ddl)
    conceder_grants(ddl)
    with psycopg.connect(ddl) as conn:
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash)
                VALUES (%s, %s, %s, %s, 'fixture')
            """, [(id_empresa, f"Empresa {i}", f"999999990000{i:02d}", f"empresa{i}@bdsd.test")
                  for i, id_empresa in enumerate((COMP, F1E, F2E, F3E), start=1)])
        conn.execute("INSERT INTO public.categoria_produto (id, nome) VALUES (%s, 'Grãos')", (CATEGORIA,))
        conn.execute("INSERT INTO public.produto (id, categoria_id, nome) VALUES (%s, %s, 'Milho')",
                     (PROD, CATEGORIA))
        conn.execute("INSERT INTO public.endereco (id, empresa_id) VALUES (%s, %s)", (ENDERECO, COMP))
    return banco_isolado


class OutboxSemKafka(KafkaEventBus):
    """Executa a publicação transacional real sem iniciar o loop de Kafka."""

    def de(self, topico):
        with self.repo.pool.connection() as conn:
            linhas = conn.execute(
                "SELECT chave, envelope FROM pedidos.outbox WHERE topico = %s ORDER BY criado_em, versao",
                (topico,),
            ).fetchall()
        return [(linha["chave"], linha["envelope"]) for linha in linhas]


class AmbientePostgres(Ambiente):
    def __init__(self, repo):
        self.repo = repo
        self.relogio = Relogio()
        self.bus = OutboxSemKafka(repo, "unused", "testes-bdsd")
        self.chaves = Chaves({"k1": CHAVE.public_key()})
        self.app = create_app(self.bus, self.relogio, repo, self.chaves)
        self.cliente = TestClient(self.app)
        self.p = {}

    def pedido(self, i):
        return self.repo.obter_pedido(self.p[i])


def repositorio_bdsd(dsn):
    from app.adaptadores.bdsd import PostgresRepositorioBdsd

    return PostgresRepositorioBdsd(dsn)


@pytest.fixture
def ambiente_bdsd(banco_bdsd):
    ddl, url_app = banco_bdsd
    repositorios = []

    def abrir(repositorio=repositorio_bdsd):
        repo = repositorio(url_app)
        repo.abrir()
        repositorios.append(repo)
        return AmbientePostgres(repo)

    try:
        yield ddl, abrir
    finally:
        for repo in repositorios:
            repo.fechar()


def pedidos_publicos(ddl):
    with psycopg.connect(ddl, row_factory=dict_row) as conn:
        linhas = conn.execute("SELECT *, ctid::text AS tupla FROM public.pedido").fetchall()
    return {str(linha["id"]): linha for linha in linhas}


def confirmar_venda(amb, quantidade, i=1):
    amb.B()
    amb.solicitar(i, quantidade=quantidade)
    amb.reservar(i, qtd=quantidade)
    fechamento = amb.fechamento() if 2 in amb.p else {
        "negociacaoId": N, "tipo": "LEILAO", "status": "ENCERRADO", "compradorId": COMP,
        "produtoId": PROD, "demandaId": None,
    }
    pedido = amb.pedido(i)
    fechamento["alocacoes"] = [{
        "fornecimentoId": pedido["fornecimentoId"], "fornecedorId": F1E, "pedidoId": amb.p[i],
        "quantidade": quantidade, "valorUnitario": 1, "valorTotal": quantidade,
    }]
    amb.fechar(fechamento)


def test_bdsd_projeta_a_venda_e_acompanha_o_status_sem_regravar(ambiente_bdsd):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir().R()
    assert pedidos_publicos(ddl) == {}

    fechamento = amb.fechar()
    vendidos = pedidos_publicos(ddl)
    assert set(vendidos) == {amb.p[1], amb.p[2]}
    assert amb.pedido(3)["status"] == "CANCELADO"
    venda = vendidos[amb.p[1]]
    assert venda == {
        "id": UUID(amb.p[1]), "negociacao_id": UUID(N), "comprador_id": UUID(COMP), "fornecedor_id": UUID(F1E),
        "produto_id": UUID(PROD), "quantidade": 5, "valor_unitario": Decimal("130.0000"),
        "valor_total": Decimal("650.0000"), "valor_comissao": None, "endereco_destino_id": None,
        "status": "VENDA_CONCLUIDA", "data_criacao": amb.relogio.agora, "tupla": venda["tupla"],
    }
    amb.bus.handlers["negociacao_fechada"](fechamento)
    assert amb.repo.reconciliar_publico() == 0
    assert pedidos_publicos(ddl) == vendidos

    with psycopg.connect(ddl) as conn:
        conn.execute("UPDATE public.pedido SET valor_comissao = 12.5, endereco_destino_id = %s WHERE id = %s",
                     (ENDERECO, amb.p[1]))
    assert amb.put_destino("COMP", chave="bdsd-destino").status_code == 200
    assert pedidos_publicos(ddl)[amb.p[1]]["status"] == "AGUARDANDO_FRETE"
    amb.solicitacao_frete()
    amb.selecionar()
    assert pedidos_publicos(ddl)[amb.p[1]]["status"] == "FRETE_SELECIONADO"
    amb.entregar()
    entregues = pedidos_publicos(ddl)
    entregue = entregues[amb.p[1]]
    assert entregue == {
        **venda, "status": "ENTREGUE", "valor_comissao": Decimal("12.5000"), "endereco_destino_id": UUID(ENDERECO),
        "tupla": entregue["tupla"],
    }
    assert entregues[amb.p[2]] == vendidos[amb.p[2]]
    assert amb.put_destino("COMP", chave="bdsd-destino").status_code == 200
    assert amb.repo.reconciliar_publico() == 0
    assert pedidos_publicos(ddl) == entregues


def test_bdsd_falta_de_fk_preserva_venda_e_outbox_e_reconcilia_status_corrente(ambiente_bdsd):
    ddl, abrir = ambiente_bdsd
    amb = abrir().V()
    assert pedidos_publicos(ddl) == {}
    assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
    assert [carga["status"] for carga in amb.atualizados(1)] == ["CRIADO", "VENDA_CONCLUIDA"]
    assert amb.put_destino("COMP").status_code == 200
    assert amb.repo.reconciliar_publico() == 0

    criar_negociacao_publica(ddl)
    assert amb.repo.reconciliar_publico(limite=1) == 1
    assert len(pedidos_publicos(ddl)) == 1
    assert amb.repo.reconciliar_publico() == 1
    vendas = pedidos_publicos(ddl)
    assert {id_pedido: venda["status"] for id_pedido, venda in vendas.items()} == {
        amb.p[1]: "AGUARDANDO_FRETE", amb.p[2]: "VENDA_CONCLUIDA",
    }
    assert amb.repo.reconciliar_publico() == 0
    assert pedidos_publicos(ddl) == vendas


@pytest.mark.parametrize("quantidade", [5.25, 2147483648], ids=["fracionaria", "fora_do_int"])
def test_bdsd_quantidade_irrepresentavel_preserva_venda_interna(ambiente_bdsd, quantidade, caplog):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir()
    with caplog.at_level(logging.WARNING):
        confirmar_venda(amb, quantidade)
    assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
    assert amb.pedido(1)["quantidade"] == Decimal(str(quantidade))
    assert amb.atualizados(1)[-1]["status"] == "VENDA_CONCLUIDA"
    assert pedidos_publicos(ddl) == {}
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert amb.repo.reconciliar_publico() == 0


def test_bdsd_colisao_de_id_preserva_registro_publico(ambiente_bdsd, caplog):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir().R()
    with psycopg.connect(ddl) as conn:
        conn.execute("""
            INSERT INTO public.pedido (id, negociacao_id, comprador_id, fornecedor_id, produto_id, quantidade,
                                       valor_unitario, valor_total, status, data_criacao)
            VALUES (%s, %s, %s, %s, %s, 5, 200, 1000, 'EXISTENTE', %s)
        """, (amb.p[1], N, COMP, F1E, PROD, amb.relogio.agora))
    anterior = pedidos_publicos(ddl)[amb.p[1]]
    amb.fechar()
    assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
    assert amb.put_destino("COMP").status_code == 200
    assert amb.repo.reconciliar_publico() == 0
    publicos = pedidos_publicos(ddl)
    assert publicos[amb.p[1]] == anterior
    assert publicos[amb.p[2]]["status"] == "VENDA_CONCLUIDA"

    # Mesmo status com conteúdo divergente precisa continuar visível na reconciliação.
    with psycopg.connect(ddl) as conn:
        conn.execute("UPDATE public.pedido SET status = 'AGUARDANDO_FRETE' WHERE id = %s", (amb.p[1],))
    caplog.clear()
    assert amb.repo.reconciliar_publico() == 0
    assert any(getattr(r, "codigo", None) == "BDSD_CONFLITO_PEDIDO" for r in caplog.records)
    assert pedidos_publicos(ddl)[amb.p[1]]["valor_total"] == anterior["valor_total"]


def test_bdsd_lock_externo_nao_prende_a_venda_e_a_prontidao(ambiente_bdsd):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir().R()

    with ThreadPoolExecutor(max_workers=2) as executor, psycopg.connect(ddl) as bloqueador:
        bloqueador.execute("LOCK TABLE public.pedido IN ACCESS EXCLUSIVE MODE")
        try:
            venda = executor.submit(amb.fechar)
            prontidao = executor.submit(amb.repo.disponivel)
            venda.result(timeout=3)
            assert not prontidao.result(timeout=3)
            assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
            assert amb.atualizados(1)[-1]["status"] == "VENDA_CONCLUIDA"
        finally:
            bloqueador.rollback()

    assert amb.repo.reconciliar_publico() == 2
    assert pedidos_publicos(ddl)[amb.p[1]]["status"] == "VENDA_CONCLUIDA"


def test_bdsd_readiness_exige_schema_atual_tabela_e_grants(banco_isolado):
    ddl, url_app = banco_isolado
    migrar("0001")
    instalar_publico(ddl)
    conceder_grants(ddl)
    repo = repositorio_bdsd(url_app)
    repo.abrir()
    try:
        assert not repo.disponivel()
        migrar()
        assert repo.disponivel()
        for permissao in ("SELECT", "INSERT", "UPDATE (status)"):
            with psycopg.connect(ddl) as conn:
                conn.execute(f"REVOKE {permissao} ON public.pedido FROM svc_pedidos")
            assert not repo.disponivel(), permissao
            conceder_grants(ddl)
            assert repo.disponivel()
        with psycopg.connect(ddl) as conn:
            conn.execute("ALTER TABLE public.pedido RENAME TO pedido_indisponivel")
        assert not repo.disponivel()
    finally:
        repo.fechar()


def test_bdsd_reconcilia_status_apos_restauracao_de_grant(ambiente_bdsd):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir().V()
    venda = pedidos_publicos(ddl)[amb.p[1]]
    with psycopg.connect(ddl) as conn:
        conn.execute("REVOKE UPDATE (status) ON public.pedido FROM svc_pedidos")
    assert not amb.repo.disponivel()
    assert amb.put_destino("COMP").status_code == 200
    assert amb.atualizados(1)[-1]["status"] == "AGUARDANDO_FRETE"
    assert pedidos_publicos(ddl)[amb.p[1]] == venda

    conceder_grants(ddl)
    assert amb.repo.disponivel()
    assert amb.repo.reconciliar_publico() == 1
    assert pedidos_publicos(ddl)[amb.p[1]]["status"] == "AGUARDANDO_FRETE"
    assert amb.repo.reconciliar_publico() == 0


def test_bdsd_rollback_da_outbox_desfaz_venda_interna_e_publica(ambiente_bdsd):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir().R()
    with psycopg.connect(ddl) as conn:
        conn.execute("""
            ALTER TABLE pedidos.outbox ADD CONSTRAINT teste_impede_evento_de_venda
                CHECK (envelope #>> '{payload,status}' IS DISTINCT FROM 'VENDA_CONCLUIDA')
        """)
    evento = amb.fechar()
    assert amb.pedido(1)["status"] == "CRIADO"
    assert [carga["status"] for carga in amb.atualizados(1)] == ["CRIADO"]
    assert pedidos_publicos(ddl) == {}

    with psycopg.connect(ddl) as conn:
        conn.execute("ALTER TABLE pedidos.outbox DROP CONSTRAINT teste_impede_evento_de_venda")
    amb.bus.handlers["negociacao_fechada"](evento)
    assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
    assert amb.atualizados(1)[-1]["status"] == "VENDA_CONCLUIDA"
    assert pedidos_publicos(ddl)[amb.p[1]]["status"] == "VENDA_CONCLUIDA"


def test_postgres_padrao_mantem_venda_interna_sem_projecao(ambiente_bdsd):
    ddl, abrir = ambiente_bdsd
    criar_negociacao_publica(ddl)
    amb = abrir(PostgresRepositorio).V()
    assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
    assert amb.atualizados(1)[-1]["status"] == "VENDA_CONCLUIDA"
    assert pedidos_publicos(ddl) == {}
