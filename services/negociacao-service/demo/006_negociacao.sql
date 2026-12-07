-- Negociação (issue #13): só o que o public ainda não tem.
-- O que já existe ou se calcula fica de fora; controle interno fica no schema do serviço.
BEGIN;
SET LOCAL search_path TO public;

-- Regras da negociação que processo_negociacao não guarda; 1:1 com processo_negociacao.
CREATE TABLE public.negociacao_detalhe (
    id UUID NOT NULL PRIMARY KEY,
    demanda_id UUID,
    quantidade_total INT,
    incremento_minimo DECIMAL(18,4),
    incremento_minimo_percentual DECIMAL(7,4),
    compra_imediata BOOLEAN NOT NULL DEFAULT FALSE,
    expira_em TIMESTAMPTZ,
    CONSTRAINT ck_negociacao_detalhe_quantidade CHECK (quantidade_total > 0),
    CONSTRAINT ck_negociacao_detalhe_incremento CHECK (incremento_minimo >= 0),
    CONSTRAINT ck_negociacao_detalhe_incremento_pct CHECK (incremento_minimo_percentual >= 0)
);

-- Lances do leilão, em ordem de chegada.
CREATE TABLE public.negociacao_lance (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    comprador_id UUID NOT NULL,
    usuario_id VARCHAR(128) NOT NULL,
    demanda_id UUID,
    valor DECIMAL(18,4) NOT NULL,
    sequencia INT NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_negociacao_lance_sequencia UNIQUE (negociacao_id, sequencia),
    CONSTRAINT ck_negociacao_lance_valor CHECK (valor > 0),
    CONSTRAINT ck_negociacao_lance_sequencia CHECK (sequencia >= 1)
);

-- Propostas e contrapropostas da venda direta.
CREATE TABLE public.negociacao_proposta (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    autor VARCHAR(10) NOT NULL,
    empresa_id UUID NOT NULL,
    preco_unitario DECIMAL(18,4) NOT NULL,
    sequencia INT NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_negociacao_proposta_sequencia UNIQUE (negociacao_id, sequencia),
    CONSTRAINT ck_negociacao_proposta_autor CHECK (autor IN ('BUYER', 'SUPPLIER')),
    CONSTRAINT ck_negociacao_proposta_preco CHECK (preco_unitario >= 0),
    CONSTRAINT ck_negociacao_proposta_sequencia CHECK (sequencia >= 1)
);

ALTER TABLE public.negociacao_detalhe ADD CONSTRAINT fk_negociacao_detalhe_processo
    FOREIGN KEY (id) REFERENCES public.processo_negociacao (id);
ALTER TABLE public.negociacao_detalhe ADD CONSTRAINT fk_negociacao_detalhe_demanda
    FOREIGN KEY (demanda_id) REFERENCES public.demanda (id);
ALTER TABLE public.negociacao_lance ADD CONSTRAINT fk_negociacao_lance_processo
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id);
ALTER TABLE public.negociacao_lance ADD CONSTRAINT fk_negociacao_lance_comprador
    FOREIGN KEY (comprador_id) REFERENCES public.empresa (id);
ALTER TABLE public.negociacao_lance ADD CONSTRAINT fk_negociacao_lance_demanda
    FOREIGN KEY (demanda_id) REFERENCES public.demanda (id);
ALTER TABLE public.negociacao_proposta ADD CONSTRAINT fk_negociacao_proposta_processo
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id);
ALTER TABLE public.negociacao_proposta ADD CONSTRAINT fk_negociacao_proposta_empresa
    FOREIGN KEY (empresa_id) REFERENCES public.empresa (id);

CREATE INDEX idx_negociacao_detalhe_demanda ON public.negociacao_detalhe (demanda_id);
CREATE INDEX idx_negociacao_lance_comprador ON public.negociacao_lance (comprador_id);
CREATE INDEX idx_negociacao_proposta_empresa ON public.negociacao_proposta (empresa_id);

-- Acesso do serviço, só se a role existir. Na AWS o kit da Infra reaplica a cada migração
-- SELECT, INSERT, UPDATE e DELETE de todos os svc_* nas tabelas do public.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_negociacao') THEN
        GRANT SELECT, INSERT, UPDATE ON public.processo_negociacao,
            public.negociacao_detalhe, public.negociacao_lance, public.negociacao_proposta
            TO svc_negociacao;
    END IF;
END;
$$;

COMMIT;
