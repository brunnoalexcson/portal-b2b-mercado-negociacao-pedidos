-- Negociação: tabelas que o public não tem, para o serviço conduzir o leilão e a venda direta.
-- Cada negociação continua sendo uma linha em public.processo_negociacao, com o mesmo ID dos eventos.
BEGIN;
SET LOCAL search_path TO public;

-- Dados que public.processo_negociacao não guarda; uma linha por negociação, com o mesmo ID.
CREATE TABLE public.negociacao_detalhe (
    id UUID NOT NULL PRIMARY KEY,
    quantidade_total NUMERIC(12,2),
    incremento_minimo NUMERIC(18,4),
    incremento_minimo_percentual NUMERIC,
    melhor_lance_id UUID,
    total_lances INT NOT NULL DEFAULT 0,
    comprador_id VARCHAR(64),
    fornecimento_id VARCHAR(64),
    fornecedor_id VARCHAR(64),
    quantidade NUMERIC(12,2),
    preco_oferta DECIMAL(18,4),
    preco_atual DECIMAL(18,4),
    vez VARCHAR(10),
    compra_imediata BOOLEAN NOT NULL DEFAULT FALSE,
    expira_em TIMESTAMPTZ,
    reserva_situacao VARCHAR(20),
    pedido_id VARCHAR(64),
    total_propostas INT NOT NULL DEFAULT 0,
    correlation_id VARCHAR(128) NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    encerrado_em TIMESTAMPTZ,
    CONSTRAINT ck_negociacao_detalhe_incremento CHECK (incremento_minimo_percentual >= 0),
    CONSTRAINT ck_negociacao_detalhe_lances CHECK (total_lances >= 0),
    CONSTRAINT ck_negociacao_detalhe_propostas CHECK (total_propostas >= 0),
    CONSTRAINT ck_negociacao_detalhe_vez CHECK (vez IN ('BUYER', 'SUPPLIER')),
    CONSTRAINT ck_negociacao_detalhe_reserva CHECK (reserva_situacao IN ('PENDENTE', 'CONFIRMADA', 'RECUSADA'))
);

-- Oferta de cada fornecedor dentro do lote de um leilão.
CREATE TABLE public.negociacao_oferta_leilao (
    negociacao_id UUID NOT NULL,
    fornecimento_id VARCHAR(64) NOT NULL,
    fornecedor_id VARCHAR(64) NOT NULL,
    quantidade NUMERIC(12,2) NOT NULL,
    preco_unitario DECIMAL(18,4) NOT NULL,
    valor_item DECIMAL(18,4) NOT NULL,
    participacao NUMERIC(6,4) NOT NULL,
    ordem INT NOT NULL,
    situacao VARCHAR(20) NOT NULL,
    pedido_id VARCHAR(64),
    CONSTRAINT pk_negociacao_oferta_leilao PRIMARY KEY (negociacao_id, fornecimento_id),
    CONSTRAINT ck_negociacao_oferta_leilao_ordem CHECK (ordem >= 1),
    CONSTRAINT ck_negociacao_oferta_leilao_situacao CHECK (situacao IN ('PENDENTE', 'CONFIRMADA', 'RECUSADA'))
);

-- Cada lance do leilão; a sequência dá a ordem de chegada dentro da negociação.
CREATE TABLE public.negociacao_lance (
    id UUID NOT NULL PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    comprador_id VARCHAR(64) NOT NULL,
    usuario_id VARCHAR(128) NOT NULL,
    valor DECIMAL(18,4) NOT NULL,
    demanda_id VARCHAR(64),
    sequencia INT NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_negociacao_lance_sequencia UNIQUE (negociacao_id, sequencia),
    CONSTRAINT ck_negociacao_lance_sequencia CHECK (sequencia >= 1)
);

-- Propostas e contrapropostas da venda direta.
CREATE TABLE public.negociacao_proposta (
    id UUID NOT NULL PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    autor VARCHAR(10) NOT NULL,
    empresa_id VARCHAR(64) NOT NULL,
    preco_unitario DECIMAL(18,4) NOT NULL,
    sequencia INT NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_negociacao_proposta_sequencia UNIQUE (negociacao_id, sequencia),
    CONSTRAINT ck_negociacao_proposta_autor CHECK (autor IN ('BUYER', 'SUPPLIER')),
    CONSTRAINT ck_negociacao_proposta_sequencia CHECK (sequencia >= 1)
);

-- Resposta já dada a uma requisição repetida (header Idempotency-Key).
-- corpo é TEXT, e não JSONB, para devolver os mesmos bytes da resposta original.
CREATE TABLE public.negociacao_idempotency_keys (
    escopo TEXT NOT NULL PRIMARY KEY,
    hash_corpo TEXT NOT NULL,
    status INT NOT NULL,
    corpo TEXT NOT NULL,
    location TEXT,
    criado_em TIMESTAMPTZ NOT NULL
);

-- Eventos Kafka já processados
CREATE TABLE public.negociacao_processed_events (
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    topico TEXT NOT NULL,
    processado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pk_negociacao_processed_events PRIMARY KEY (source, event_id)
);

-- Eventos a publicar no Kafka.
CREATE TABLE public.negociacao_outbox (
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

ALTER TABLE public.negociacao_detalhe ADD CONSTRAINT fk_negociacao_detalhe_processo
    FOREIGN KEY (id) REFERENCES public.processo_negociacao (id);
ALTER TABLE public.negociacao_oferta_leilao ADD CONSTRAINT fk_negociacao_oferta_leilao_processo
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id);
ALTER TABLE public.negociacao_lance ADD CONSTRAINT fk_negociacao_lance_processo
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id);
ALTER TABLE public.negociacao_proposta ADD CONSTRAINT fk_negociacao_proposta_processo
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id);

CREATE INDEX idx_negociacao_outbox_pendente ON public.negociacao_outbox (chave, sequencia)
    WHERE confirmado_em IS NULL;

COMMIT;
