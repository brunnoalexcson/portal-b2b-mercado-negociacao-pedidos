-- Schema negociacao: controle interno do serviço e o que o public não tem. Complementa a 006_negociacao.sql.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA negociacao AUTHORIZATION portal_ddl;
        GRANT REFERENCES ON public.processo_negociacao, public.fornecimento TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA negociacao;
    END IF;
END $$;

CREATE TABLE negociacao.negociacao (
    id UUID NOT NULL PRIMARY KEY REFERENCES public.processo_negociacao (id),
    -- venda direta: a demanda do Mercado pode não estar em public.demanda
    comprador_id VARCHAR(64),
    -- id da oferta no Mercado (fornecimentoId dos eventos)
    oferta_id VARCHAR(64),
    reserva_situacao VARCHAR(20),
    -- pedido temporário (pedidos.pedido_temporario); public.pedido só existe depois da venda
    pedido_id VARCHAR(64),
    correlation_id VARCHAR(128) NOT NULL,
    CONSTRAINT ck_negociacao_reserva CHECK (reserva_situacao IN ('PENDENTE', 'CONFIRMADA', 'RECUSADA'))
);

-- Item do lote do leilão; fornecedor, preço e quantidade ficam no public.fornecimento.
CREATE TABLE negociacao.oferta_leilao (
    fornecimento_id UUID NOT NULL PRIMARY KEY REFERENCES public.fornecimento (id),
    oferta_id VARCHAR(64) NOT NULL,
    participacao NUMERIC(6,4) NOT NULL,
    ordem INT NOT NULL,
    situacao VARCHAR(20) NOT NULL,
    pedido_id VARCHAR(64),
    CONSTRAINT ck_oferta_leilao_ordem CHECK (ordem >= 1),
    CONSTRAINT ck_oferta_leilao_situacao CHECK (situacao IN ('PENDENTE', 'CONFIRMADA', 'RECUSADA'))
);

-- corpo TEXT para devolver os mesmos bytes da resposta original
CREATE TABLE negociacao.idempotency_keys (
    escopo TEXT NOT NULL PRIMARY KEY,
    hash_corpo TEXT NOT NULL,
    status INT NOT NULL,
    corpo TEXT NOT NULL,
    location TEXT,
    criado_em TIMESTAMPTZ NOT NULL
);

CREATE TABLE negociacao.processed_events (
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    topico TEXT NOT NULL,
    processado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pk_processed_events PRIMARY KEY (source, event_id)
);

CREATE TABLE negociacao.outbox (
    event_id UUID NOT NULL PRIMARY KEY,
    sequencia BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    topico TEXT NOT NULL,
    chave TEXT NOT NULL,
    envelope JSONB NOT NULL,
    tentativas INT NOT NULL DEFAULT 0,
    proximo_envio TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    confirmado_em TIMESTAMPTZ,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    traceparent VARCHAR(128)
);

CREATE INDEX idx_outbox_pendente ON negociacao.outbox (chave, sequencia) WHERE confirmado_em IS NULL;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_negociacao') THEN
        GRANT USAGE ON SCHEMA negociacao TO svc_negociacao;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA negociacao TO svc_negociacao;
    ELSE
        RAISE NOTICE 'svc_negociacao não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
END $$;

COMMIT;
