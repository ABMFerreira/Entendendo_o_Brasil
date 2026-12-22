"""
ETL — Indicador 9 (Taxa de Homicídios) por Estado, e opcionalmente Indicador 7 bruto (Mortalidade Infantil)

Fontes: Base dos Dados (BigQuery)
  - br_ms_sim.microdados    (Sistema de Informações sobre Mortalidade, Ministério da Saúde)
  - br_ms_sinasc.microdados (Sistema de Nascidos Vivos, Ministério da Saúde)

Decisões de modelagem (herdadas da versão anterior, confirmadas por inspeção dos dados):

1. TAXA DE HOMICÍDIOS: causa_basica no intervalo CID-10 'X85' a 'Y09' (capítulo "Agressões").
   Comparação lexicográfica de string funciona porque o formato é 1 letra + 2 dígitos.
   Filtramos tipo_obito = 'nao-fetal' (excluímos natimortos).

2. POPULAÇÃO: reaproveita data/pib_per_capita_uf.csv (gerado por ibge_sidra_pib.py, versão nova,
   que cobre 2002-2023 sem buracos). O 2023 usa população interpolada.

3. MORTALIDADE INFANTIL BRUTA (opcional, --incluir-mortalidade-bruta): o dado oficial usado na
   plataforma é o do IBGE (ibge_mortalidade_infantil.py, tabela 7362). A versão bruta do SIM/SINASC
   subestima a mortalidade por sub-registro, então não é consultada por padrão (economiza custo).
   Quando pedida, usa a definição: idade = 0 OU (idade nula E data_obito - data_nascimento < 365 dias).

Mudanças desta versão (20 anos):
  - Janela padrão 2004-2023.
  - Estimativa de custo (dry run) antes de cada consulta, com limite --max-gb (padrão 100 GB).
  - NOVO: além dos homicídios, conta as mortes violentas por causa indeterminada (CID-10 Y10-Y34).
    Em alguns estados e anos essa categoria é grande e faz a taxa de homicídios parecer menor do
    que é; o script calcula pct_indeterminada_sobre_violentas para sinalizar esses casos. NÃO
    redistribuímos as indeterminadas automaticamente: só informamos.
  - Remove UFs inválidas, avisa se falta população, imprime o total nacional por ano.

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user
    (bq_utils.py na mesma pasta)

Uso:
    python sim_sinasc_saude.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID --ano-inicio 2004 --ano-fim 2023

Saídas:
    data/taxa_homicidios_uf.csv — ano, sigla_uf, obitos_homicidio, obitos_intencao_indeterminada,
        populacao, taxa_homicidios_100mil, taxa_intencao_indeterminada_100mil,
        pct_indeterminada_sobre_violentas
    data/mortalidade_infantil_uf.csv — (só com --incluir-mortalidade-bruta)
        ano, sigla_uf, obitos_infantis, nascidos_vivos, taxa_mortalidade_infantil
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar, variacoes_anuais
from common import ESTADOS_SIGLA, DATA_DIR, salvar_csv

LIMITE_INDETERMINADAS_PCT = 20.0  # avisa se mais de 20% das mortes violentas são de intenção indeterminada

QUERY_MORTALIDADE_INFANTIL = """
WITH obitos_infantis AS (
  SELECT ano, sigla_uf, COUNT(*) AS obitos_infantis
  FROM `basedosdados.br_ms_sim.microdados`
  WHERE tipo_obito = 'nao-fetal'
    AND ano BETWEEN @ano_inicio AND @ano_fim
    AND (
      idade = 0
      OR (
        idade IS NULL AND data_nascimento IS NOT NULL AND data_obito IS NOT NULL
        AND DATE_DIFF(data_obito, data_nascimento, DAY) < 365
      )
    )
  GROUP BY ano, sigla_uf
),
nascidos AS (
  SELECT ano, sigla_uf, COUNT(*) AS nascidos_vivos
  FROM `basedosdados.br_ms_sinasc.microdados`
  WHERE ano BETWEEN @ano_inicio AND @ano_fim
  GROUP BY ano, sigla_uf
)
SELECT
  n.ano,
  n.sigla_uf,
  COALESCE(oi.obitos_infantis, 0) AS obitos_infantis,
  n.nascidos_vivos,
  SAFE_DIVIDE(COALESCE(oi.obitos_infantis, 0), n.nascidos_vivos) * 1000 AS taxa_mortalidade_infantil
FROM nascidos n
LEFT JOIN obitos_infantis oi USING (ano, sigla_uf)
ORDER BY n.ano, n.sigla_uf
"""

QUERY_HOMICIDIOS = """
SELECT
  ano,
  sigla_uf,
  COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'X85' AND 'Y09') AS obitos_homicidio,
  COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'Y10' AND 'Y34') AS obitos_intencao_indeterminada
FROM `basedosdados.br_ms_sim.microdados`
WHERE tipo_obito = 'nao-fetal'
  AND ano BETWEEN @ano_inicio AND @ano_fim
  AND SUBSTR(causa_basica, 1, 3) BETWEEN 'X85' AND 'Y34'
