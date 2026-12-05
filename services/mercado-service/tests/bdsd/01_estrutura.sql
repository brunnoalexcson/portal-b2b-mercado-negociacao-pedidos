-- Contrato DR-BD-002, versão 1.0. PostgreSQL 17.6.
-- Instalação única em base nova; executar com ON_ERROR_STOP=1.
BEGIN;
SET LOCAL search_path TO public;

CREATE TABLE public.perfil (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    nome VARCHAR(50) NOT NULL UNIQUE,
    descricao VARCHAR(255),
    ativo BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE public.empresa (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    razao_social VARCHAR(150) NOT NULL,
    nome_fantasia VARCHAR(150),
    cnpj VARCHAR(14) NOT NULL UNIQUE,
    email VARCHAR(150) NOT NULL UNIQUE,
    telefone VARCHAR(20),
    senha_hash VARCHAR(255) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'ATIVA',
    data_cadastro TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE public.empresa_perfil (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    empresa_id UUID NOT NULL,
    perfil_id UUID NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_empresa_perfil UNIQUE (empresa_id, perfil_id)
);

CREATE TABLE public.endereco (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    empresa_id UUID NOT NULL,
    tipo VARCHAR(30),
    logradouro VARCHAR(150),
    numero VARCHAR(20),
    bairro VARCHAR(100),
    cidade VARCHAR(100),
    estado VARCHAR(2),
    cep VARCHAR(8),
    latitude DECIMAL(10,8),
    longitude DECIMAL(11,8),
    principal BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE public.categoria_produto (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    nome VARCHAR(100) NOT NULL,
    descricao VARCHAR(255),
    ativa BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE public.produto (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    categoria_id UUID NOT NULL,
    nome VARCHAR(150) NOT NULL,
    descricao VARCHAR(255),
    unidade_medida VARCHAR(30),
    tipo_transporte_necessario VARCHAR(50),
    ativo BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE public.processo_negociacao (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    produto_id UUID NOT NULL,
    modo VARCHAR(20),
    status VARCHAR(20) NOT NULL DEFAULT 'ABERTO',
    data_inicio TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    data_fim TIMESTAMPTZ,
    valor_reserva DECIMAL(18,4)
);

CREATE TABLE public.fornecimento (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    fornecedor_id UUID NOT NULL,
    produto_id UUID NOT NULL,
    preco_unitario DECIMAL(18,4) NOT NULL,
    quantidade_disponivel INT NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_fornecimento_preco CHECK (preco_unitario >= 0),
    CONSTRAINT ck_fornecimento_quantidade CHECK (quantidade_disponivel >= 0)
);

CREATE TABLE public.demanda (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    comprador_id UUID NOT NULL,
    produto_id UUID NOT NULL,
    quantidade_desejada INT NOT NULL,
    tipo_demanda VARCHAR(20),
    preco_maximo DECIMAL(18,4),
    frequencia VARCHAR(20),
    data_limite DATE,
    fornecedor_id UUID,
    preco_final DECIMAL(18,4),
    valor_total DECIMAL(18,4),
    frete_selecionado_id UUID,
    valor_frete DECIMAL(18,4),
    status_frete VARCHAR(20),
    solicitacao_frete_id UUID,
    fornecimento_id UUID,
    status VARCHAR(20),
    data_criacao TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_demanda_quantidade CHECK (quantidade_desejada > 0)
);

CREATE TABLE public.pedido (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    negociacao_id UUID NOT NULL,
    comprador_id UUID NOT NULL,
    fornecedor_id UUID NOT NULL,
    produto_id UUID NOT NULL,
    quantidade INT NOT NULL,
    valor_unitario DECIMAL(18,4) NOT NULL,
    valor_total DECIMAL(18,4) NOT NULL,
    valor_comissao DECIMAL(18,4),
    endereco_destino_id UUID,
    status VARCHAR(20),
    data_criacao TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_pedido_quantidade CHECK (quantidade > 0)
);

CREATE TABLE public.transportadora (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    empresa_id UUID NOT NULL UNIQUE,
    modal_transporte VARCHAR(30),
    raio_atendimento INT,
    cnh_antt VARCHAR(30),
    avaliacao_media DECIMAL(3,2),
    ativa BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE public.solicitacao_frete (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    pedido_id UUID NOT NULL,
    origem_id UUID NOT NULL,
    destino_id UUID NOT NULL,
    status VARCHAR(20),
    data_solicitacao TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    data_limite TIMESTAMPTZ,
    observacoes VARCHAR(255)
);

CREATE TABLE public.cotacao_frete (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    solicitacao_frete_id UUID NOT NULL,
    transportadora_id UUID NOT NULL,
    valor_frete DECIMAL(18,4) NOT NULL,
    prazo_entrega_dias INT,
    status VARCHAR(20),
    data_cotacao TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    observacoes VARCHAR(255)
);
ALTER TABLE public.empresa_perfil ADD CONSTRAINT fk_empresa_perfil_empresa
    FOREIGN KEY (empresa_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.empresa_perfil ADD CONSTRAINT fk_empresa_perfil_perfil
    FOREIGN KEY (perfil_id) REFERENCES public.perfil (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.endereco ADD CONSTRAINT fk_endereco_empresa
    FOREIGN KEY (empresa_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.produto ADD CONSTRAINT fk_produto_categoria
    FOREIGN KEY (categoria_id) REFERENCES public.categoria_produto (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.processo_negociacao ADD CONSTRAINT fk_negociacao_produto
    FOREIGN KEY (produto_id) REFERENCES public.produto (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.fornecimento ADD CONSTRAINT fk_fornecimento_negociacao
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.fornecimento ADD CONSTRAINT fk_fornecimento_fornecedor
    FOREIGN KEY (fornecedor_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.fornecimento ADD CONSTRAINT fk_fornecimento_produto
    FOREIGN KEY (produto_id) REFERENCES public.produto (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.demanda ADD CONSTRAINT fk_demanda_comprador
    FOREIGN KEY (comprador_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.demanda ADD CONSTRAINT fk_demanda_produto
    FOREIGN KEY (produto_id) REFERENCES public.produto (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.demanda ADD CONSTRAINT fk_demanda_fornecedor
    FOREIGN KEY (fornecedor_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.demanda ADD CONSTRAINT fk_demanda_fornecimento
    FOREIGN KEY (fornecimento_id) REFERENCES public.fornecimento (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.pedido ADD CONSTRAINT fk_pedido_negociacao
    FOREIGN KEY (negociacao_id) REFERENCES public.processo_negociacao (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.pedido ADD CONSTRAINT fk_pedido_comprador
    FOREIGN KEY (comprador_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.pedido ADD CONSTRAINT fk_pedido_fornecedor
    FOREIGN KEY (fornecedor_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.pedido ADD CONSTRAINT fk_pedido_produto
    FOREIGN KEY (produto_id) REFERENCES public.produto (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.pedido ADD CONSTRAINT fk_pedido_endereco
    FOREIGN KEY (endereco_destino_id) REFERENCES public.endereco (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.transportadora ADD CONSTRAINT fk_transportadora_empresa
    FOREIGN KEY (empresa_id) REFERENCES public.empresa (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.solicitacao_frete ADD CONSTRAINT fk_solicitacao_pedido
    FOREIGN KEY (pedido_id) REFERENCES public.pedido (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.solicitacao_frete ADD CONSTRAINT fk_solicitacao_origem
    FOREIGN KEY (origem_id) REFERENCES public.endereco (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.solicitacao_frete ADD CONSTRAINT fk_solicitacao_destino
    FOREIGN KEY (destino_id) REFERENCES public.endereco (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.cotacao_frete ADD CONSTRAINT fk_cotacao_solicitacao
    FOREIGN KEY (solicitacao_frete_id) REFERENCES public.solicitacao_frete (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.cotacao_frete ADD CONSTRAINT fk_cotacao_transportadora
    FOREIGN KEY (transportadora_id) REFERENCES public.transportadora (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.demanda ADD CONSTRAINT fk_demanda_solicitacao_frete
    FOREIGN KEY (solicitacao_frete_id) REFERENCES public.solicitacao_frete (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
ALTER TABLE public.demanda ADD CONSTRAINT fk_demanda_frete_selecionado
    FOREIGN KEY (frete_selecionado_id) REFERENCES public.cotacao_frete (id)
    ON UPDATE NO ACTION ON DELETE NO ACTION NOT DEFERRABLE;
CREATE INDEX idx_empresa_perfil_empresa ON public.empresa_perfil (empresa_id);
CREATE INDEX idx_empresa_perfil_perfil ON public.empresa_perfil (perfil_id);
CREATE INDEX idx_endereco_empresa ON public.endereco (empresa_id);
CREATE INDEX idx_produto_categoria ON public.produto (categoria_id);
CREATE INDEX idx_negociacao_produto ON public.processo_negociacao (produto_id);
CREATE INDEX idx_fornecimento_negociacao ON public.fornecimento (negociacao_id);
CREATE INDEX idx_fornecimento_fornecedor ON public.fornecimento (fornecedor_id);
CREATE INDEX idx_fornecimento_produto ON public.fornecimento (produto_id);
CREATE INDEX idx_demanda_comprador ON public.demanda (comprador_id);
CREATE INDEX idx_demanda_produto ON public.demanda (produto_id);
CREATE INDEX idx_demanda_fornecedor ON public.demanda (fornecedor_id);
CREATE INDEX idx_demanda_fornecimento ON public.demanda (fornecimento_id);
CREATE INDEX idx_pedido_negociacao ON public.pedido (negociacao_id);
CREATE INDEX idx_pedido_comprador ON public.pedido (comprador_id);
CREATE INDEX idx_pedido_fornecedor ON public.pedido (fornecedor_id);
CREATE INDEX idx_pedido_produto ON public.pedido (produto_id);
CREATE INDEX idx_solicitacao_pedido ON public.solicitacao_frete (pedido_id);
CREATE INDEX idx_cotacao_solicitacao ON public.cotacao_frete (solicitacao_frete_id);
CREATE INDEX idx_cotacao_transportadora ON public.cotacao_frete (transportadora_id);
COMMIT;
