-- Roles e senhas exclusivas do ambiente de demonstração (na AWS, quem cria é o kit da Infra).
CREATE ROLE portal_ddl LOGIN PASSWORD 'pedidos_demo_ddl';
CREATE ROLE svc_pedidos LOGIN PASSWORD 'pedidos_demo_app';

-- RNF-05: schema vizinho sem permissão para svc_pedidos.
CREATE SCHEMA vizinho;
CREATE TABLE vizinho.registro (id int);
