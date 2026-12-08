"""Repositório Postgres sobre o modelo do BDSD (baseline + migrations 005, 008, 009 e 012), com PostgreSQL real da demo."""
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from app.adaptadores.kafka import KafkaEventBus
from app.adaptadores.postgres import PostgresRepositorio
from app.main import create_app, reconciliar
from tests.dubles import Chaves, Relogio
from tests.test_aceitacao import CHAVE, COMP, F1E, F2E, F3E, N, OFERTAS, OUTRA, PROD, Ambiente

pytestmark = pytest.mark.skipif(os.getenv("PEDIDOS_DEMO") != "1", reason="Requer PostgreSQL da demo")

BDSD = Path(__file__).resolve().parent.parent / "migracoes" / "bdsd"
CATEGORIA = "36000000-0000-4000-8000-000000000001"


def instalar_bdsd(url_admin, migrations=True):
    """Mesma ordem de demo/bdsd.sh: baseline, grants do kit e migrations."""
    arquivos = sorted(BDSD.glob("*.sql")) + (sorted((BDSD / "migrations").glob("*.sql")) if migrations else [])
    with psycopg.connect(url_admin, autocommit=True) as conn:
        for arquivo in arquivos:
            conn.execute(arquivo.read_text(encoding="utf-8-sig"))


def cadastrar_public(url_admin):
    """O que Usuários, Mercado e Negociação gravam no public antes dos eventos que o Pedidos consome."""
    with psycopg.connect(url_admin) as conn, conn.cursor() as cur:
        cur.executemany("INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) VALUES (%s,%s,%s,%s,'x')",
                        [(e, f"Empresa {i}", f"9999999900{i:04d}", f"e{i}@bdsd.test")
                         for i, e in enumerate((COMP, OUTRA, F1E, F2E, F3E))])
        cur.executemany("INSERT INTO public.endereco (empresa_id, cidade, estado, principal) VALUES (%s,%s,'GO',true)",
                        [(COMP, "Anápolis")] + [(emp, cidade) for _, emp, cidade, _, _ in OFERTAS.values()])
        cur.execute("INSERT INTO public.categoria_produto (id, nome) VALUES (%s, 'Grãos')", (CATEGORIA,))
        cur.execute("""INSERT INTO public.produto (id, categoria_id, nome, unidade_medida, tipo_transporte_necessario)
                       VALUES (%s, %s, 'Milho em grão', 'TON', 'GRANEL')""", (PROD, CATEGORIA))
        cur.execute("INSERT INTO public.processo_negociacao (id, produto_id, modo) VALUES (%s, %s, 'LEILAO')", (N, PROD))
        cur.executemany("""INSERT INTO public.fornecimento (id, negociacao_id, fornecedor_id, produto_id, preco_unitario,
                             quantidade_disponivel) VALUES (%s,%s,%s,%s,%s,100)""",
                        [(forn, N, emp, PROD, preco) for forn, emp, _, _, preco in OFERTAS.values()])


@pytest.fixture
def banco_isolado():
    admin_url = os.environ["TEST_DATABASE_ADMIN_URL"]
    nome = "pedidos_teste_" + uuid4().hex
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
    try:
        yield make_conninfo(admin_url, dbname=nome), make_conninfo(os.environ["DATABASE_URL"], dbname=nome)
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(nome)))


@pytest.fixture
def banco(banco_isolado):
    admin, _ = banco_isolado
    instalar_bdsd(admin)
    cadastrar_public(admin)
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
        self.bus = OutboxSemKafka(repo, "unused", "testes-postgres")
        self.chaves = Chaves({"k1": CHAVE.public_key()})
        self.app = create_app(self.bus, self.relogio, repo, self.chaves)
        self.cliente = TestClient(self.app)
        self.p = {}

    def pedido(self, i):
        return self.repo.obter_pedido(self.p[i])


