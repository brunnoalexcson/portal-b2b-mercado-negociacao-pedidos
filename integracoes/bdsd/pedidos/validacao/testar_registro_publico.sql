\set ON_ERROR_STOP on
\if :{?pedidos_validacao_descartavel}
SELECT :'pedidos_validacao_descartavel' = '1' AS pedidos_confirmou_base_descartavel \gset
\else
\set pedidos_confirmou_base_descartavel false
\endif
\if :pedidos_confirmou_base_descartavel
\else
DO $$ BEGIN
    RAISE EXCEPTION 'Execute a validação em uma base descartável com -v pedidos_validacao_descartavel=1.';
END $$;
\endif

BEGIN;

INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) VALUES
    ('10000000-0000-4000-8000-000000000001', 'Comprador teste', '99999999000001', 'comprador@bdsd.test', 'fixture'),
    ('10000000-0000-4000-8000-000000000002', 'Fornecedor teste', '99999999000002', 'fornecedor@bdsd.test', 'fixture');
INSERT INTO public.categoria_produto (id, nome)
VALUES ('10000000-0000-4000-8000-000000000003', 'Categoria teste');
INSERT INTO public.produto (id, categoria_id, nome)
VALUES ('10000000-0000-4000-8000-000000000004', '10000000-0000-4000-8000-000000000003', 'Milho');
INSERT INTO public.processo_negociacao (id, produto_id)
VALUES ('10000000-0000-4000-8000-000000000005', '10000000-0000-4000-8000-000000000004');

INSERT INTO pedidos.pedido (
    pedido_id, negociacao_id, fornecimento_id, tipo_negociacao, produto_id, fornecedor_id, comprador_id,
    quantidade, unidade, preco_unitario_oferta, valor_unitario, valor_total, produto_nome,
    tipo_transporte, peso_kg, origem, destino, status, reserva_situacao, versao, criado_em,
    atualizado_em, vendido_em, correlation_id
)
SELECT (concat('20000000-0000-4000-8000-00000000000', n))::uuid,
       CASE WHEN n = 6 THEN '10000000-0000-4000-8000-000000000006'
            ELSE '10000000-0000-4000-8000-000000000005' END,
       concat('oferta-teste-', n), 'LEILAO', '10000000-0000-4000-8000-000000000004',
       '10000000-0000-4000-8000-000000000002',
       CASE WHEN n IN (2, 3) THEN NULL WHEN n = 7 THEN 'empresa-sem-uuid'
            ELSE '10000000-0000-4000-8000-000000000001' END,
       CASE WHEN n = 4 THEN 1.25 WHEN n = 5 THEN 2147483648 ELSE 5 END,
       'KG', 13, 13, 65, 'Milho', 'GRANEL', 5, '{"cidade":"Jataí","uf":"GO"}'::jsonb,
       CASE WHEN n = 9 THEN '{"cidade":"Anápolis","uf":"GO"}'::jsonb END,
       CASE n WHEN 2 THEN 'CRIADO' WHEN 3 THEN 'CANCELADO' WHEN 9 THEN 'ENTREGUE'
            ELSE 'VENDA_CONCLUIDA' END,
       'CONFIRMADA', 3, '2026-12-03 15:00:00+00'::timestamptz, now(),
       CASE WHEN n NOT IN (2, 3) THEN now() END, 'bdsd-validacao'
FROM generate_series(1, 9) AS casos(n);

-- Este ID já existe no modelo oficial com outro valor. A operação deve preservá-lo.
INSERT INTO public.pedido
    (id, negociacao_id, comprador_id, fornecedor_id, produto_id, quantidade, valor_unitario, valor_total, status)
VALUES ('20000000-0000-4000-8000-000000000008', '10000000-0000-4000-8000-000000000005',
        '10000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000002',
        '10000000-0000-4000-8000-000000000004', 5, 99, 495, 'REGISTRO_EXISTENTE');

