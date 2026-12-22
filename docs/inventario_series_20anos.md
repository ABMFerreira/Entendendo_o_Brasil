# Inventário de séries — horizonte de 20 anos (passo 1)

Base: logs reais dos ETLs rodados em 2026-11-18 e diagnósticos de 2026-11-19 e 2026-11-23. "Período obtido" é o que está nos CSVs, não o que a fonte promete.

| Indicador | Arquivo | Período obtido | UFs | Quebras e ressalvas | Entra nos 20 anos? |
|---|---|---|---|---|---|
| PIB per capita | pib_per_capita_uf.csv | 2002-2023 | 27 | Comparabilidade restrita 2002-2009 vs. 2010+ (a confirmar); quebra em 2022 (população do Censo 2022 reduz o denominador); 2023 com população interpolada | Sim (2004-2023, quebras marcadas) |
| Gini | gini_uf.csv | 2012-2025 | 27 | PNAD Contínua só existe desde 2012 | Não (14 anos, decisão: começar em 2012) |
| Desocupação | taxa_desocupacao_uf.csv | 2012-2025 | 27 | Tabela 4099 (as tabelas 6396 e 4095 têm buraco em 2020T2-2022T1); média dos 4 trimestres | Não (14 anos, decisão: começar em 2012) |
| Emprego formal (RAIS) | emprego_formal_uf.csv | 2004-2023 | 27 | "IGNORADO" removido (máx. 1.925 vínculos); população de 2023 interpolada | Sim |
| Mortalidade infantil (oficial IBGE) | mortalidade_infantil_uf_oficial.csv | 2002-2023 | 27 | Série modelada (projeção edição 2018, base Censo 2010), não observada; pode ser revisada com projeções novas | Sim (com a ressalva) |
| IDHM | idhm_uf.csv | 1991, 2000, 2010 | 27 | Só anos de Censo | Não (contexto) |
| IDEB (rede estadual) | ideb_uf.csv | 2005-2023, bienal | 27 (anos iniciais: 26 desde 2017, sem RR) | 10 pontos; 2021 é ano de pandemia; Roraima não tem IDEB de anos iniciais na rede estadual de 2017 a 2023 | Sim, em 10 pontos |
| Homicídios | taxa_homicidios_uf.csv | 2004-2023 | 27 | Em 102 de 540 UF-ano, mais de 20% das mortes violentas são de intenção indeterminada (SP 54-63% em 2018-2023; RJ 2019 59%); queda de 31% entre 2017 e 2019 sem sinal de erro de ETL, mas a conferir contra fonte agregada; 2023 com população interpolada | Sim; taxa oficial com aviso ao usuário no front-end |
| Saneamento — água | saneamento_uf.csv | 2004-2021 | 27 | Usa o índice oficial IN055 (população total atendida / população total), que é o indicador correto. Fonte termina em 2022 (a CSV atual ainda vai até 2021). ETL snis_saneamento.py rodado em 2026-11-24: razão de somas AG001 / G12A; 567 linhas (2002-2022 × 27 UFs); série nacional bate com o SNIS publicado (83,6 / 83,7 / 84,0 contra 83,6 / 83,7 / 84,1 em 2018-2020). 2 UF-ano acima de 100% (SE 2002, MS 2006): o front-end limita a 100% | Sim (2002-2022) |
| Saneamento — esgoto | saneamento_uf.csv | 2004-2021 | 27 | **O ETL atual usa 'indice_coleta_esgoto', que é uma razão de volumes (esgoto coletado / água consumida), não cobertura populacional. Por isso passa de 100% (AL 2005, MA 2008) e dá 87% no AC em 2004. Não usar essa coluna no modelo.** O indicador oficial é o IN056 = ES001 / G12A (população total atendida com esgoto / população total dos municípios com água), confirmado no diagnóstico (Rio Branco 2019: 88.199 / 407.319 = 21,65%, igual ao índice publicado). **Valor principal: razão de somas com o campo em branco contado como 0**, que é o que o SNIS divulga: o log de 2026-11-24 mostrou que excluir os brancos dava 64,6 / 65,9 / 66,0% em 2018-2020 contra 53,2 / 54,1 / 55,0% publicados (~11 p.p. a mais). A variante só com quem informou fica como coluna de sensibilidade (`taxa_atendimento_esgoto_informantes`) | Sim (2002-2022) |
| Desmatamento | desmatamento_uf_bioma.csv e desmatamento_uf.csv | 2004-2023 | 9 (Amazônia) / 27 (todos os biomas) | Fora da Amazônia, os incrementos se repetem em pares de anos (ex.: Cerrado 2005=2006, 2007=2008, 2009=2010, 2011=2012): não são medições anuais independentes | Sim, só bioma Amazônia (9 UFs), como indicador de diagnóstico |
| Emissões de GEE (SEEG) | emissoes_uf.csv (+ emissoes_uf_detalhe.csv, seeg_dicionario_uf.csv) | 2000-2024 | 27 | Rodado em 2026-11-24 (675 linhas). Gás CO2e GWP-AR5. Bruta, líquida e MUT (uso da terra) separados; NCI (fogo, solos) em colunas à parte. Conferido contra o SEEG 13: bruta 2023 -2,4%, 2024 -2,9%, líquida 2024 -4,2% (sempre um pouco abaixo; dentro da tolerância de 5%, causa não identificada); queda de MUT 2023-24 de -32,4% contra -32,5% publicado. MUT é muito volátil (pico de 2,4 Gt em 2003) e se sobrepõe ao desmatamento | Sim (2004-2023). Para a pontuação: emissão bruta SEM uso da terra por habitante; MUT como indicador de diagnóstico |
| Despesa por função (estados) | despesas_funcao_uf.csv | 2013-2025 | 27 | Confirmado: as tabelas estaduais da Base dos Dados (uf_despesas_funcao e outras uf_*) só começam em 2013. Valores nominais; "Defesa Nacional" aparece só em 2018; "Relações Exteriores" em 11 de 13 anos | Não (13 anos). **Aceito 2013+** (decisão de 2026-11-23; não entra na pontuação das 6 dimensões, só em análises cruzadas) |
| Despesa por função (municípios) | (não extraído) | 1996-2025 | — | municipio_despesas_funcao (1996-2025) e municipio_despesas_orcamentarias (1989-2025) existem. São os governos municipais, outra entidade; agregados por UF não substituem o gasto estadual. Útil na fase 2 (nível municipal) | Fase 2 |
| Governadores | governadores_uf.csv + governadores_ajustes_manuais.csv | eleições 2002-2022 | 27 | 164 linhas na fonte. Os 8 estado-ciclos sinalizados foram verificados em fontes (24 linhas de exercício, com confiança por linha). Sem varredura sistemática dos demais ciclos, por decisão (2026-11-23): o uso é ver os KPIs por político eleito e partido, então a atribuição é por mandato; a tabela de ajustes serve de aviso nos 8 casos | Sim, atribuição por mandato, com a tabela de ajustes |

