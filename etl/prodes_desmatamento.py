"""
ETL — Indicador 6: Área de Desmatamento por Estado

Fonte: Base dos Dados (BigQuery) — basedosdados.br_inpe_prodes.municipio_bioma
(PRODES/INPE), sem sigla_uf direto — join com o diretório de municípios da
própria Base dos Dados (br_bd_diretorios_brasil.municipio) para obter a UF.

⚠️ A coluna 'desmatado' da fonte é ÁREA ACUMULADA até aquele ano, não o incremento anual.
O indicador certo ("área desmatada no ano") é a DIFERENÇA entre o acumulado do ano atual e o
do ano anterior, por município+bioma — calculado com LAG() no SQL. Descartamos o primeiro
ano de cada série município+bioma, e pedimos um ano a mais no início (ano_inicio - 1) só como
base de cálculo.

⚠️ LIMITAÇÃO DE COBERTURA (agravada na janela de 20 anos): o PRODES monitora a Amazônia Legal
desde 1988, mas os outros biomas entraram no monitoramento sistemático mais tarde, e alguns
podem ter anos sem dado (por exemplo, séries que não são anuais). O SQL exige o ano
imediatamente anterior (ano_anterior = ano - 1); um bioma sem série anual contínua perde
os anos com buraco. Se somarmos todos os biomas por UF, o total muda de composição ao longo do
tempo (por exemplo, um estado do Cerrado "ganha" desmatamento quando o bioma passa a ser
monitorado), o que NÃO é aumento real. Por isso esta versão:

  1. Grava data/desmatamento_uf_bioma.csv — incremento por UF e bioma (série limpa por bioma).
  2. Grava data/desmatamento_uf.csv — soma de todos os biomas por UF (formato anterior, com a
     coluna extra n_biomas), para compatibilidade com o consolidar_supabase.py.
  3. Imprime o quadro "UFs com dado por bioma e ano" e o total por bioma e ano, para decidir de
     onde a série de cada bioma é confiável. Recomendação para a pontuação de sustentabilidade:
     usar só o bioma/período com série contínua (em princípio, o bioma Amazônia).

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user
    (bq_utils.py na mesma pasta)

Uso:
    python prodes_desmatamento.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID --ano-inicio 2004 --ano-fim 2023

Saídas:
    data/desmatamento_uf_bioma.csv — ano, sigla_uf, bioma, area_desmatada_incremento_km2
    data/desmatamento_uf.csv       — ano, sigla_uf, area_desmatada_incremento_km2, n_biomas
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import salvar_csv

QUERY = """
WITH acumulado_com_lag AS (
  SELECT
    p.ano,
    p.id_municipio,
    p.bioma,
    m.sigla_uf,
    p.desmatado,
    LAG(p.desmatado) OVER (
      PARTITION BY p.id_municipio, p.bioma ORDER BY p.ano
    ) AS desmatado_ano_anterior,
    LAG(p.ano) OVER (
      PARTITION BY p.id_municipio, p.bioma ORDER BY p.ano
    ) AS ano_anterior
  FROM `basedosdados.br_inpe_prodes.municipio_bioma` p
  INNER JOIN `basedosdados.br_bd_diretorios_brasil.municipio` m
    ON p.id_municipio = m.id_municipio
  WHERE p.ano BETWEEN @ano_inicio_base AND @ano_fim
)
SELECT
  ano,
  sigla_uf,
  bioma,
  SUM(GREATEST(desmatado - desmatado_ano_anterior, 0)) AS area_desmatada_incremento_km2
FROM acumulado_com_lag
WHERE desmatado_ano_anterior IS NOT NULL   -- descarta o 1º ano de cada série (sem par anterior)
  AND ano_anterior = ano - 1               -- exige ano imediatamente anterior (sem buracos na série)
  AND ano >= @ano_inicio                   -- o ano_inicio-1 era só base de cálculo, não sai no resultado
GROUP BY ano, sigla_uf, bioma
ORDER BY ano, sigla_uf, bioma
"""


def buscar_desmatamento(credenciais_path: str, project_id: str, ano_inicio: int, ano_fim: int,
                        max_gb: float) -> pd.DataFrame:
    client = criar_cliente(credenciais_path, project_id)
    params = [
        bigquery.ScalarQueryParameter("ano_inicio_base", "INT64", ano_inicio - 1),
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]
    return executar(client, QUERY, params, max_gb, "PRODES")


def resumir_cobertura(df: pd.DataFrame) -> None:
    print("\nUFs com dado por bioma e ano:")
    print(df.groupby(["bioma", "ano"])["sigla_uf"].nunique().unstack("ano").fillna(0).astype(int).to_string())
    print("\nIncremento total por bioma e ano (km², arredondado):")
    print(df.groupby(["bioma", "ano"])["area_desmatada_incremento_km2"].sum().unstack("ano")
          .round(0).fillna(0).astype(int).to_string())

    anos_esperados = set(range(int(df["ano"].min()), int(df["ano"].max()) + 1))
    for bioma, sub in df.groupby("bioma"):
        faltam = sorted(anos_esperados - set(sub["ano"]))
        if faltam:
            print(f"[AVISO] Bioma '{bioma}': sem dado em {faltam}. "
                  "A soma por UF muda de composição nesses anos; use com cautela.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="ETL Área de Desmatamento por UF (PRODES via Base dos Dados)")
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2004)
    parser.add_argument("--ano-fim", type=int, default=2023)
    parser.add_argument("--max-gb", type=float, default=50.0,
                        help="Aborta se a estimativa da consulta passar deste volume (GB)")
    args = parser.parse_args()

    df = buscar_desmatamento(args.credenciais, args.project, args.ano_inicio, args.ano_fim, args.max_gb)
    if df.empty:
        print("[AVISO] Nenhum dado retornado.", file=sys.stderr)
        sys.exit(1)

    salvar_csv(df, "desmatamento_uf_bioma.csv")

    agregado = (
        df.groupby(["ano", "sigla_uf"])
        .agg(area_desmatada_incremento_km2=("area_desmatada_incremento_km2", "sum"),
             n_biomas=("bioma", "nunique"))
        .reset_index()
    )
    salvar_csv(agregado, "desmatamento_uf.csv")

    print(f"Estados presentes: {sorted(df['sigla_uf'].unique())}")
    print(f"Biomas presentes: {sorted(df['bioma'].astype(str).unique())}")
    resumir_cobertura(df)
    print()
    print(agregado.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
