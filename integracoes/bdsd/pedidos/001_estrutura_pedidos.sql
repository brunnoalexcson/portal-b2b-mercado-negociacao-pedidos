-- Instalação inicial do schema técnico de Pedidos sobre o baseline
-- DR-BD-002 (BDSD a547975, PostgreSQL 17.6), com o modelo do Alembic 0002.
-- Aplicar uma vez pelo runner BDSD em banco com schema pedidos ausente ou vazio.
-- Em banco já provisionado pelo runner, manter o registro e o hash já aplicados.
-- Uma execução avulsa sobre schema ocupado aborta e preserva os objetos existentes.
-- Para execução avulsa, usar psql --single-transaction -v ON_ERROR_STOP=1 -f.
-- Se portal_ddl existir, o executor precisa poder provisionar o schema e assumir
-- essa role. Se svc_pedidos existir, os privilégios do serviço são concedidos.

DO $instalar_pedidos$
DECLARE
    namespace_pedidos oid;
    dono_pedidos oid;
    role_ddl oid;
    role_original text := pg_catalog.current_setting('role');
    search_path_original text := pg_catalog.current_setting('search_path');
BEGIN
    PERFORM pg_catalog.set_config('search_path', 'pg_catalog, pg_temp', true);
    PERFORM pg_advisory_xact_lock(hashtext('pedidos-migracao'));

    SELECT oid, nspowner INTO namespace_pedidos, dono_pedidos
    FROM pg_namespace
    WHERE nspname = 'pedidos';

    -- Dependências do namespace abrangem tabelas, rotinas, tipos e outros
    -- objetos. Privilégios padrão podem estar configurados em um schema vazio.
    IF EXISTS (
        SELECT 1
        FROM pg_depend
        WHERE refclassid = 'pg_namespace'::regclass
          AND refobjid = namespace_pedidos
          AND classid <> 'pg_default_acl'::regclass
    ) THEN
        RAISE EXCEPTION 'O schema pedidos já contém objetos. Instalação inicial recusada.'
            USING ERRCODE = '55000',
                  HINT = 'Confira o histórico do runner BDSD ou trate a instalação existente com Banco/Infra.';
    END IF;

    SELECT oid INTO role_ddl FROM pg_roles WHERE rolname = 'portal_ddl';

    IF namespace_pedidos IS NULL THEN
        IF role_ddl IS NULL THEN
            CREATE SCHEMA pedidos;
        ELSE
            CREATE SCHEMA pedidos AUTHORIZATION portal_ddl;
        END IF;
    ELSIF role_ddl IS NOT NULL AND dono_pedidos <> role_ddl THEN
        ALTER SCHEMA pedidos OWNER TO portal_ddl;
    END IF;

    IF role_ddl IS NOT NULL THEN
        SET LOCAL ROLE portal_ddl;
    END IF;

    CREATE TABLE pedidos.alembic_version (
        version_num varchar(32) NOT NULL,
        CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
    );

    CREATE TABLE pedidos.produto (
        produto_id varchar(64) PRIMARY KEY,
        nome varchar(255) NOT NULL,
        unidade text NOT NULL CHECK (unidade IN ('KG','TON','UN','CX','L')),
        tipo_transporte text NOT NULL CHECK (tipo_transporte IN ('GRANEL','REFRIGERADO','CARGA_SECA','PERIGOSO')),
        peso_unitario_kg numeric(12,3) CHECK (peso_unitario_kg > 0),
        evento_em timestamptz NOT NULL
    );

    CREATE TABLE pedidos.oferta (
        fornecimento_id varchar(64) PRIMARY KEY,
        fornecedor_id varchar(64) NOT NULL,
        produto_id varchar(64) NOT NULL,
        unidade text NOT NULL,
        origem jsonb NOT NULL
    );

    CREATE TABLE pedidos.negociacao_encerrada (
        negociacao_id varchar(64) PRIMARY KEY,
        status text NOT NULL CHECK (status IN ('ENCERRADO','DESERTO','RECUSADO','EXPIRADO')),
        comprador_id varchar(64),
        alocacoes jsonb NOT NULL,
        recebido_em timestamptz NOT NULL
    );

    CREATE TABLE pedidos.solicitacao_pendente (
        negociacao_id varchar(64) NOT NULL,
        fornecimento_id varchar(64) NOT NULL,
        produto_id varchar(64) NOT NULL,
        payload jsonb NOT NULL,
        event_id uuid NOT NULL,
        correlation_id varchar(128) NOT NULL,
        causa text NOT NULL CHECK (causa IN ('PRODUTO_AUSENTE','OFERTA_AUSENTE','PESO_AUSENTE')),
        recebido_em timestamptz NOT NULL,
        PRIMARY KEY (negociacao_id, fornecimento_id)
    );

    CREATE INDEX solicitacao_pendente_produto ON pedidos.solicitacao_pendente (produto_id, recebido_em);

    CREATE INDEX solicitacao_pendente_oferta ON pedidos.solicitacao_pendente (fornecimento_id, recebido_em);

    CREATE INDEX solicitacao_pendente_fila ON pedidos.solicitacao_pendente (recebido_em);

    CREATE TABLE pedidos.pedido (
        pedido_id uuid PRIMARY KEY,
        negociacao_id varchar(64) NOT NULL,
        fornecimento_id varchar(64) NOT NULL,
        tipo_negociacao text NOT NULL CHECK (tipo_negociacao IN ('LEILAO','VENDA_DIRETA')),
        produto_id varchar(64) NOT NULL,
        fornecedor_id varchar(64) NOT NULL,
        comprador_id varchar(64),
        quantidade numeric(12,2) NOT NULL CHECK (quantidade > 0),
        unidade text NOT NULL,
        preco_unitario_oferta numeric(18,4) NOT NULL CHECK (preco_unitario_oferta >= 0),
        valor_unitario numeric(18,4) NOT NULL CHECK (valor_unitario >= 0),
        valor_total numeric(18,4) NOT NULL CHECK (valor_total >= 0),
        produto_nome varchar(255) NOT NULL,
        tipo_transporte text NOT NULL,
        peso_kg numeric(24,5) NOT NULL CHECK (peso_kg > 0),
        origem jsonb NOT NULL,
        destino jsonb,
        data_entrega_desejada date,
        status text NOT NULL CHECK (status IN ('CRIADO','VENDA_CONCLUIDA','AGUARDANDO_FRETE',
                                               'FRETE_SELECIONADO','ENTREGUE','CANCELADO')),
        reserva_situacao text NOT NULL CHECK (reserva_situacao IN ('PENDENTE','CONFIRMADA','RECUSADA',
                                                                   'ENCERRADA')),
        motivo_cancelamento text,
        solicitacao_frete_vigente_id varchar(64),
        frete jsonb,
        ocorrencia_frete jsonb,
        versao integer NOT NULL CHECK (versao >= 1),
        criado_em timestamptz NOT NULL,
        atualizado_em timestamptz NOT NULL,
        vendido_em timestamptz,
        entregue_em timestamptz,
        correlation_id varchar(128) NOT NULL,
        UNIQUE (negociacao_id, fornecimento_id)
    );

    CREATE INDEX pedido_comprador ON pedidos.pedido (comprador_id, criado_em DESC, pedido_id DESC);

    CREATE INDEX pedido_fornecedor ON pedidos.pedido (fornecedor_id, criado_em DESC, pedido_id DESC);

    CREATE INDEX pedido_recentes ON pedidos.pedido (criado_em DESC, pedido_id DESC);

    CREATE TABLE pedidos.pedido_historico (
        pedido_id uuid NOT NULL REFERENCES pedidos.pedido (pedido_id),
        versao integer NOT NULL,
        status_anterior text,
        status text NOT NULL,
        reserva_situacao text NOT NULL,
        origem text NOT NULL,
        motivo text,
        event_id uuid,
        usuario varchar(128),
        correlation_id varchar(128) NOT NULL,
        ocorrido_em timestamptz NOT NULL,
        PRIMARY KEY (pedido_id, versao)
    );

    CREATE TABLE pedidos.audit_log (
        id bigserial PRIMARY KEY,
        acao text NOT NULL,
        instante timestamptz NOT NULL,
        detalhe jsonb NOT NULL,
        pedido_id varchar(64),
        negociacao_id varchar(64),
        usuario varchar(128),
        empresa varchar(64),
        event_id uuid,
        correlation_id varchar(128)
    );

    CREATE INDEX audit_log_pedido ON pedidos.audit_log (pedido_id, instante);

    CREATE TABLE pedidos.solicitacao_frete (
        solicitacao_frete_id varchar(64) PRIMARY KEY,
        pedido_id uuid NOT NULL REFERENCES pedidos.pedido (pedido_id),
        situacao text NOT NULL CHECK (situacao IN ('VIGENTE','SUBSTITUIDA')),
        indisponivel boolean NOT NULL DEFAULT false,
        motivo_indisponivel text,
        anterior_id varchar(64),
        selecoes jsonb NOT NULL DEFAULT '[]'
    );

    CREATE UNIQUE INDEX solicitacao_frete_vigente ON pedidos.solicitacao_frete (pedido_id)
        WHERE situacao = 'VIGENTE';

    CREATE TABLE pedidos.entrega_pendente (
        pedido_id uuid NOT NULL REFERENCES pedidos.pedido (pedido_id),
        entrega_id varchar(64) NOT NULL,
        transportadora_id varchar(64) NOT NULL,
        entregue_em timestamptz NOT NULL,
        event_id uuid NOT NULL,
        correlation_id varchar(128) NOT NULL,
        recebido_em timestamptz NOT NULL,
        PRIMARY KEY (pedido_id, entrega_id)
    );

    CREATE TABLE pedidos.processed_events (
        source text NOT NULL,
        event_id uuid NOT NULL,
        topico text NOT NULL,
        processado_em timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (source, event_id)
    );

    CREATE TABLE pedidos.idempotency_keys (
        escopo text PRIMARY KEY,
        hash char(64) NOT NULL,
        status integer NOT NULL,
        corpo jsonb NOT NULL,
        expira_em timestamptz NOT NULL
    );

    CREATE TABLE pedidos.outbox (
        event_id uuid PRIMARY KEY,
        topico text NOT NULL,
        chave text NOT NULL,
        envelope jsonb NOT NULL,
        pedido_id uuid NOT NULL,
        versao integer NOT NULL,
        criado_em timestamptz NOT NULL DEFAULT now(),
        tentativas integer NOT NULL DEFAULT 0,
        proximo_envio timestamptz NOT NULL DEFAULT now(),
        confirmado_em timestamptz,
        UNIQUE (pedido_id, versao)
    );

    CREATE INDEX outbox_pendente ON pedidos.outbox (criado_em) WHERE confirmado_em IS NULL;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_pedidos') THEN
        GRANT USAGE ON SCHEMA pedidos TO svc_pedidos;
        IF NOT has_schema_privilege('svc_pedidos', 'pedidos', 'USAGE') THEN
            RAISE EXCEPTION 'O executor não pôde conceder USAGE em pedidos a svc_pedidos.'
                USING ERRCODE = '42501';
        END IF;

        GRANT SELECT, INSERT, UPDATE, DELETE ON
            pedidos.produto,
            pedidos.oferta,
            pedidos.negociacao_encerrada,
            pedidos.solicitacao_pendente,
            pedidos.pedido,
            pedidos.pedido_historico,
            pedidos.audit_log,
            pedidos.solicitacao_frete,
            pedidos.entrega_pendente,
            pedidos.processed_events,
            pedidos.idempotency_keys,
            pedidos.outbox
        TO svc_pedidos;
        GRANT USAGE ON SEQUENCE pedidos.audit_log_id_seq TO svc_pedidos;
        GRANT SELECT ON pedidos.alembic_version TO svc_pedidos;
    END IF;

    INSERT INTO pedidos.alembic_version (version_num) VALUES ('0002');

    IF role_ddl IS NOT NULL THEN
        PERFORM pg_catalog.set_config('role', role_original, true);
    END IF;
    PERFORM pg_catalog.set_config('search_path', search_path_original, true);
END;
$instalar_pedidos$;
