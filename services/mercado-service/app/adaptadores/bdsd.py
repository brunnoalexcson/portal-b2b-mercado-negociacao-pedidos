"""`MercadoRepositorio` sobre o modelo do Banco (DR-BD-002, zzMaverick/BDSD), ligado por `MERCADO_BDSD_HIBRIDO=1`.

Produtos e ofertas são lidos do `public`, onde os serviços donos gravam (DG-72):
- `public.produto`: nome e `unidade_medida`;
- `public.fornecimento`: fornecedor, produto, `preco_unitario` (2 casas, como na API) e `quantidade_disponivel`
  (0 quando `ativo` é falso);
- endereço principal da empresa fornecedora em `public.endereco`: origem da oferta.

O Mercado não grava no `public`. `mercado.produto` e `mercado.oferta` guardam só o que o `public` não tem e o
domínio usa: os instantes dos eventos (RN-01 e RN-02), a data de criação da oferta (desempate da RN-11) e a origem
do evento, usada quando a empresa não tem endereço principal. O restante do estado continua no schema `mercado`
até o grupo de Banco responder onde ficam as tabelas de apoio.
"""
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

import psycopg
from psycopg_pool import PoolTimeout

from app.adaptadores.postgres import RepositorioPostgres
from app.contratos import UNIDADES

# Instante de um evento ainda não recebido: qualquer evento da oferta ou do produto é mais novo (RN-01, RN-02).
INICIO = datetime(1970, 1, 1, tzinfo=timezone.utc)
# Criação desconhecida (oferta que o Mercado só viu no `public`): desempata depois das conhecidas (RN-11).
FIM = datetime(9999, 12, 31, tzinfo=timezone.utc)
CENTAVO = Decimal("0.01")

LEITURA_PUBLIC = (
    "SELECT f.id, f.fornecedor_id, f.produto_id, f.preco_unitario, f.quantidade_disponivel, f.ativo, "
    "p.nome, p.unidade_medida, e.empresa_id, e.cidade, e.estado, e.principal "
    "FROM public.fornecimento f, public.produto p, public.endereco e LIMIT 0"
)

OFERTA = """
    SELECT f.id::text AS fornecimento_id, f.fornecedor_id::text AS fornecedor_id, f.produto_id::text AS produto_id,
           p.unidade_medida AS unidade, f.preco_unitario AS preco,
           CASE WHEN f.ativo THEN f.quantidade_disponivel ELSE 0 END AS quantidade_disponivel,
           e.cidade, e.estado, m.origem AS origem_evento,
           m.criada_em, m.dados_atualizados_em, m.estoque_atualizado_em
    FROM public.fornecimento f
    JOIN public.produto p ON p.id = f.produto_id AND p.unidade_medida = ANY(%(unidades)s)
    LEFT JOIN LATERAL (SELECT cidade, estado FROM public.endereco
                       WHERE empresa_id = f.fornecedor_id AND principal ORDER BY id LIMIT 1) e ON TRUE
    LEFT JOIN mercado.oferta m ON m.fornecimento_id = f.id::text
"""

PRODUTO = """
    SELECT p.id::text AS produto_id, p.nome, p.unidade_medida AS unidade, m.atualizado_em
    FROM public.produto p
    LEFT JOIN mercado.produto m ON m.produto_id = p.id::text
    WHERE p.id = %(id)s AND p.unidade_medida = ANY(%(unidades)s)
"""


def _uuid(valor) -> UUID | None:
    try:
        return UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return None


def _origem(linha) -> dict | None:
    cidade, uf = (linha["cidade"] or "").strip(), (linha["estado"] or "").strip()
    if cidade and uf:
        return {"cidade": cidade, "uf": uf.upper()}
    return linha["origem_evento"]


def _oferta(linha) -> dict:
    return {
        "fornecimentoId": linha["fornecimento_id"], "fornecedorId": linha["fornecedor_id"],
        "produtoId": linha["produto_id"], "unidade": linha["unidade"],
        "preco": linha["preco"].quantize(CENTAVO, rounding=ROUND_HALF_UP),
        "quantidadeDisponivel": Decimal(linha["quantidade_disponivel"]).quantize(CENTAVO),
        "origem": _origem(linha),
        "criadaEm": linha["criada_em"] or FIM,
        "dadosAtualizadosEm": linha["dados_atualizados_em"] or INICIO,
        "estoqueAtualizadoEm": linha["estoque_atualizado_em"] or INICIO,
    }


class RepositorioPostgresBdsd(RepositorioPostgres):
    """Mesmo repositório do schema `mercado`, com produtos e ofertas vindos do `public` (DG-72)."""

    def disponivel(self) -> bool:
        if not super().disponivel():
            return False
        try:
            with self.pool.connection(timeout=2) as conexao:
                conexao.execute(LEITURA_PUBLIC)
            return True
        except (psycopg.Error, PoolTimeout):
            return False

    # ------------------------------------------------------------ produtos

    def obter_produto(self, produto_id):
        uid = _uuid(produto_id)
        if uid is None:
            return None
        linha = self._sql(PRODUTO, {"id": uid, "unidades": list(UNIDADES)}).fetchone()
        if linha is None:
            return None
        return {"produtoId": linha["produto_id"], "nome": linha["nome"], "unidade": linha["unidade"],
                "atualizadoEm": linha["atualizado_em"] or INICIO}

    # `salvar_produto` herdado: grava em `mercado.produto` o instante do evento; nome e unidade lidos são os do public.

    # ------------------------------------------------------------ ofertas

    def obter_oferta(self, fornecimento_id):
        uid = _uuid(fornecimento_id)
        if uid is None:
            return None
        linha = self._sql(OFERTA + " WHERE f.id = %(id)s", {"id": uid, "unidades": list(UNIDADES)}).fetchone()
        return None if linha is None else _oferta(linha)

    def listar_ofertas_do_produto(self, produto_id):
        uid = _uuid(produto_id)
        if uid is None:
            return []
        linhas = self._sql(OFERTA + " WHERE f.produto_id = %(id)s ORDER BY f.id::text",
                           {"id": uid, "unidades": list(UNIDADES)}).fetchall()
        return [_oferta(linha) for linha in linhas]

    def salvar_oferta(self, oferta):
        """Grava os instantes e a origem do evento em `mercado.oferta`. Oferta que o Mercado só conhecia pelo
        `public` passa a ter como data de criação o instante do primeiro evento recebido dela."""
        dados = dict(oferta)
        if dados["criadaEm"] == FIM:
            conhecidos = [i for i in (dados["dadosAtualizadosEm"], dados["estoqueAtualizadoEm"]) if i != INICIO]
            if conhecidos:
                dados["criadaEm"] = min(conhecidos)
        super().salvar_oferta(dados)
