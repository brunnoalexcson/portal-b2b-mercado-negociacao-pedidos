"""Grava no `public` do Banco como os outros serviços gravam antes de publicar (DG-73): empresa e endereço
(Identity), produto (Produtos), fornecimento (Fornecimento) e demanda (Demanda).

Usado pelos testes sobre PostgreSQL (`test_bdsd.py`, `test_fluxo_real.py`) e pela carga da demonstração
(`demo/popular.py`), sempre com um usuário administrador: a role `svc_mercado` só lê essas tabelas."""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import psycopg


class Publico:
    def __init__(self, dsn_admin: str, negociacao_obrigatoria: bool = True):
        """`negociacao_obrigatoria`: `fornecimento.negociacao_id` NOT NULL, como no BDSD sem o ajuste da BDSD#7."""
        self.dsn_admin = dsn_admin
        self.negociacao_obrigatoria = negociacao_obrigatoria
        self.categoria = None

    def executar(self, comando, parametros=()):
        with psycopg.connect(self.dsn_admin, autocommit=True) as conexao:
            cursor = conexao.execute(comando, parametros)
            return cursor.fetchall() if cursor.description else None

    def empresa(self, empresa_id: str, nome: str | None = None):
        numero = str(UUID(empresa_id).int)[-14:]
        self.executar("INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) "
                      "VALUES (%s, %s, %s, %s, 'x') ON CONFLICT (id) DO NOTHING",
                      (empresa_id, nome or f"Empresa {numero}", numero, f"{numero}@teste.local"))

    def endereco(self, empresa_id: str, local: dict | None):
        """Troca o endereço principal da empresa (`None` deixa a empresa sem endereço)."""
        self.empresa(empresa_id)
        self.executar("DELETE FROM public.endereco WHERE empresa_id = %s", (empresa_id,))
        if local is not None:
            self.executar("INSERT INTO public.endereco (empresa_id, tipo, cidade, estado, principal) "
                          "VALUES (%s, 'SEDE', %s, %s, TRUE)", (empresa_id, local["cidade"], local["uf"]))

    def produto(self, produto_id: str, nome: str = "Produto", unidade: str = "TON"):
        if self.categoria is None:
            linhas = self.executar("SELECT id FROM public.categoria_produto WHERE nome = 'GRAOS' ORDER BY id LIMIT 1")
            self.categoria = linhas[0][0] if linhas else self.executar(
                "INSERT INTO public.categoria_produto (nome) VALUES ('GRAOS') RETURNING id")[0][0]
        self.executar("INSERT INTO public.produto (id, categoria_id, nome, unidade_medida) VALUES (%s, %s, %s, %s) "
                      "ON CONFLICT (id) DO UPDATE SET nome = EXCLUDED.nome, unidade_medida = EXCLUDED.unidade_medida",
                      (produto_id, self.categoria, nome, unidade))

    def fornecimento(self, fornecimento_id: str, fornecedor: str, produto: str, preco, quantidade, ativo=True):
        self.empresa(fornecedor)
        negociacao = None
        if self.negociacao_obrigatoria:
            # sem a BDSD#7, todo fornecimento precisa apontar para um processo_negociacao
            [(negociacao,)] = self.executar("INSERT INTO public.processo_negociacao (produto_id) VALUES (%s) "
                                            "RETURNING id", (produto,))
        self.executar("INSERT INTO public.fornecimento (id, negociacao_id, fornecedor_id, produto_id, preco_unitario, "
                      "quantidade_disponivel, ativo) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE "
                      "SET fornecedor_id = EXCLUDED.fornecedor_id, produto_id = EXCLUDED.produto_id, "
                      "preco_unitario = EXCLUDED.preco_unitario, "
                      "quantidade_disponivel = EXCLUDED.quantidade_disponivel, "
                      "ativo = EXCLUDED.ativo",
                      (fornecimento_id, negociacao, fornecedor, produto, Decimal(str(preco)),
                       int(Decimal(str(quantidade))), ativo))

    def demanda(self, demanda_id: str, comprador: str, produto: str, quantidade, *, tipo="UNICA", preco_maximo=None,
                data_limite=None, status="ATIVA", criada_em=None):
        self.empresa(comprador)
        self.executar("INSERT INTO public.demanda (id, comprador_id, produto_id, quantidade_desejada, tipo_demanda, "
                      "preco_maximo, data_limite, status, data_criacao) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                      "ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status",
                      (demanda_id, comprador, produto, int(Decimal(str(quantidade))), tipo,
                       None if preco_maximo is None else Decimal(str(preco_maximo)), data_limite, status,
                       criada_em or datetime.now(timezone.utc)))