## Decisões tomadas (2026-11-18 e 2026-11-19)

1. **Homicídios:** usar a taxa oficial (CID-10 X85-Y09). O front-end mostra um aviso sobre as particularidades (mortes violentas de intenção indeterminada, quebra de 2019, população de 2023 interpolada). A coluna pct_indeterminada_sobre_violentas alimenta o aviso.
2. **Saneamento:** usar sempre o cálculo oficial do SNIS: razão de somas dos insumos por UF. **Correção de 2026-11-24:** para o esgoto, o oficial divulgado conta o campo em branco como zero (a leitura do Diagnóstico 2019, seção 2.6, que sugeria excluir os brancos, não reproduz os números nacionais publicados). A variante só com informantes fica como sensibilidade.
3. **Sustentabilidade:** desmatamento (só Amazônia) como indicador de diagnóstico; para a pontuação das 27 UFs, emissões de GEE por UF (SEEG).
4. **Gini e desocupação:** começam em 2012 nesta fase.
5. **Governadores:** verificação feita por Claude com fontes; revisão posterior pelo usuário opcional.
6. **Despesas estaduais:** aceita a janela 2013-2025 (2026-11-23).
7. **Governadores:** sem levantamento sistemático das 27 UFs. O objetivo é ler os KPIs por político eleito e partido, então a unidade é o mandato; as trocas no meio do mandato ficam como aviso nos 8 casos verificados.
8. **Saneamento:** confirmado o dado oficial (IN055 e IN056 por razão de somas).

## Pendente

- Passo 1 (inventário e ETLs) fechado em 2026-11-24.
- Passo 2: modelo de dados (6 dimensões, sentido, nível, quebra_serie, comparação internacional, correção por IPCA das despesas, mandato de governador por partido).
