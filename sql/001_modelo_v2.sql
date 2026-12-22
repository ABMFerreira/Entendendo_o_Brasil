-- 001_modelo_v2.sql — modelo de dados v2 (fase 1: país + 27 UFs; município entra na fase 2 sem mudar o esquema)
-- Substitui o to_sql(if_exists='replace') do consolidar_supabase.py por tabelas com chaves, restrições e índices.
-- Rodar no SQL Editor do Supabase. Pode ser repetido sem erro (create ... if not exists; políticas recriadas).
--
-- ATENÇÃO — nomes: o banco atual já tem as tabelas fato_indicador e dim_indicador (esquema antigo, usadas
-- pelo dashboard em produção). Para não colidir nem quebrar o dashboard, as versões novas nascem como
-- fato_indicador_v2 e dim_indicador_v2. Quando o consolidar_supabase.py e o dashboard novos estiverem
-- prontos, um script de virada (002) renomeia as antigas para *_v1 e tira o sufixo das novas.
-- As demais tabelas (dim_dimensao, dim_territorio, ...) são novas e não colidem com nada.

create table if not exists dim_dimensao (
  id_dimensao text primary key,                 -- economia, saude, educacao, seguranca, saneamento, sustentabilidade
  nome        text not null,
  ordem       smallint not null,
  descricao   text
);

create table if not exists dim_territorio (
  cod_territorio text primary key,              -- 'BR'; UF = código IBGE de 2 dígitos ('12'); município = 7 dígitos (fase 2)
  nivel          text not null check (nivel in ('pais', 'uf', 'municipio')),
  nome           text not null,
  sigla_uf       text,                          -- nulo para o país
  regiao         text,
  cod_pai        text references dim_territorio (cod_territorio)
);

create table if not exists dim_indicador_v2 (
  id_indicador            text primary key,     -- slug estável, ex.: 'pib_per_capita'
  nome                    text not null,
  id_dimensao             text not null references dim_dimensao (id_dimensao),
  papel                   text not null check (papel in ('pontuacao', 'diagnostico', 'contexto')),
  sentido                 smallint check (sentido in (-1, 1)),   -- 1 = maior é melhor; -1 = menor é melhor; nulo = sem juízo
  unidade                 text not null,
  casas_decimais          smallint not null default 1,
  fonte                   text not null,
  periodicidade           text not null,
  ano_inicio              smallint,
  ano_fim                 smallint,
  niveis                  text[] not null default array['uf'],
  regra_agregacao         text not null default 'nao_agregavel'
                          check (regra_agregacao in ('soma', 'razao_somas', 'media_simples', 'nao_agregavel')),
  fator_escala            numeric,              -- ex.: 100000 para taxa por 100 mil habitantes
  descricao               text,
  aviso                   text,                 -- texto exibido no front-end (ex.: homicídios, esgoto)
  comparavel_internacional boolean not null default false
);

create table if not exists fato_indicador_v2 (
  id_indicador    text not null references dim_indicador_v2 (id_indicador),
  cod_territorio  text not null references dim_territorio (cod_territorio),
  ano             smallint not null,
  detalhe         text not null default '',     -- antiga coluna 'dimensao': função de governo, etapa do IDEB, bioma...
  valor           double precision not null,
  numerador       double precision,             -- permite agregar taxas por razão de somas (região, país, grupos de municípios)
  denominador     double precision,
  qualidade       text not null default 'ok' check (qualidade in ('ok', 'estimado', 'aviso')),
  nota_qualidade  text,
  primary key (id_indicador, cod_territorio, ano, detalhe)
);
create index if not exists ix_fato_territorio_ano on fato_indicador_v2 (cod_territorio, ano);

create table if not exists dim_quebra_serie (
  id_indicador text not null references dim_indicador_v2 (id_indicador),
  ano_inicio   smallint not null,               -- primeiro ano do novo regime
  tipo         text not null check (tipo in ('metodologica', 'populacao', 'evento')),
  descricao    text not null,
  primary key (id_indicador, ano_inicio, tipo)
);

