-- Issues #7 (Fornecimento) e #12 (Mercado), sem mudar o baseline.
-- public.fornecimento é a oferta dentro de uma negociação (negociacao_id obrigatório, como no
-- modelo): uma linha por oferta em cada negociação, com o preço e a quantidade daquela negociação.
-- O modo, o status e o fim da negociação ficam em public.processo_negociacao; a venda direta
-- aponta para o fornecimento por public.demanda.fornecimento_id.
-- Aqui fica só a oferta antes de qualquer negociação e o vínculo de cada fornecimento com ela.
-- Se portal_ddl existir, ele fica dono do schema e das tabelas.
BEGIN;

-- O executor cria o schema; portal_ddl não tem CREATE no banco.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA IF NOT EXISTS fornecimentos AUTHORIZATION portal_ddl;
        -- portal_ddl precisa de REFERENCES para criar as chaves estrangeiras.
        GRANT REFERENCES ON public.empresa, public.produto, public.fornecimento TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA IF NOT EXISTS fornecimentos;
    END IF;
END $$;

-- Oferta publicada pelo fornecedor (passo 1 do fluxo), antes de entrar em negociação.
-- quantidade = o que ainda não foi vendido; o saldo livre é ela menos os fornecimentos
-- vinculados em negociação aberta.
CREATE TABLE fornecimentos.oferta (
    id             UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    fornecedor_id  UUID          NOT NULL REFERENCES public.empresa (id),
    produto_id     UUID          NOT NULL REFERENCES public.produto (id),
    preco_unitario DECIMAL(18,4) NOT NULL CHECK (preco_unitario >= 0),
    quantidade     INT           NOT NULL CHECK (quantidade >= 0),
    ativo          BOOLEAN       NOT NULL DEFAULT TRUE,
    criado_em      TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);
CREATE INDEX oferta_produto ON fornecimentos.oferta (produto_id) WHERE ativo;

-- De qual oferta veio cada fornecimento: uma oferta pode estar em várias negociações, uma vez
-- em cada. negociacao_id repete o de public.fornecimento só para a unicidade; o gatilho confere.
CREATE TABLE fornecimentos.fornecimento_oferta (
    fornecimento_id UUID PRIMARY KEY REFERENCES public.fornecimento (id),
    oferta_id       UUID NOT NULL REFERENCES fornecimentos.oferta (id),
    negociacao_id   UUID NOT NULL,
    CONSTRAINT uq_fornecimento_oferta_negociacao UNIQUE (oferta_id, negociacao_id)
);

CREATE FUNCTION fornecimentos.conferir_negociacao() RETURNS trigger
LANGUAGE plpgsql AS $f$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.fornecimento
                   WHERE id = NEW.fornecimento_id AND negociacao_id = NEW.negociacao_id) THEN
        RAISE EXCEPTION 'negociacao_id % não é a do fornecimento %', NEW.negociacao_id, NEW.fornecimento_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $f$;

CREATE TRIGGER fornecimento_oferta_negociacao
    BEFORE INSERT OR UPDATE ON fornecimentos.fornecimento_oferta
    FOR EACH ROW EXECUTE FUNCTION fornecimentos.conferir_negociacao();

-- Idempotência do consumidor (CT-E04).
CREATE TABLE fornecimentos.processed_events (
    event_id     VARCHAR(64) PRIMARY KEY,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- svc_fornecimentos: DML no schema, sem CREATE. svc_mercado: lê as ofertas para cruzar com a
-- demanda e grava o vínculo quando coloca uma oferta numa negociação. svc_negociacao e
-- svc_pedidos: leem o vínculo para ir da oferta ao fornecimento de uma negociação.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_fornecimentos') THEN
        GRANT USAGE ON SCHEMA fornecimentos TO svc_fornecimentos;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA fornecimentos TO svc_fornecimentos;
    ELSE
        RAISE NOTICE 'svc_fornecimentos não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_mercado') THEN
        GRANT USAGE ON SCHEMA fornecimentos TO svc_mercado;
        GRANT SELECT ON fornecimentos.oferta TO svc_mercado;
        GRANT SELECT, INSERT ON fornecimentos.fornecimento_oferta TO svc_mercado;
    ELSE
        RAISE NOTICE 'svc_mercado não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_negociacao') THEN
        GRANT USAGE ON SCHEMA fornecimentos TO svc_negociacao;
        GRANT SELECT ON fornecimentos.fornecimento_oferta TO svc_negociacao;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_pedidos') THEN
        GRANT USAGE ON SCHEMA fornecimentos TO svc_pedidos;
        GRANT SELECT ON fornecimentos.fornecimento_oferta TO svc_pedidos;
    END IF;
END $$;

COMMIT;
