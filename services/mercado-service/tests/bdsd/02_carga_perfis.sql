-- Executar uma vez, depois de 01_estrutura.sql.
BEGIN;
INSERT INTO public.perfil (nome, descricao) VALUES
    ('COMPRADOR', 'Empresa que compra produtos'),
    ('FORNECEDOR', 'Empresa que fornece produtos'),
    ('TRANSPORTADORA', 'Empresa que realiza transporte');
COMMIT;
