# Modelo de dados v2 — proposta (passo 2)

Base: esquema atual do repositório (`consolidar_supabase.py`, `dashboard/db.py`) e o inventário de séries de 2026-11-24. O DDL está em `sql/001_modelo_v2.sql` (sintaxe validada com um parser de Postgres; ainda não rodado no Supabase).

## O que muda e por quê

| Hoje | Problema | v2 |
|---|---|---|
| Coluna `dimensao` na `fato_indicador` = detalhe (função de governo, etapa do IDEB) | Colide com as 6 dimensões temáticas; 32 usos no dashboard | Renomear para `detalhe`; `dimensao` passa a ser só o tema |
| `fato_indicador(ano, sigla_uf, ...)` | Só serve para UF | `cod_territorio` + `dim_territorio` (país, UF, município); a fase 2 entra sem mudar o esquema |
| `to_sql(if_exists='replace')` | Sem chaves, sem restrições, sem índices; apaga e recria a cada carga | DDL explícito, chaves primárias e estrangeiras, índice por território e ano |
| `dim_indicador` só com nome, unidade, fonte | Não sabe a dimensão, o sentido (maior é melhor?) nem o papel | Colunas `id_dimensao`, `papel`, `sentido`, `regra_agregacao`, `aviso`, `ano_inicio`/`ano_fim` |
| Ids `5a_taxa_desocupacao`, `10b_saneamento_esgoto` | Numeração do MVP, frágil | Slugs estáveis (`desocupacao`, `saneamento_esgoto`); tabela de correspondência antigo→novo na migração |
| Média regional e "Brasil (média)" = média simples das UFs (`expandir_com_agregados`) | Média de taxas sem ponderar não é a taxa da região | Guardar `numerador` e `denominador` e agregar por razão de somas (o mesmo princípio do SNIS) |
| Sem marca de quebra de série nem de qualidade | A ressalva do inventário não chega ao usuário | `dim_quebra_serie` e `qualidade` + `nota_qualidade` por linha |
| Despesas só em valores nominais | Séries de 13 anos não são comparáveis | `dim_deflator_ipca` (IPCA anual) e indicador de despesa per capita em reais constantes |
| `consolidar_supabase.py` descreve a desocupação como tabela 6396 | Desatualizado (agora 4099) | Catálogo reescrito a partir do inventário |

## As 6 dimensões e os indicadores

`papel`: **pontuação** entra na nota da dimensão; **diagnóstico** aparece ao filtrar a dimensão; **contexto** só informa.

| Dimensão | Pontuação (sentido) | Diagnóstico / contexto | Série obtida |
|---|---|---|---|
| Economia | PIB per capita (+), Gini (−), desocupação (−), emprego formal por mil hab. (+) | Despesa por função (contexto), IDHM renda | PIB 2002-23; Gini e desocupação 2012-25; RAIS 2004-23 |
| Saúde | Mortalidade infantil (−), razão de mortalidade materna em 3 anos (−), % de nascidos de mães com menos de 20 anos (−), % com 7 ou mais consultas de pré-natal (+; depende de achar a coluna no SINASC) | % de cesáreas, % de prematuros, % de baixo peso, IDHM longevidade; esperança de vida (aguarda tabela do IBGE) | infantil 2002-23; demais SIM/SINASC 2004-23 |
| Educação | IDEB rede estadual (+; 3 etapas), analfabetismo de 15 anos ou mais (−; PNAD Contínua, só 2016-25) | Aprovação por etapa (já vem no ETL do IDEB), IDHM educação | IDEB 2005-23 bienal; analfabetismo 2016-25 |
| Segurança | Taxa de homicídios (−), mortes no trânsito por 100 mil habitantes (−) | Mortes de mulheres por agressão (aproximação de feminicídio, não a tipificação legal), % de intenção indeterminada | 2004-23 |
| Saneamento e urbanismo | Atendimento de água (+), atendimento de esgoto (+) | Perdas na distribuição, tratamento de esgoto (já estão na tabela do SNIS) | 2002-22 |
| Sustentabilidade | Emissões brutas **sem** uso da terra por habitante (−) | Desmatamento da Amazônia (9 UFs), emissões de uso da terra | SEEG 2000-24; PRODES 2004-23 |

**Achado importante (decisão de 2026-11-24: incluir os indicadores extras agora, como passo 1b):** Saúde, Educação e Segurança têm um único indicador de pontuação cada. A nota dessas dimensões seria só o ranking daquele indicador, e o diagnóstico detalhado pedido para a fase 1 não teria o que mostrar. Antes do passo 4 (nota por dimensão) vale decidir se entram 1 ou 2 indicadores novos por dimensão. Candidatos, **todos a verificar** nas fontes antes de prometer (o `diagnostico_indicadores_extras.py` faz essa verificação):
- Saúde: pré-natal com 7 ou mais consultas, mortalidade neonatal, mortalidade materna, gravidez na adolescência (SINASC/SIM, mesma fonte dos homicídios); esperança de vida (IBGE).
- Educação: analfabetismo de 15 anos ou mais (PNAD Contínua), distorção idade-série e abandono (INEP), escolaridade média.
- Segurança: mortes no trânsito, mortes de mulheres por agressão e mortes por intervenção policial (SIM, mesmo ETL dos homicídios).