SET LOCAL ROLE svc_pedidos;
DO $permissao$
BEGIN
    BEGIN
        PERFORM pedidos.registrar_venda_publica('20000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'A função inseriu sem permissão explícita na tabela oficial';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'OK a operação respeita os privilégios da role de runtime';
    END;
END
$permissao$;
RESET ROLE;

GRANT USAGE ON SCHEMA public TO svc_pedidos;
GRANT SELECT, INSERT ON public.pedido TO svc_pedidos;
SET LOCAL ROLE svc_pedidos;

DO $casos$
DECLARE
    id_vendido constant uuid := '20000000-0000-4000-8000-000000000001';
    resultado text;
    caso record;
BEGIN
    FOR caso IN SELECT * FROM (VALUES
        ('20000000-0000-4000-8000-000000000001'::uuid, 'REGISTRADA'),
        ('20000000-0000-4000-8000-000000000001'::uuid, 'JA_REGISTRADA'),
        ('20000000-0000-4000-8000-000000000002'::uuid, 'SEM_VENDA'),
        ('20000000-0000-4000-8000-000000000003'::uuid, 'SEM_VENDA'),
        ('20000000-0000-4000-8000-000000000004'::uuid, 'QUANTIDADE_INCOMPATIVEL'),
        ('20000000-0000-4000-8000-000000000005'::uuid, 'QUANTIDADE_INCOMPATIVEL'),
        ('20000000-0000-4000-8000-000000000006'::uuid, 'REFERENCIA_AUSENTE'),
        ('20000000-0000-4000-8000-000000000007'::uuid, 'ID_INCOMPATIVEL'),
        ('20000000-0000-4000-8000-000000000008'::uuid, 'CONFLITO_ID'),
        ('20000000-0000-4000-8000-000000000009'::uuid, 'REGISTRADA'),
        ('20000000-0000-4000-8000-000000000010'::uuid, 'PEDIDO_INEXISTENTE')
    ) AS expectativas(id, esperado)
    LOOP
        resultado := pedidos.registrar_venda_publica(caso.id);
        IF resultado IS DISTINCT FROM caso.esperado THEN
            RAISE EXCEPTION 'Pedido %, esperado %, recebido %', caso.id, caso.esperado, resultado;
        END IF;
        RAISE NOTICE 'OK % %', caso.id, resultado;
    END LOOP;

    IF NOT EXISTS (SELECT 1 FROM public.pedido
        WHERE id = id_vendido AND status = 'VENDA_CONCLUIDA' AND quantidade = 5 AND valor_total = 65
          AND negociacao_id = '10000000-0000-4000-8000-000000000005'
          AND comprador_id = '10000000-0000-4000-8000-000000000001'
          AND fornecedor_id = '10000000-0000-4000-8000-000000000002'
          AND produto_id = '10000000-0000-4000-8000-000000000004'
          AND data_criacao = '2026-12-03 15:00:00+00'::timestamptz AND endereco_destino_id IS NULL) THEN
        RAISE EXCEPTION 'A venda registrada perdeu dados do modelo oficial';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.pedido WHERE id = '20000000-0000-4000-8000-000000000008'
        AND valor_total = 495 AND status = 'REGISTRO_EXISTENTE') THEN
        RAISE EXCEPTION 'O registro com UUID em conflito foi alterado';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.pedido WHERE id = '20000000-0000-4000-8000-000000000009'
        AND status = 'ENTREGUE' AND endereco_destino_id IS NULL) THEN
        RAISE EXCEPTION 'A venda avançada perdeu o status ou recebeu um endereço arbitrário';
    END IF;
    IF (SELECT count(*) FROM public.pedido WHERE id::text LIKE '20000000-0000-4000-8000-%') <> 3 THEN
        RAISE EXCEPTION 'Persiste um pedido indevido ou uma duplicata no modelo oficial';
    END IF;
END
$casos$;

RESET ROLE;
INSERT INTO public.processo_negociacao (id, produto_id)
VALUES ('10000000-0000-4000-8000-000000000006', '10000000-0000-4000-8000-000000000004');
SET LOCAL ROLE svc_pedidos;
DO $repetir$
BEGIN
    IF pedidos.registrar_venda_publica('20000000-0000-4000-8000-000000000006') IS DISTINCT FROM 'REGISTRADA' THEN
        RAISE EXCEPTION 'Falha ao repetir após provisionar a FK ausente';
    END IF;
    RAISE NOTICE 'OK repetir após provisionar a referência oficial';
END
$repetir$;

ROLLBACK;
