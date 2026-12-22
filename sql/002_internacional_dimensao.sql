-- 002_internacional_dimensao.sql
-- Acrescenta a dimensão temática às séries internacionais (várias séries novas, como o gasto público em saúde,
-- não têm contraparte brasileira em id_indicador_br). Pode ser rodado mais de uma vez.
alter table dim_indicador_internacional
  add column if not exists id_dimensao text references dim_dimensao (id_dimensao);