### Indicadores extras: o que o diagnóstico de 2026-11-25 decidiu

- **Fonte confirmada:** SIM (mortes por causa), SINASC (nascidos vivos, mãe, gestação, peso, parto) e o dataset do INEP com 215 colunas por UF (2006-2024), tudo na Base dos Dados.
- **Descartados:** intervenção policial (o SIM registra 2,3 mil em 2023, bem abaixo dos registros policiais) e mortalidade neonatal (redundante com a infantil do IBGE e depende da data de nascimento, ausente em parte dos registros).
- **Cuidado herdado dos homicídios:** o total de agressões cai 21% de 2018 para 2019 (55,9 mil para 44,0 mil), o mesmo efeito de intenção indeterminada já tratado, então as mortes de mulheres por agressão levam o mesmo aviso.
- **Pré-natal:** a coluna não apareceu no filtro do diagnóstico; o ETL procura e só usa se os valores forem inequívocos.
- **INEP fluxo escolar descartado (2026-11-26):** a tabela `br_inep_indicadores_educacionais.uf` da Base dos Dados traz valores incoerentes (em SP, rede estadual, 2019: aprovação do EM 2,0% e reprovação 40,8%; aprovação e reprovação do EF somam mais de 100%). Abandono, distorção idade-série e aprovação do INEP ficam fora até haver fonte validada (alternativa: planilhas oficiais de Taxas de Rendimento do INEP, ou SAEB).
- **Pré-natal confirmado:** coluna `pre_natal_agr` (faixas; 4 = 7 ou mais consultas): 72,7% em 2019, cobertura de 100%.
- **IBGE resolvido:** analfabetismo = tabela 7113 (UF, 2016-2025); esperança de vida = tabela 7362 (Projeção da População, revisão 2018, UF; estimativa modelada, com aviso no front-end).
- **Antes pendente do IBGE:** o diagnóstico anterior só listou tabelas do Censo (ano único). `diagnostico_ibge_extras.py` procura as tabelas anuais de analfabetismo e esperança de vida.
- **Pandemia:** aprovação e abandono de 2020-2021 entram em `dim_quebra_serie` como evento.

## Nota por dimensão (proposta de método)

1. Para cada indicador de pontuação e cada ano, calcula-se o **percentil entre as 27 UFs**, orientado pelo `sentido` (100 = melhor posição, 0 = pior).
2. A nota da dimensão é a média dos percentis dos indicadores disponíveis no ano; só se calcula com pelo menos metade dos indicadores previstos.
3. Gravam-se `posicao`, `n_indicadores` e `n_indicadores_possiveis`, e a versão do método (`metodo_versao`).
4. A home do estado compara os últimos anos completos. A evolução no tempo é mostrada por indicador, não pela nota agregada, porque o conjunto de indicadores muda antes e depois de 2012.

Por que percentil e não min-max: é robusto a extremos (PIB per capita do DF, emissões de uso da terra) e lê-se direto ("melhor que 70% dos estados"). O custo é que não mede a distância entre estados, só a ordem; a distância aparece no próprio indicador.

## Comparação internacional (página do Brasil)

Séries propostas, da API pública do Banco Mundial (sem credencial). Os códigos abaixo são de memória e o ETL vai validá-los contra os metadados da API antes de gravar:

| Dimensão | Série | Código WB |
|---|---|---|
| Economia | PIB per capita, PPC | NY.GDP.PCAP.PP.KD |
| Economia | Gini | SI.POV.GINI |
| Economia | Desemprego (OIT, modelado) | SL.UEM.TOTL.ZS |
| Saúde | Mortalidade infantil | SP.DYN.IMRT.IN |
| Saúde | Esperança de vida | SP.DYN.LE00.IN |
| Educação | PISA (OCDE) ou a série de aprendizagem do Banco Mundial | a definir |
| Segurança | Homicídios por 100 mil (UNODC) | VC.IHR.PSRC.P5 |
| Saneamento | Água básica e saneamento básico (JMP) | SH.H2O.BASW.ZS, SH.STA.BASS.ZS |
| Sustentabilidade | Emissões de GEE per capita | EN.GHG.ALL.PC.CE.AR5 |

**Regra de comparabilidade:** na comparação, o Brasil e os demais países vêm da **mesma** fonte internacional, e o valor oficial nacional (IBGE, SIM, SNIS) aparece ao lado, com a nota do motivo da diferença (`nota_comparabilidade`). Misturar o valor do IBGE com séries modeladas de outros países engana.

