-- Pedidos: schema pedidos só com o controle interno do serviço.
-- Os dados de negócio ficam no public: pedido, produto, fornecimento, processo_negociacao,
-- endereco e solicitacao_frete. O status atual do pedido fica em public.pedido.status;
-- o histórico guarda as transições e a situação da reserva.
-- Uma execução sobre schema pedidos já ocupado aborta e preserva os objetos existentes.
-- Se portal_ddl existir, ele fica dono do schema e das tabelas.
-- Se svc_pedidos existir, recebe os privilégios do serviço.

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

    IF EXISTS (
        SELECT 1
        FROM pg_depend
        WHERE refclassid = 'pg_namespace'::regclass
          AND refobjid = namespace_pedidos
          AND classid <> 'pg_default_acl'::regclass
    ) THEN
        RAISE EXCEPTION 'O schema pedidos já contém objetos. Instalação inicial recusada.'
            USING ERRCODE = '55000';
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

    -- portal_ddl precisa de REFERENCES para criar a chave estrangeira do histórico.
    IF role_ddl IS NOT NULL THEN
        GRANT REFERENCES ON public.pedido TO portal_ddl;
        SET LOCAL ROLE portal_ddl;
    END IF;

    -- Transições do pedido do public; o registro mais recente traz a situação da reserva.
    CREATE TABLE pedidos.pedido_historico (
        pedido_id uuid NOT NULL REFERENCES public.pedido (id),
        versao integer NOT NULL CHECK (versao >= 1),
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

    -- Histórico e auditoria não são alterados nem apagados pelo serviço.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_pedidos') THEN
        GRANT USAGE ON SCHEMA pedidos TO svc_pedidos;
        IF NOT has_schema_privilege('svc_pedidos', 'pedidos', 'USAGE') THEN
            RAISE EXCEPTION 'O executor não pôde conceder USAGE em pedidos a svc_pedidos.'
                USING ERRCODE = '42501';
        END IF;

        GRANT SELECT, INSERT ON pedidos.pedido_historico, pedidos.audit_log TO svc_pedidos;
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            pedidos.processed_events,
            pedidos.idempotency_keys,
            pedidos.outbox
        TO svc_pedidos;
        GRANT USAGE ON SEQUENCE pedidos.audit_log_id_seq TO svc_pedidos;
    END IF;

    IF role_ddl IS NOT NULL THEN
        PERFORM pg_catalog.set_config('role', role_original, true);
    END IF;
    PERFORM pg_catalog.set_config('search_path', search_path_original, true);
END;
$instalar_pedidos$;
