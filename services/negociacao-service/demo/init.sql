-- Role e senha exclusivas do ambiente de demonstração.
CREATE ROLE svc_negociacao LOGIN PASSWORD 'negociacao_demo_app';

-- As mesmas permissões que a role terá no RDS do grupo de Banco.
GRANT SELECT, INSERT, UPDATE, DELETE ON public.negociacao_detalhe, public.negociacao_oferta_leilao,
    public.negociacao_lance, public.negociacao_proposta, public.negociacao_idempotency_keys,
    public.negociacao_processed_events, public.negociacao_outbox TO svc_negociacao;
GRANT SELECT, INSERT, UPDATE ON public.processo_negociacao TO svc_negociacao;

-- Produto da demo e do teste de fluxo real: o produto_id da negociação tem FK para public.produto.
INSERT INTO public.categoria_produto (id, nome) VALUES ('d0000000-0000-4000-8000-000000000001', 'Grãos');
INSERT INTO public.produto (id, categoria_id, nome, unidade_medida)
    VALUES ('d0000000-0000-4000-8000-000000000002', 'd0000000-0000-4000-8000-000000000001', 'Milho em grão', 'TON');