@pytest.fixture
def ambiente(banco):
    admin, url_app = banco
    repositorios = []

    def abrir():
        repo = PostgresRepositorio(url_app)
        repo.abrir()
        repositorios.append(repo)
        return AmbientePostgres(repo)

    try:
        yield admin, abrir
    finally:
        for repo in repositorios:
            repo.fechar()


def consultar(url_admin, consulta, parametros=()):
    with psycopg.connect(url_admin, row_factory=dict_row) as conn:
        return conn.execute(consulta, parametros).fetchall()


def test_venda_sai_do_temporario_para_public_pedido_com_historico_e_frete(ambiente):
    admin, abrir = ambiente
    amb = abrir().R()
    temporarios = consultar(admin, "SELECT id::text, quantidade, reserva_situacao FROM pedidos.pedido_temporario")
    assert {t["id"] for t in temporarios} == {amb.p[1], amb.p[2], amb.p[3]}
    assert {t["reserva_situacao"] for t in temporarios} == {"CONFIRMADA"}
    assert consultar(admin, "SELECT id FROM public.pedido") == []

    amb.fechar()
    assert consultar(admin, "SELECT id FROM pedidos.pedido_temporario") == []
    vendidos = {str(v["id"]): v for v in consultar(admin, "SELECT * FROM public.pedido")}
    assert set(vendidos) == {amb.p[1], amb.p[2]}
    venda = vendidos[amb.p[1]]
    assert (venda["negociacao_id"], venda["comprador_id"], venda["fornecedor_id"], venda["produto_id"],
            venda["quantidade"], venda["valor_unitario"], venda["valor_total"], venda["status"]) == (
        UUID(N), UUID(COMP), UUID(F1E), UUID(PROD), 5, Decimal("130.0000"), Decimal("650.0000"), "VENDA_CONCLUIDA")
    cancelado = amb.pedido(3)
    assert (cancelado["status"], cancelado["motivoCancelamento"]) == ("CANCELADO", "FORA_DO_LOTE")
    assert [(h["versao"], h["status"], h["reserva_situacao"]) for h in consultar(
        admin, "SELECT * FROM pedidos.pedido_historico WHERE pedido_id = %s ORDER BY versao", (amb.p[1],))] == [
        (1, "CRIADO", "PENDENTE"), (2, "CRIADO", "CONFIRMADA"), (3, "VENDA_CONCLUIDA", "CONFIRMADA")]

    assert amb.put_destino("COMP", chave="pg-destino").status_code == 200
    destino = consultar(admin, """SELECT p.status, e.cidade FROM public.pedido p
                                  JOIN public.endereco e ON e.id = p.endereco_destino_id WHERE p.id = %s""",
                        (amb.p[1],))
    assert destino == [{"status": "AGUARDANDO_FRETE", "cidade": "Anápolis"}]
    amb.solicitacao_frete()
    amb.selecionar()
    amb.entregar()
    assert consultar(admin, "SELECT status FROM public.pedido WHERE id = %s", (amb.p[1],)) == [{"status": "ENTREGUE"}]

    detalhe = amb.get(f"/api/v1/pedidos/{amb.p[1]}", "COMP").json()
    assert detalhe["origem"] == {"cidade": "Rio Verde", "uf": "GO"} and detalhe["destino"]["cidade"] == "Anápolis"
    assert detalhe["frete"]["entregaId"] == "ent-go-31" and detalhe["versao"] == 6
    historico = amb.get(f"/api/v1/pedidos/{amb.p[1]}/historico", "COMP").json()
    assert [h["status"] for h in historico["items"]] == [
        "CRIADO", "CRIADO", "VENDA_CONCLUIDA", "AGUARDANDO_FRETE", "FRETE_SELECIONADO", "ENTREGUE"]
    assert amb.get("/api/v1/pedidos", "COMP").json()["total"] == 2
    assert amb.get("/api/v1/pedidos", "ADMIN").json()["total"] == 3
    assert amb.get(f"/api/v1/pedidos/{amb.p[3]}", "COMP").status_code == 404
    assert [c["versao"] for c in amb.atualizados(1)] == [2, 3, 4, 5, 6]


