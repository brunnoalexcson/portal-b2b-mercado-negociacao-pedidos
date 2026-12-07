-- Issue #10 (Pedidos), sem mudar o baseline.
-- O pedido temporário nasce quando a negociação abre, antes de haver comprador, e por isso não
-- cabe em public.pedido (comprador_id obrigatório). Ele fica aqui até o fechamento; no fechamento
-- o serviço grava public.pedido com o mesmo id e apaga a linha daqui, e o pedido_historico
-- começa ali. Negociação cancelada ou expirada também apaga a linha.
-- Fornecedor, produto e preço da oferta vêm de public.fornecimento.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        GRANT REFERENCES ON public.processo_negociacao, public.fornecimento TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    END IF;
END $$;

CREATE TABLE pedidos.pedido_temporario (
    id               UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    negociacao_id    UUID         NOT NULL REFERENCES public.processo_negociacao (id),
    fornecimento_id  UUID         NOT NULL REFERENCES public.fornecimento (id),
    quantidade       INT          NOT NULL CHECK (quantidade > 0),
    status           VARCHAR(20)  NOT NULL DEFAULT 'CRIADO',
    reserva_situacao TEXT         NOT NULL,
    correlation_id   VARCHAR(128) NOT NULL,
    criado_em        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    atualizado_em    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_pedido_temporario_negociacao_fornecimento UNIQUE (negociacao_id, fornecimento_id)
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_pedidos') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON pedidos.pedido_temporario TO svc_pedidos;
    ELSE
        RAISE NOTICE 'svc_pedidos não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
END $$;

COMMIT;
