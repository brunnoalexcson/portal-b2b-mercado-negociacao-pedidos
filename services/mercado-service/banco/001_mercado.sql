-- Tabela do Mercado no public do Banco (zzMaverick/BDSD#12, DG-73 da ESP do Mercado).
-- Na AWS, o runner da Infra aplica este arquivo como migrations/001_mercado.sql do BDSD e depois concede
-- SELECT, INSERT, UPDATE e DELETE em todas as tabelas do public às roles svc_*.
-- Fora da AWS (demonstração e Compose do kit), `python -m app.banco` aplica este arquivo se a tabela não existe.
--
-- Uma linha por oferta em cada negociação do Mercado:
--   VENDA_DIRETA: uma linha, com a demanda do comprador;
--   LEILAO_DIRETO: uma linha por oferta do lote; demanda_id fica nulo até o leilão fechar com vencedor.
-- status: FORMACAO (aceite no lote em formação), ABERTO, e no fechamento ENCERRADO, DESERTO, RECUSADO ou EXPIRADO.
BEGIN;

CREATE TABLE public.mercado (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    produto_id UUID NOT NULL,
    fornecimento_id UUID NOT NULL,
    demanda_id UUID,
    modo VARCHAR(20) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'ABERTO',
    quantidade INT NOT NULL,
    preco_unitario DECIMAL(18,4) NOT NULL,
    participacao DECIMAL(18,4),
    duracao_horas INT,
    data_criacao TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_mercado_negociacao_fornecimento UNIQUE (negociacao_id, fornecimento_id),
    CONSTRAINT ck_mercado_quantidade CHECK (quantidade > 0)
);

ALTER TABLE public.mercado ADD CONSTRAINT fk_mercado_produto
    FOREIGN KEY (produto_id) REFERENCES public.produto (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.mercado ADD CONSTRAINT fk_mercado_fornecimento
    FOREIGN KEY (fornecimento_id) REFERENCES public.fornecimento (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.mercado ADD CONSTRAINT fk_mercado_demanda
    FOREIGN KEY (demanda_id) REFERENCES public.demanda (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;

CREATE INDEX idx_mercado_produto ON public.mercado (produto_id);
CREATE INDEX idx_mercado_fornecimento ON public.mercado (fornecimento_id);
CREATE INDEX idx_mercado_demanda ON public.mercado (demanda_id);

COMMIT;