def test_destino_sem_endereco_cadastrado_e_gravado_no_public(ambiente):
    admin, abrir = ambiente
    amb = abrir().R()
    amb.fechar()
    cidade = "Goiânia " + "a" * 150  # a API aceita 255; public.endereco.cidade, 100
    assert amb.put_destino("COMP", 1, {"cidade": cidade, "uf": "GO"}).status_code == 200
    assert amb.put_destino("COMP", 2, {"cidade": cidade, "uf": "GO"}).status_code == 200
    destinos = consultar(admin, """SELECT e.id, e.empresa_id, e.tipo, e.cidade, e.estado FROM public.pedido p
                                   JOIN public.endereco e ON e.id = p.endereco_destino_id""")
    assert len(destinos) == 2 and destinos[0] == destinos[1]  # o segundo pedido reaproveita o endereço
    assert (destinos[0]["empresa_id"], destinos[0]["tipo"], destinos[0]["cidade"], destinos[0]["estado"]) == (
        UUID(COMP), "ENTREGA", cidade[:100], "GO")
    assert amb.get(f"/api/v1/pedidos/{amb.p[1]}", "COMP").json()["destino"]["cidade"] == cidade


def test_recusa_de_reserva_apaga_o_temporario_e_mantem_a_consulta(ambiente):
    admin, abrir = ambiente
    amb = abrir().T()
    amb.recusar(1)
    assert {t["id"] for t in consultar(admin, "SELECT id::text FROM pedidos.pedido_temporario")} == {amb.p[2], amb.p[3]}
    r = amb.get(f"/api/v1/pedidos/{amb.p[1]}", "F1").json()
    assert (r["status"], r["reservaSituacao"], r["motivoCancelamento"]) == (
        "CANCELADO", "RECUSADA", "ESTOQUE_INSUFICIENTE")
    assert [h["status"] for h in amb.get(f"/api/v1/pedidos/{amb.p[1]}/historico", "F1").json()["items"]] == [
        "CRIADO", "CANCELADO"]
    eventos = len(amb.atualizados(1))
    amb.recusar(1)
    amb.solicitar(1)
    assert len(amb.atualizados(1)) == eventos and len(amb.bus.de("pedido_criado")) == 3


def test_solicitacao_espera_a_oferta_chegar_ao_public(ambiente):
    admin, abrir = ambiente
    forn, emp, _, _, preco = OFERTAS[1]
    with psycopg.connect(admin) as conn:
        conn.execute("DELETE FROM public.fornecimento WHERE id = %s", (forn,))
    amb = abrir()
    amb.produto()
    amb.solicitar(1)
    assert amb.bus.de("pedido_criado") == [] and amb.repo.listar_pendentes(10)[0]["causa"] == "OFERTA_AUSENTE"
    with psycopg.connect(admin) as conn:
        conn.execute("""INSERT INTO public.fornecimento (id, negociacao_id, fornecedor_id, produto_id, preco_unitario,
                          quantidade_disponivel) VALUES (%s, %s, %s, %s, %s, 100)""", (forn, N, emp, PROD, preco))
    amb.oferta(1)
    assert len(amb.bus.de("pedido_criado")) == 1 and amb.repo.listar_pendentes(10) == []
    assert consultar(admin, "SELECT fornecimento_id::text FROM pedidos.pedido_temporario") == [{"fornecimento_id": forn}]


def test_prontidao_exige_as_migrations_do_bdsd(banco_isolado):
    admin, url_app = banco_isolado
    repo = PostgresRepositorio(url_app)
    repo.abrir()
    try:
        instalar_bdsd(admin, migrations=False)
        assert repo.disponivel() is False
        for arquivo in sorted((BDSD / "migrations").glob("*.sql")):
            with psycopg.connect(admin, autocommit=True) as conn:
                conn.execute(arquivo.read_text(encoding="utf-8-sig"))
        assert repo.disponivel() is True
        with psycopg.connect(admin) as conn:
            conn.execute("REVOKE INSERT ON pedidos.pedido_historico FROM svc_pedidos")
        assert repo.disponivel() is False
    finally:
        repo.fechar()


