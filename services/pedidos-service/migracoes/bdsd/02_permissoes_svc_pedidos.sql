-- Não é do BDSD: espelha, só para svc_pedidos, o database/01_roles_e_permissoes.sql do kit da Infra,
-- que o aws-migrate-rds.sh reaplica depois das migrations (DML em todas as tabelas do public).
GRANT USAGE ON SCHEMA public TO svc_pedidos;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO svc_pedidos;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO svc_pedidos;
