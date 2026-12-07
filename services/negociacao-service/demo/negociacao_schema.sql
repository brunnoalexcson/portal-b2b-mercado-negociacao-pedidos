-- Negociação: schema negociacao, com o controle interno do serviço e o que o public não tem
-- como calcular hoje. Complementa a 006_negociacao.sql; nenhuma tabela do public muda.
--
-- No public o serviço grava processo_negociacao, negociacao_detalhe, negociacao_lance e negociacao_proposta e
-- calcula o resto: melhor lance e total de lances (negociacao_lance); preço da oferta, preço atual, vez, total de
-- propostas e fornecedor da venda direta (negociacao_proposta, que começa com a oferta do fornecedor);
-- criado_em e encerrado_em (data_inicio e data_fim); comprador do leilão (lance vencedor).
--
-- Se portal_ddl existir, ele fica dono do schema e das tabelas. Se svc_negociacao existir, recebe USAGE no
-- schema e SELECT, INSERT, UPDATE e DELETE nas tabelas (o expurgo apaga), sem CREATE.
BEGIN;

-- O executor cria o schema; portal_ddl não tem CREATE no banco.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA negociacao AUTHORIZATION portal_ddl;
        -- portal_ddl precisa de REFERENCES para criar as chaves estrangeiras.
        GRANT REFERENCES ON public.processo_negociacao TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA negociacao;
    END IF;
END $$;

-- Uma linha por negociação, com o mesmo id de public.processo_negociacao.
CREATE TABLE negociacao.negociacao (
    id UUID NOT NULL PRIMARY KEY REFERENCES public.processo_negociacao (id),
    -- shortcut: venda direta; o comprador vem da demanda do evento do Mercado, que pode não estar em
    -- public.demanda (nesse caso negociacao_detalhe.demanda_id fica nulo). Sai quando o Mercado usar public.demanda.
    comprador_id VARCHAR(64),
    -- shortcut: venda direta; a oferta do evento do Mercado. Nenhum public.fornecimento aponta para esta
    -- negociação: o Mercado lê public.fornecimento como estoque e não cria uma linha por negociação. Sai quando
    -- o Mercado criar o public.fornecimento de cada negociação.
    fornecimento_id VARCHAR(64),
    -- Situação da reserva do pedido temporário (venda direta).
    reserva_situacao VARCHAR(20),
    -- O Pedidos informa o pedido ao confirmar a reserva, quando ele ainda está em pedidos.pedido_temporario;
    -- public.pedido só existe depois da venda, e o serviço precisa do id antes, para fechar a negociação.
    pedido_id VARCHAR(64),
    correlation_id VARCHAR(128) NOT NULL,
    CONSTRAINT ck_negociacao_reserva CHECK (reserva_situacao IN ('PENDENTE', 'CONFIRMADA', 'RECUSADA'))
);

-- shortcut: itens do lote do leilão, como o Mercado mandou no leilao_iniciado. Pelo mesmo motivo de
-- fornecimento_id acima, não há public.fornecimento ligado ao leilão; sai junto com ele. valor_item não é guardado (quantidade × preço);
-- participacao é, porque é recalculada só sobre os itens confirmados quando as reservas terminam.
CREATE TABLE negociacao.oferta_leilao (
    negociacao_id UUID NOT NULL REFERENCES public.processo_negociacao (id),
    fornecimento_id VARCHAR(64) NOT NULL,
    fornecedor_id VARCHAR(64) NOT NULL,
    quantidade INT NOT NULL,
    preco_unitario DECIMAL(18,4) NOT NULL,
    participacao NUMERIC(6,4) NOT NULL,
    ordem INT NOT NULL,
    situacao VARCHAR(20) NOT NULL,
    pedido_id VARCHAR(64),
    CONSTRAINT pk_oferta_leilao PRIMARY KEY (negociacao_id, fornecimento_id),
    CONSTRAINT ck_oferta_leilao_quantidade CHECK (quantidade > 0),
    CONSTRAINT ck_oferta_leilao_preco CHECK (preco_unitario >= 0),
    CONSTRAINT ck_oferta_leilao_ordem CHECK (ordem >= 1),
    CONSTRAINT ck_oferta_leilao_situacao CHECK (situacao IN ('PENDENTE', 'CONFIRMADA', 'RECUSADA'))
);

-- Resposta já dada a uma requisição repetida (header Idempotency-Key).
-- corpo é TEXT, e não JSONB, para devolver os mesmos bytes da resposta original.
CREATE TABLE negociacao.idempotency_keys (
    escopo TEXT NOT NULL PRIMARY KEY,
    hash_corpo TEXT NOT NULL,
    status INT NOT NULL,
    corpo TEXT NOT NULL,
    location TEXT,
    criado_em TIMESTAMPTZ NOT NULL
);

-- Eventos Kafka já processados (CT-E04).
CREATE TABLE negociacao.processed_events (
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    topico TEXT NOT NULL,
    processado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pk_processed_events PRIMARY KEY (source, event_id)
);

-- Eventos a publicar no Kafka.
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
