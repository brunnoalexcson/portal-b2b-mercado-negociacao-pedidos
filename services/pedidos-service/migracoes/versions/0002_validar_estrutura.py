"""Distingue o schema v2.2 das estruturas antigas que também usavam revisão 0001."""
from alembic import op
from sqlalchemy import inspect

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Snapshot independente do código runtime: uma revisão aplicada permanece imutável.
COLUNAS = {
    "produto": "produto_id nome unidade tipo_transporte peso_unitario_kg evento_em",
    "oferta": "fornecimento_id fornecedor_id produto_id unidade origem",
    "negociacao_encerrada": "negociacao_id status comprador_id alocacoes recebido_em",
    "solicitacao_pendente": "negociacao_id fornecimento_id produto_id payload event_id correlation_id causa recebido_em",
    "pedido": "pedido_id negociacao_id fornecimento_id tipo_negociacao produto_id fornecedor_id comprador_id "
              "quantidade unidade preco_unitario_oferta valor_unitario valor_total produto_nome tipo_transporte "
              "peso_kg origem destino data_entrega_desejada status reserva_situacao motivo_cancelamento "
              "solicitacao_frete_vigente_id frete ocorrencia_frete versao criado_em atualizado_em vendido_em "
              "entregue_em correlation_id",
    "pedido_historico": "pedido_id versao status_anterior status reserva_situacao origem motivo event_id usuario "
                        "correlation_id ocorrido_em",
    "audit_log": "id acao instante detalhe pedido_id negociacao_id usuario empresa event_id correlation_id",
    "solicitacao_frete": "solicitacao_frete_id pedido_id situacao indisponivel motivo_indisponivel anterior_id selecoes",
    "entrega_pendente": "pedido_id entrega_id transportadora_id entregue_em event_id correlation_id recebido_em",
    "processed_events": "source event_id topico processado_em",
    "idempotency_keys": "escopo hash status corpo expira_em",
    "outbox": "event_id topico chave envelope pedido_id versao criado_em tentativas proximo_envio confirmado_em",
}


def upgrade():
    inspetor = inspect(op.get_bind())
    tabelas = set(inspetor.get_table_names(schema="pedidos"))
    faltantes = []
    for tabela, campos in COLUNAS.items():
        if tabela not in tabelas:
            faltantes.append(tabela)
            continue
        existentes = {coluna["name"] for coluna in inspetor.get_columns(tabela, schema="pedidos")}
        faltantes.extend(f"{tabela}.{coluna}" for coluna in set(campos.split()) - existentes)
    if faltantes:
        raise RuntimeError(
            "Schema pedidos incompatível com a v2.2, embora marcado como 0001. "
            "Dados preservados. Faça backup e combine a conversão do schema legado com a Infra. "
            "Estruturas ausentes: " + ", ".join(sorted(faltantes))
        )


def downgrade():
    # A revisão apenas verifica a estrutura e registra a compatibilidade.
    return