create table if not exists fato_score (
  cod_territorio          text not null references dim_territorio (cod_territorio),
  ano                     smallint not null,
  id_dimensao             text not null references dim_dimensao (id_dimensao),
  score                   numeric(5, 1),        -- 0-100, 100 = melhor posição entre os territórios do mesmo nível
  posicao                 smallint,
  n_territorios           smallint,
  n_indicadores           smallint,             -- quantos indicadores de pontuação entraram
  n_indicadores_possiveis smallint,
  metodo_versao           text not null,
  primary key (cod_territorio, ano, id_dimensao, metodo_versao)
);

-- Comparação internacional (página do Brasil)
create table if not exists dim_pais (
  cod_pais text primary key,                    -- ISO-3 (BRA, ARG...) ou código de agregado do Banco Mundial (WLD, LCN...)
  nome     text not null,
  tipo     text not null check (tipo in ('pais', 'agregado')),
  grupo    text                                 -- 'referencia', 'america_latina', 'brics', 'ocde'...
);

create table if not exists dim_indicador_internacional (
  id_ind_intl            text primary key,
  fonte                  text not null,         -- 'Banco Mundial (WDI)', 'OCDE'...
  codigo_fonte           text not null,         -- código da série na fonte
  nome                   text not null,
  unidade                text not null,
  sentido                smallint check (sentido in (-1, 1)),
  id_indicador_br        text references dim_indicador_v2 (id_indicador),
  nota_comparabilidade   text                   -- por que o valor do Brasil aqui difere do oficial nacional
);

create table if not exists fato_comparacao_internacional (
  id_ind_intl text not null references dim_indicador_internacional (id_ind_intl),
  cod_pais    text not null references dim_pais (cod_pais),
  ano         smallint not null,
  valor       double precision not null,
  primary key (id_ind_intl, cod_pais, ano)
);

-- Deflator para valores monetários (despesas) em reais constantes
create table if not exists dim_deflator_ipca (
  ano          smallint primary key,
  indice_medio numeric not null,                -- média anual do número-índice do IPCA
  ano_base     smallint not null
);

-- Governadores: mandato eleito (dim_governador já existe) + exercício real nos casos com sucessão verificada
create table if not exists dim_exercicio_governador (
  ano_eleicao   smallint not null,
  sigla_uf      text not null,
  nome          text not null,
  tipo_exercicio text not null,
  inicio_real   date not null,
  fim_real      date not null,
  confianca     text not null check (confianca in ('alta', 'media', 'baixa')),
  observacao    text,
  fonte         text,
  primary key (ano_eleicao, sigla_uf, inicio_real)
);

-- Leitura pública (necessário quando o front-end passar a usar a API do Supabase com a chave anônima)
alter table dim_dimensao                    enable row level security;
alter table dim_territorio                  enable row level security;
alter table dim_indicador_v2                   enable row level security;
alter table fato_indicador_v2                  enable row level security;
alter table dim_quebra_serie                enable row level security;
alter table fato_score                      enable row level security;
alter table dim_pais                        enable row level security;
alter table dim_indicador_internacional     enable row level security;
alter table fato_comparacao_internacional   enable row level security;
alter table dim_deflator_ipca               enable row level security;
alter table dim_exercicio_governador        enable row level security;

drop policy if exists leitura_publica on dim_dimensao;
create policy leitura_publica on dim_dimensao for select using (true);
drop policy if exists leitura_publica on dim_territorio;
create policy leitura_publica on dim_territorio for select using (true);
drop policy if exists leitura_publica on dim_indicador_v2;
create policy leitura_publica on dim_indicador_v2 for select using (true);
drop policy if exists leitura_publica on fato_indicador_v2;
create policy leitura_publica on fato_indicador_v2 for select using (true);
drop policy if exists leitura_publica on dim_quebra_serie;
create policy leitura_publica on dim_quebra_serie for select using (true);
drop policy if exists leitura_publica on fato_score;
create policy leitura_publica on fato_score for select using (true);
drop policy if exists leitura_publica on dim_pais;
create policy leitura_publica on dim_pais for select using (true);
drop policy if exists leitura_publica on dim_indicador_internacional;
create policy leitura_publica on dim_indicador_internacional for select using (true);
drop policy if exists leitura_publica on fato_comparacao_internacional;
create policy leitura_publica on fato_comparacao_internacional for select using (true);
drop policy if exists leitura_publica on dim_deflator_ipca;
create policy leitura_publica on dim_deflator_ipca for select using (true);
drop policy if exists leitura_publica on dim_exercicio_governador;
create policy leitura_publica on dim_exercicio_governador for select using (true);