GROUP BY ano, sigla_uf
ORDER BY ano, sigla_uf
"""


def _params(ano_inicio: int, ano_fim: int) -> list:
    return [
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]


def _manter_ufs_validas(df: pd.DataFrame, rotulo: str) -> pd.DataFrame:
    validas = set(ESTADOS_SIGLA.values())
    invalidas = df[~df["sigla_uf"].isin(validas)]
    if not invalidas.empty:
        valores = sorted(invalidas["sigla_uf"].astype(str).unique())
        print(f"[INFO] {rotulo}: removidas {len(invalidas)} linhas com UF inválida: {valores}")
        df = df[df["sigla_uf"].isin(validas)].copy()
    return df


def _checar_ufs_por_ano(df: pd.DataFrame, rotulo: str) -> None:
    por_ano = df.groupby("ano")["sigla_uf"].nunique()
    incompletos = por_ano[por_ano != 27]
    if not incompletos.empty:
        print(f"[AVISO] {rotulo}: anos com número de UFs diferente de 27: {incompletos.to_dict()}",
              file=sys.stderr)


def buscar_mortalidade_infantil(client, ano_inicio, ano_fim, max_gb) -> pd.DataFrame:
    df = executar(client, QUERY_MORTALIDADE_INFANTIL, _params(ano_inicio, ano_fim), max_gb,
                  "mortalidade infantil bruta")
    df = _manter_ufs_validas(df, "mortalidade infantil")
    _checar_ufs_por_ano(df, "mortalidade infantil")
    return df


def buscar_homicidios(client, ano_inicio, ano_fim, max_gb) -> pd.DataFrame:
    df = executar(client, QUERY_HOMICIDIOS, _params(ano_inicio, ano_fim), max_gb, "homicídios")
    df = _manter_ufs_validas(df, "homicídios")
    _checar_ufs_por_ano(df, "homicídios")

    variacoes_anuais(df.groupby("ano")["obitos_homicidio"].sum(),
                     "Total nacional de óbitos por homicídio (CID-10 X85-Y09):")

    populacao_path = DATA_DIR / "pib_per_capita_uf.csv"
    if not populacao_path.exists():
        print(
            f"[AVISO] {populacao_path} não encontrado — rode ibge_sidra_pib.py primeiro "
            "para gerar a população por UF. Retornando só os óbitos, sem taxas por 100 mil hab.",
            file=sys.stderr,
        )
        df["populacao"] = pd.NA
        df["taxa_homicidios_100mil"] = pd.NA
        df["taxa_intencao_indeterminada_100mil"] = pd.NA
    else:
        df_pop = pd.read_csv(populacao_path)[["ano", "cod_uf", "populacao"]].drop_duplicates()
        df_pop["sigla_uf"] = df_pop["cod_uf"].astype(str).map(ESTADOS_SIGLA)
        df = df.merge(df_pop[["ano", "sigla_uf", "populacao"]], on=["ano", "sigla_uf"], how="left")
        sem_pop = df[df["populacao"].isna()]
        if not sem_pop.empty:
            print(f"[AVISO] {len(sem_pop)} linhas sem população (anos {sorted(sem_pop['ano'].unique())}); "
                  "as taxas ficarão vazias nelas. Reexecute ibge_sidra_pib.py cobrindo esses anos.",
                  file=sys.stderr)
        df["taxa_homicidios_100mil"] = (df["obitos_homicidio"] / df["populacao"]) * 100000
        df["taxa_intencao_indeterminada_100mil"] = (
            df["obitos_intencao_indeterminada"] / df["populacao"]
        ) * 100000

    violentas = df["obitos_homicidio"] + df["obitos_intencao_indeterminada"]
    df["pct_indeterminada_sobre_violentas"] = (df["obitos_intencao_indeterminada"] / violentas) * 100

    altos = df[df["pct_indeterminada_sobre_violentas"] > LIMITE_INDETERMINADAS_PCT]
    if not altos.empty:
        print(f"\n[AVISO] {len(altos)} combinações UF-ano têm mais de {LIMITE_INDETERMINADAS_PCT:.0f}% "
              "das mortes violentas classificadas como intenção indeterminada (a taxa de homicídios "
              "dessas linhas tende a estar subestimada). Mais altas:", file=sys.stderr)
        top = altos.sort_values("pct_indeterminada_sobre_violentas", ascending=False).head(8)
        for _, r in top.iterrows():
            print(f"   {int(r['ano'])} {r['sigla_uf']}: {r['pct_indeterminada_sobre_violentas']:.1f}%",
                  file=sys.stderr)

    colunas = ["ano", "sigla_uf", "obitos_homicidio", "obitos_intencao_indeterminada", "populacao",
               "taxa_homicidios_100mil", "taxa_intencao_indeterminada_100mil",
               "pct_indeterminada_sobre_violentas"]
    return df[colunas]


def main():
    parser = argparse.ArgumentParser(
        description="ETL Taxa de Homicídios por UF (SIM via Base dos Dados); mortalidade infantil bruta opcional"
    )
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2004)
    parser.add_argument("--ano-fim", type=int, default=2023)
    parser.add_argument("--max-gb", type=float, default=100.0,
                        help="Aborta se a estimativa de uma consulta passar deste volume (GB)")
    parser.add_argument("--incluir-mortalidade-bruta", action="store_true",
                        help="Também consulta a mortalidade infantil bruta do SIM/SINASC (não usada na plataforma)")
    args = parser.parse_args()

    client = criar_cliente(args.credenciais, args.project)

    print("Buscando homicídios...")
    df_h = buscar_homicidios(client, args.ano_inicio, args.ano_fim, args.max_gb)
    if not df_h.empty:
        salvar_csv(df_h, "taxa_homicidios_uf.csv")
        print(df_h.head(5).to_string(index=False))
    else:
        print("[AVISO] Nenhum dado de homicídios retornado.", file=sys.stderr)
        sys.exit(1)

    if args.incluir_mortalidade_bruta:
        print("\nBuscando mortalidade infantil bruta...")
        df_mi = buscar_mortalidade_infantil(client, args.ano_inicio, args.ano_fim, args.max_gb)
        if not df_mi.empty:
            salvar_csv(df_mi, "mortalidade_infantil_uf.csv")
            print(df_mi.head(5).to_string(index=False))
        else:
            print("[AVISO] Nenhum dado de mortalidade infantil retornado.", file=sys.stderr)


if __name__ == "__main__":
    main()
