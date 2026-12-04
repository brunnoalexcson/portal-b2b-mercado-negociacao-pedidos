-- Proposta para o BDSD #5. Aplicar em PostgreSQL 17.6 após o baseline DR-BD-002
-- e a instalação da revisão 0002 de Pedidos. O chamador precisa de permissões
-- próprias. Executar em transação pelo responsável pelo DDL.
-- Esta função é invocada explicitamente no ensaio. A API e o Kafka continuam
-- usando a persistência atual até a integração do modelo ser aprovada.

CREATE FUNCTION pedidos.registrar_venda_publica(p_pedido_id uuid)
RETURNS text
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog
AS $registro$
DECLARE
    pedido_local pedidos.pedido%ROWTYPE;
    negociacao_uuid uuid;
    comprador_uuid uuid;
    fornecedor_uuid uuid;
    produto_uuid uuid;
    id_registrado uuid;
    mesma_venda boolean;
BEGIN
    SELECT p.* INTO pedido_local
    FROM pedidos.pedido AS p
    WHERE p.pedido_id = p_pedido_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN 'PEDIDO_INEXISTENTE';
    END IF;
    IF pedido_local.comprador_id IS NULL OR pedido_local.vendido_em IS NULL
       OR pedido_local.status NOT IN ('VENDA_CONCLUIDA', 'AGUARDANDO_FRETE', 'FRETE_SELECIONADO', 'ENTREGUE') THEN
        RETURN 'SEM_VENDA';
    END IF;

    -- O DR-BD-002 usa INT. A conversão implícita do PostgreSQL arredondaria
    -- valores fracionários. O serviço continua aceitando DECIMAL internamente.
    IF pedido_local.quantidade <> trunc(pedido_local.quantidade)
       OR pedido_local.quantidade > 2147483647 THEN
        RETURN 'QUANTIDADE_INCOMPATIVEL';
    END IF;

    BEGIN
        negociacao_uuid := pedido_local.negociacao_id::uuid;
        comprador_uuid := pedido_local.comprador_id::uuid;
        fornecedor_uuid := pedido_local.fornecedor_id::uuid;
        produto_uuid := pedido_local.produto_id::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RETURN 'ID_INCOMPATIVEL';
    END;

    BEGIN
        INSERT INTO public.pedido (
            id, negociacao_id, comprador_id, fornecedor_id, produto_id, quantidade,
            valor_unitario, valor_total, status, data_criacao
        ) VALUES (
            p_pedido_id, negociacao_uuid, comprador_uuid, fornecedor_uuid, produto_uuid,
            pedido_local.quantidade::integer, pedido_local.valor_unitario, pedido_local.valor_total,
            pedido_local.status, pedido_local.criado_em
        ) ON CONFLICT (id) DO NOTHING
        RETURNING id INTO id_registrado;
    EXCEPTION WHEN foreign_key_violation THEN
        -- O chamador pode repetir depois que o domínio dono cadastrar a referência.
        RETURN 'REFERENCIA_AUSENTE';
    END;

    IF id_registrado IS NOT NULL THEN
        RETURN 'REGISTRADA';
    END IF;

    -- Compara o conteúdo da venda. O status e o endereço podem evoluir por
    -- outro passo da integração. Reexecutar esta função preserva esses dados.
    SELECT p.negociacao_id = negociacao_uuid AND p.comprador_id = comprador_uuid
       AND p.fornecedor_id = fornecedor_uuid AND p.produto_id = produto_uuid
       AND p.quantidade = pedido_local.quantidade
       AND p.valor_unitario = pedido_local.valor_unitario AND p.valor_total = pedido_local.valor_total
       AND p.data_criacao = pedido_local.criado_em
    INTO mesma_venda
    FROM public.pedido AS p
    WHERE p.id = p_pedido_id;

    IF NOT FOUND THEN
        -- A linha pode ter sido excluída por outro escritor depois do INSERT.
        RETURN 'REGISTRO_PUBLICO_INDISPONIVEL';
    END IF;
    IF mesma_venda THEN
        RETURN 'JA_REGISTRADA';
    END IF;

    RETURN 'CONFLITO_ID';
END
$registro$;

REVOKE EXECUTE ON FUNCTION pedidos.registrar_venda_publica(uuid) FROM PUBLIC;
DO $permissao$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'svc_pedidos') THEN
        GRANT EXECUTE ON FUNCTION pedidos.registrar_venda_publica(uuid) TO svc_pedidos;
    END IF;
END
$permissao$;
