-- Cadastros que, no portal, vêm de Usuários e Mercado (empresas, endereços e produto).
-- A negociação e as ofertas de cada rodada são criadas por tests/demo_eventos.py.
INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) VALUES
  ('b2000000-0000-4000-8000-000000000002', 'Comprador Demo', '00000000000102', 'comprador@demo.test', 'demo'),
  ('c3000000-0000-4000-8000-000000000003', 'Outra Empresa Demo', '00000000000103', 'outra@demo.test', 'demo'),
  ('a1000000-0000-4000-8000-000000000001', 'Fornecedor Rio Verde', '00000000000201', 'f1@demo.test', 'demo'),
  ('a1000000-0000-4000-8000-000000000002', 'Fornecedor Jataí', '00000000000202', 'f2@demo.test', 'demo'),
  ('a1000000-0000-4000-8000-000000000003', 'Fornecedor Mineiros', '00000000000203', 'f3@demo.test', 'demo');

INSERT INTO public.endereco (empresa_id, tipo, cidade, estado, principal) VALUES
  ('b2000000-0000-4000-8000-000000000002', 'ENTREGA', 'Anápolis', 'GO', true),
  ('a1000000-0000-4000-8000-000000000001', 'COMERCIAL', 'Rio Verde', 'GO', true),
  ('a1000000-0000-4000-8000-000000000002', 'COMERCIAL', 'Jataí', 'GO', true),
  ('a1000000-0000-4000-8000-000000000003', 'COMERCIAL', 'Mineiros', 'GO', true);

INSERT INTO public.categoria_produto (id, nome) VALUES ('36000000-0000-4000-8000-000000000001', 'Grãos');
INSERT INTO public.produto (id, categoria_id, nome, unidade_medida, tipo_transporte_necessario) VALUES
  ('35000000-0000-4000-8000-000000000001', '36000000-0000-4000-8000-000000000001', 'Milho em grão', 'TON', 'GRANEL');
