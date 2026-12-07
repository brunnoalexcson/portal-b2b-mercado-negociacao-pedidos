-- Role e senha exclusivas do ambiente de demonstração (fora do kit).
-- DG-73: as tabelas vêm do serviço `migrar` do compose.demo.yml (`python -m app.banco`): o baseline do BDSD
-- (01_estrutura.sql e 02_carga_perfis.sql de tests/bdsd) e public.mercado (banco/001_mercado.sql), com as
-- permissões que o Mercado usa. Não há mais schema `mercado` nem role `portal_ddl`.
CREATE ROLE svc_mercado LOGIN PASSWORD 'mercado_demo_app';