def test_svc_pedidos_nao_altera_historico_nem_auditoria(ambiente):
    _, abrir = ambiente
    amb = abrir().V()
    with amb.repo.pool.connection() as conn:
        for comando in ("UPDATE pedidos.pedido_historico SET motivo = 'x'", "DELETE FROM pedidos.audit_log"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(comando)
            conn.rollback()


def test_falha_na_outbox_desfaz_a_venda(ambiente):
    admin, abrir = ambiente
    amb = abrir().R()
    with psycopg.connect(admin) as conn:
        conn.execute("""ALTER TABLE pedidos.outbox ADD CONSTRAINT teste_impede_venda
                        CHECK (envelope #>> '{payload,status}' IS DISTINCT FROM 'VENDA_CONCLUIDA')""")
    evento = amb.fechar()
    assert amb.pedido(1)["status"] == "CRIADO" and consultar(admin, "SELECT id FROM public.pedido") == []
    assert len(consultar(admin, "SELECT id FROM pedidos.pedido_temporario")) == 3
    with psycopg.connect(admin) as conn:
        conn.execute("ALTER TABLE pedidos.outbox DROP CONSTRAINT teste_impede_venda")
    amb.bus.handlers["negociacao_fechada"](evento)
    assert amb.pedido(1)["status"] == "VENDA_CONCLUIDA"
    assert consultar(admin, "SELECT status FROM public.pedido WHERE id = %s", (amb.p[1],)) == [
        {"status": "VENDA_CONCLUIDA"}]


def test_leitura_para_aplicar_produto_serializa_duas_transacoes(banco):
    _, url_app = banco
    repo = PostgresRepositorio(url_app)
    repo.abrir()
    iniciou = Event()

    def concorrente():
        with repo.transacao():
            iniciou.set()
            return repo.obter_produto(PROD, bloquear=True)

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            with repo.transacao():
                assert repo.obter_produto(PROD, bloquear=True)["timestamp"] is None
                futura = executor.submit(concorrente)
                assert iniciou.wait(timeout=3)
                with pytest.raises(FutureTimeout):
                    futura.result(timeout=0.2)
                repo.salvar_produto({"produtoId": PROD, "nome": "Milho", "unidade": "TON", "tipoTransporte": "GRANEL",
                                     "pesoUnitarioKg": None, "timestamp": datetime(2026, 11, 28, tzinfo=timezone.utc)})
            assert futura.result(timeout=3)["timestamp"] == datetime(2026, 11, 28, tzinfo=timezone.utc)
    finally:
        repo.fechar()


def test_cursores_percorrem_pendencias_e_entregas_com_empates(banco):
    _, url_app = banco
    repo = PostgresRepositorio(url_app)
    repo.abrir()
    ambiente = Ambiente()
    ambiente.B()
    ambiente.solicitar(1)
    pedido = next(iter(ambiente.repo.pedidos.values()))
    momento = datetime(2026, 11, 28, tzinfo=timezone.utc)
    try:
        with repo.transacao():
            repo.inserir_pedido(pedido)
            for indice in range(105):
                repo.salvar_pendente({"negociacaoId": f"n-{indice:03d}", "fornecimentoId": "f", "causa": "OFERTA_AUSENTE",
                                      "payload": {"produtoId": "p", "quantidade": 5, "precoUnitario": 10},
                                      "eventId": str(uuid4()), "correlationId": "cursor", "recebidoEm": momento})
                repo.salvar_entrega_pendente({"pedidoId": pedido["pedidoId"], "entregaId": f"e-{indice:03d}",
                                              "transportadoraId": "t", "entregueEm": momento, "eventId": str(uuid4()),
                                              "correlationId": "cursor", "recebidoEm": momento})
        pendentes = repo.listar_pendentes(100)
        ultimo = pendentes[-1]
        cursor = (ultimo["recebidoEm"], ultimo["negociacaoId"], ultimo["fornecimentoId"])
        with repo.transacao():
            for item in pendentes:
                repo.remover_pendente(item["negociacaoId"], item["fornecimentoId"])
        assert [p["negociacaoId"] for p in repo.listar_pendentes(100, apos=cursor)] == [
            f"n-{i:03d}" for i in range(100, 105)]
        assert [p["negociacaoId"] for p in repo.listar_pendentes(100)] == [f"n-{i:03d}" for i in range(100, 105)]
        entregas = repo.listar_entregas_pendentes(None, 100)
        ultima = entregas[-1]
        cursor = (ultima["recebidoEm"], ultima["pedidoId"], ultima["entregaId"])
        assert [e["entregaId"] for e in repo.listar_entregas_pendentes(None, 100, apos=cursor)] == [
            f"e-{i:03d}" for i in range(100, 105)]
        repo.remover_entrega_pendente(pedido["pedidoId"], "e-000")
        assert len(repo.listar_entregas_pendentes(pedido["pedidoId"], 200)) == 104
    finally:
        repo.fechar()


def test_peso_vem_de_produto_detalhe(ambiente):
    admin, abrir = ambiente
    with psycopg.connect(admin) as conn:
        conn.execute("UPDATE public.produto SET unidade_medida = 'UN' WHERE id = %s", (PROD,))
        conn.execute("INSERT INTO produtos.produto_detalhe (produto_id, peso_unitario_kg) VALUES (%s, 60)", (PROD,))
    amb = abrir()
    amb.produto()
    amb.oferta(1)
    amb.solicitar(1)
    pedido = amb.pedido(1)
    assert (pedido["unidade"], pedido["pesoKg"]) == ("UN", Decimal("300.000"))


def test_oferta_gravada_pela_negociacao_e_achada_pelo_vinculo(ambiente):
    """BDSD 008: a Negociação grava public.fornecimento com id próprio; o evento traz o id da oferta."""
    admin, abrir = ambiente
    oferta, emp, _, _, preco = OFERTAS[1]
    outra_negociacao = str(uuid4())

    def gravar_na_negociacao(negociacao):
        with psycopg.connect(admin) as conn:
            linha = conn.execute("""INSERT INTO public.fornecimento (negociacao_id, fornecedor_id, produto_id,
                                      preco_unitario, quantidade_disponivel) VALUES (%s, %s, %s, %s, 100)
                                    RETURNING id::text""", (negociacao, emp, PROD, preco)).fetchone()[0]
            conn.execute("INSERT INTO fornecimentos.fornecimento_oferta VALUES (%s, %s, %s)",
                         (linha, oferta, negociacao))
        return linha

    with psycopg.connect(admin) as conn:
        conn.execute("DELETE FROM public.fornecimento WHERE id = %s", (oferta,))
        conn.execute("""INSERT INTO fornecimentos.oferta (id, fornecedor_id, produto_id, preco_unitario, quantidade)
                        VALUES (%s, %s, %s, %s, 100)""", (oferta, emp, PROD, preco))
        conn.execute("INSERT INTO public.processo_negociacao (id, produto_id, modo) VALUES (%s, %s, 'LEILAO')",
                     (outra_negociacao, PROD))
    gravar_na_negociacao(outra_negociacao)  # a mesma oferta em outra negociação não serve
    amb = abrir()
    amb.produto()
    amb.solicitar(1)
    assert amb.bus.de("pedido_criado") == [] and amb.repo.listar_pendentes(10)[0]["causa"] == "OFERTA_AUSENTE"

    linha = gravar_na_negociacao(N)
    reconciliar(amb.app)
    criados = amb.bus.de("pedido_criado")
    assert len(criados) == 1 and criados[0][1]["payload"]["fornecimentoId"] == oferta
    assert consultar(admin, "SELECT fornecimento_id::text FROM pedidos.pedido_temporario") == [{"fornecimento_id": linha}]
