-- Role e senha exclusivas do ambiente de demonstração.
CREATE ROLE svc_negociacao LOGIN PASSWORD 'negociacao_demo_app';

-- Só as tabelas que o serviço usa: no RDS o kit da Infra dá DML em todo o public, e essa permissão é do Banco e da Infra.
GRANT SELECT, INSERT, UPDATE, DELETE ON public.processo_negociacao, public.negociacao_detalhe, public.negociacao_lance,
    public.negociacao_proposta, public.fornecimento TO svc_negociacao;
-- A demanda é lida na abertura: fora de public.demanda, demanda_id fica nulo.
GRANT SELECT ON public.demanda TO svc_negociacao;
GRANT USAGE ON SCHEMA negociacao TO svc_negociacao;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA negociacao TO svc_negociacao;
-- O vínculo da 008: no RDS a leitura vem da 008; o INSERT depende do Banco.
GRANT USAGE ON SCHEMA fornecimentos TO svc_negociacao;
GRANT SELECT, INSERT ON fornecimentos.fornecimento_oferta TO svc_negociacao;

-- Produto da demo e do teste de fluxo real: o produto_id da negociação tem FK para public.produto.
INSERT INTO public.categoria_produto (id, nome) VALUES ('d0000000-0000-4000-8000-000000000001', 'Grãos');
INSERT INTO public.produto (id, categoria_id, nome, unidade_medida)
    VALUES ('d0000000-0000-4000-8000-000000000002', 'd0000000-0000-4000-8000-000000000001', 'Milho em grão', 'TON');

-- Empresas da demo: lance e proposta têm FK para public.empresa. CNPJ, e-mail e senha são fictícios.
INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) VALUES
    ('e0000000-0000-4000-8000-0000000000a1', 'Comprador A', '00000000000101', 'comprador-a@demo.local', 'demo'),
    ('e0000000-0000-4000-8000-0000000000a2', 'Comprador B', '00000000000102', 'comprador-b@demo.local', 'demo'),
    ('e0000000-0000-4000-8000-0000000000b1', 'Fornecedor X', '00000000000201', 'fornecedor-x@demo.local', 'demo'),
    ('e0000000-0000-4000-8000-0000000000b2', 'Fornecedor A', '00000000000202', 'fornecedor-a@demo.local', 'demo'),
    ('e0000000-0000-4000-8000-0000000000b3', 'Fornecedor B', '00000000000203', 'fornecedor-b@demo.local', 'demo');

-- Demandas dos compradores, informadas no lance (FK para public.demanda) e na venda direta.
INSERT INTO public.demanda (id, comprador_id, produto_id, quantidade_desejada) VALUES
    ('e0000000-0000-4000-8000-0000000000d1', 'e0000000-0000-4000-8000-0000000000a1',
     'd0000000-0000-4000-8000-000000000002', 50),
    ('e0000000-0000-4000-8000-0000000000d2', 'e0000000-0000-4000-8000-0000000000a2',
     'd0000000-0000-4000-8000-000000000002', 30);

-- Ofertas da demo, como o Fornecimento grava: o vínculo de fornecimentos.fornecimento_oferta tem FK para elas.
INSERT INTO fornecimentos.oferta (id, fornecedor_id, produto_id, preco_unitario, quantidade) VALUES
    ('e0000000-0000-4000-8000-0000000000f1', 'e0000000-0000-4000-8000-0000000000b1',
     'd0000000-0000-4000-8000-000000000002', 130.00, 1000),
    ('e0000000-0000-4000-8000-0000000000f2', 'e0000000-0000-4000-8000-0000000000b2',
     'd0000000-0000-4000-8000-000000000002', 120.00, 1000),
    ('e0000000-0000-4000-8000-0000000000f3', 'e0000000-0000-4000-8000-0000000000b3',
     'd0000000-0000-4000-8000-000000000002', 130.00, 1000);