**Países de referência (decisão de 2026-11-24): comparar com agregados.** Exibição padrão: OCDE, União Europeia, América Latina e Caribe, BRICS, renda média-alta e Mundo. Os países individuais ficam na base (`dim_pais.tipo = 'pais'`) e a página oferece um seletor opcional para acrescentar um (Argentina, Chile, México, Estados Unidos, Espanha, Portugal...), o que custa pouco e responde à pergunta "e o Chile?".

Cuidados com os agregados:
- O Banco Mundial publica OCDE (OED), União Europeia (EUU), América Latina e Caribe (LCN), renda média-alta (UMC) e Mundo (WLD). **BRICS não existe como agregado**: o ETL calcula a partir dos 5 membros originais (Brasil, Rússia, Índia, China, África do Sul), ponderando por população, e a nota diz isso. O grupo ampliado em 2024 fica fora, para a série ter composição estável. A Rússia tem falhas em algumas séries.
- O Brasil faz parte de LCN, BRICS e renda média-alta (cerca de um terço da população da América Latina), então esses agregados se parecem com ele por construção. Vale destacar OCDE e UE como contraste.
- Agregado esconde dispersão. O seletor de países individuais compensa.

## Governadores

`dim_governador` (mandato eleito, já existe) e `dim_exercicio_governador` (exercício real dos 8 casos verificados, 24 linhas do `governadores_ajustes_manuais.csv`). Como o uso é ver os KPIs por político eleito e partido, a unidade é o **mandato eleito**. Nos 8 casos com troca no meio do mandato, a página mostra um aviso com o nome de quem governou de fato. Não há varredura dos demais estados, conforme decidido.

## Migração

1. Rodar `sql/001_modelo_v2.sql` (tabelas novas, vazias). O banco já tem `fato_indicador` e `dim_indicador` do esquema antigo (usadas pelo dashboard em produção), então as novas nascem como `fato_indicador_v2` e `dim_indicador_v2`; o script pode ser repetido sem erro.
   Virada (script `003`, depois que o novo `consolidar_supabase.py` e o dashboard estiverem prontos): renomear as antigas para `*_v1` e tirar o sufixo `_v2` das novas.
2. Reescrever `consolidar_supabase.py` para carregar o catálogo, os territórios, os fatos com `numerador`/`denominador` e as quebras de série, com `INSERT ... ON CONFLICT` no lugar de `replace`.
3. Atualizar o `dashboard/db.py` e as páginas. Elas serão reescritas nos passos 3 a 5, então o dashboard atual fica na estrutura antiga até lá.
4. Novos ETLs: IPCA (SIDRA), Banco Mundial; e os indicadores adicionais de Saúde, Educação e Segurança, se decididos.

## Indicadores adicionais pedidos (2026-11-27)

**Economia, diagnóstico (nível Brasil):** carga tributária, relação dívida/PIB, inflação e taxa de juros.
- Séries nacionais, sem recorte por UF: entram em `fato_indicador_v2` só com `cod_territorio = 'BR'` e `niveis = {pais}`.
- Fontes propostas, a validar: Banco Central (SGS) para IPCA, Selic e dívida bruta do governo geral (% do PIB); carga tributária pela Receita Federal (série nacional oficial) e pela OCDE Revenue Statistics (comparação internacional).
- Comparação internacional pelo Banco Mundial: só a inflação entra. Validado em 2026-11-27, as outras três séries foram retiradas do ETL: os juros reais do Banco Mundial são a taxa de empréstimo bancário (Brasil ~37%, não a Selic); a dívida do governo central não tem OCDE, UE nem Mundo e tem poucos anos; a receita tributária cobre só o governo central e subestima a carga total de um país federativo (Brasil 15,4% contra ~32% da carga total).
- Substitutos a construir: FMI (DataMapper) para a dívida bruta do governo geral e a inflação comparáveis; OCDE (Revenue Statistics) para a carga tributária total; Banco Central (SGS) para Selic, IPCA e dívida bruta do Brasil.

**Gasto per capita em saúde, educação, segurança etc., comparado com outros países:**
- Saúde (Banco Mundial): gasto público per capita em PPC e % do PIB. Educação: % do PIB e per capita derivado (% do PIB × PIB per capita PPC). Segurança: o Banco Mundial não tem; exige a classificação COFOG (FMI ou OCDE), a validar.
- Para o Brasil ser comparável, o gasto precisa somar todos os níveis (União, UFs e municípios, via SICONFI). Hoje só temos a despesa dos estados (2013-2025), que não serve para essa comparação.
- Leitura: o gasto é contexto, não tem sentido melhor/pior. A página deve compará-lo com o resultado (por exemplo, gasto em saúde junto com mortalidade infantil e esperança de vida).

**Modelo:** `dim_indicador_internacional` ganha a coluna `id_dimensao` (`sql/002_internacional_dimensao.sql`, carregada por `carregar_internacional.py`), porque várias séries novas não têm contraparte brasileira em `id_indicador_br`.
