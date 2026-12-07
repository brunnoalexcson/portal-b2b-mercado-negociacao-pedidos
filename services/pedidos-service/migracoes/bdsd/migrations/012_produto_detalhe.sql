-- Issue #10 - Peso do produto (produtos-service; lido por pedidos-service e logistica-service)
-- public.produto não tem peso, e as tabelas do modelo do professor não mudam. O peso unitário fica
-- numa tabela de detalhe com o mesmo id do produto. Produto sem peso informado não tem linha aqui
-- (o peso é opcional na API do produtos-service, RN-08). A linha sai junto com o produto.
-- A 011 fica com o schema mercado (PR #19).
-- Se portal_ddl existir, ele fica dono do schema e da tabela.
BEGIN;

-- O executor cria o schema; portal_ddl não tem CREATE no banco.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA IF NOT EXISTS produtos AUTHORIZATION portal_ddl;
        -- portal_ddl precisa de REFERENCES para criar a chave estrangeira.
        GRANT REFERENCES ON public.produto TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA IF NOT EXISTS produtos;
    END IF;
END $$;

-- Mesma escala da API do produtos-service: maior que 0, até 999999999.999, três casas.
CREATE TABLE produtos.produto_detalhe (
    produto_id       UUID          PRIMARY KEY REFERENCES public.produto (id) ON DELETE CASCADE,
    peso_unitario_kg NUMERIC(12,3) NOT NULL CHECK (peso_unitario_kg > 0)
);

-- svc_produtos grava; svc_pedidos e svc_logistica leem para calcular o peso da carga.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_produtos') THEN
        GRANT USAGE ON SCHEMA produtos TO svc_produtos;
        GRANT SELECT, INSERT, UPDATE, DELETE ON produtos.produto_detalhe TO svc_produtos;
    ELSE
        RAISE NOTICE 'svc_produtos não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_pedidos') THEN
        GRANT USAGE ON SCHEMA produtos TO svc_pedidos;
        GRANT SELECT ON produtos.produto_detalhe TO svc_pedidos;
    ELSE
        RAISE NOTICE 'svc_pedidos não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_logistica') THEN
        GRANT USAGE ON SCHEMA produtos TO svc_logistica;
        GRANT SELECT ON produtos.produto_detalhe TO svc_logistica;
    ELSE
        RAISE NOTICE 'svc_logistica não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
END $$;

RESET ROLE;
COMMIT;
