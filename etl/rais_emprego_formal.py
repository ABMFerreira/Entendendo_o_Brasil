"""
ETL — Indicador 5 (parte 2/2): Emprego Formal por Estado

Fonte: Base dos Dados (BigQuery) — br_me_rais.microdados_vinculos (RAIS,
Ministério do Trabalho). Tabela de 250 GB — a consulta abaixo agrega direto
no SQL (COUNT + GROUP BY) para nunca trazer os microdados brutos ao cliente,
mantendo o custo de consulta baixo.

Métrica: vínculos formais ATIVOS EM 31/12 (campo 'vinculo_ativo_3112' = '1'),
que é o jeito padrão de medir "estoque de emprego formal" — confirmado por
inspeção: valores possíveis são '1' (ativo) e '0' (não ativo em 31/12).

Também calculamos vínculos formais por 1.000 habitantes, reaproveitando o
CSV de população já gerado pelo indicador 1 (mesmo padrão do indicador 9).
É necessário já ter rodado ibge_sidra_pib.py antes deste script (com a versão
nova, que cobre 2002-2023 sem buracos).

Mudanças em relação à versão anterior:
  - Remove a categoria 'IGNORADO' (vínculos sem UF informada), que aparecia como
    uma "28ª UF". O volume removido é impresso por ano, para sabermos se é desprezível.
  - Faz uma estimativa de custo (dry run) antes da consulta e aborta se passar de --max-gb.
  - Avisa quando algum ano fica sem população (taxa por mil habitantes vazia).
  - Imprime o total nacional por ano e avisa de variações anuais acima de 15%
    (pode indicar mudança de codificação do campo em anos antigos).
  - Janela padrão ampliada para 2004-2023.

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user

Uso:
    python rais_emprego_formal.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID --ano-inicio 2004 --ano-fim 2023

Saída: data/emprego_formal_uf.csv
Colunas: ano, sigla_uf, vinculos_ativos, populacao, vinculos_por_mil_habitantes
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery
from google.oauth2 import service_account

from common import ESTADOS_SIGLA, DATA_DIR, salvar_csv

QUERY = """
SELECT
  ano,
  sigla_uf,
  COUNT(*) AS vinculos_ativos
FROM `basedosdados.br_me_rais.microdados_vinculos`
WHERE vinculo_ativo_3112 = '1'
  AND ano BETWEEN @ano_inicio AND @ano_fim
GROUP BY ano, sigla_uf
ORDER BY ano, sigla_uf
"""

LIMITE_VARIACAO_ANUAL = 0.15  # avisa se o total nacional variar mais de 15% de um ano para o outro


def _config(ano_inicio: int, ano_fim: int, dry_run: bool = False) -> bigquery.QueryJobConfig:
    return bigquery.QueryJobConfig(
        dry_run=dry_run,
        use_query_cache=not dry_run,
        query_parameters=[
            bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
            bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
        ],
    )


def limpar_e_validar(df: pd.DataFrame) -> pd.DataFrame:
    """Remove UFs inválidas (ex.: 'IGNORADO') informando o volume, e confere o total anual."""
    validas = set(ESTADOS_SIGLA.values())
    invalidas = df[~df["sigla_uf"].isin(validas)]
    if not invalidas.empty:
        total_por_ano = df.groupby("ano")["vinculos_ativos"].sum()
        resumo = invalidas.groupby(["ano", "sigla_uf"])["vinculos_ativos"].sum().reset_index()
        print("[INFO] Linhas removidas por UF inválida (vínculos sem UF informada):")
        for _, linha in resumo.iterrows():
            pct = linha["vinculos_ativos"] / total_por_ano[linha["ano"]] * 100
            print(f"   {int(linha['ano'])} {linha['sigla_uf']}: {int(linha['vinculos_ativos']):,} ({pct:.2f}% do total do ano)")
        df = df[df["sigla_uf"].isin(validas)].copy()

    totais = df.groupby("ano")["vinculos_ativos"].sum()
    print("\nTotal nacional de vínculos ativos em 31/12 (somente UFs válidas):")
    anterior = None
    for ano, total in totais.items():
        variacao = ""
        if anterior:
            var = total / anterior - 1
            variacao = f"  ({var:+.1%})"
            if abs(var) > LIMITE_VARIACAO_ANUAL:
                variacao += "   <-- VARIAÇÃO ACIMA DE 15%, CONFERIR"
        print(f"  {int(ano)}: {int(total):,}{variacao}")
        anterior = total

    por_ano = df.groupby("ano")["sigla_uf"].nunique()
    incompletos = por_ano[por_ano != 27]
    if not incompletos.empty:
        print(f"[AVISO] Anos com número de UFs diferente de 27: {incompletos.to_dict()}", file=sys.stderr)
    return df


def buscar_emprego_formal(credenciais_path: str, project_id: str, ano_inicio: int, ano_fim: int,
                          max_gb: float) -> pd.DataFrame:
    credentials = service_account.Credentials.from_service_account_file(credenciais_path)
    client = bigquery.Client(project=project_id, credentials=credentials)

    estimativa = client.query(QUERY, job_config=_config(ano_inicio, ano_fim, dry_run=True))
    gb = estimativa.total_bytes_processed / 1e9
    print(f"[INFO] Estimativa da consulta: {gb:,.1f} GB a processar (limite configurado: {max_gb:,.0f} GB)")
    if gb > max_gb:
        print("[ERRO] Estimativa acima do limite; abortando. Aumente --max-gb se quiser prosseguir.",
              file=sys.stderr)
        sys.exit(2)

    df = client.query(QUERY, job_config=_config(ano_inicio, ano_fim)).to_dataframe()
    df = limpar_e_validar(df)

    populacao_path = DATA_DIR / "pib_per_capita_uf.csv"
    if not populacao_path.exists():
        print(
            f"[AVISO] {populacao_path} não encontrado — rode ibge_sidra_pib.py primeiro. "
            "Retornando só os vínculos ativos, sem a taxa por 1.000 habitantes.",
            file=sys.stderr,
        )
        df["populacao"] = pd.NA
        df["vinculos_por_mil_habitantes"] = pd.NA
        return df

    df_pop = pd.read_csv(populacao_path)[["ano", "cod_uf", "populacao"]].drop_duplicates()
    df_pop["sigla_uf"] = df_pop["cod_uf"].astype(str).map(ESTADOS_SIGLA)

    df = df.merge(df_pop[["ano", "sigla_uf", "populacao"]], on=["ano", "sigla_uf"], how="left")
    sem_pop = df[df["populacao"].isna()]
    if not sem_pop.empty:
        print(f"[AVISO] {len(sem_pop)} linhas sem população (anos {sorted(sem_pop['ano'].unique())}); "
              "vinculos_por_mil_habitantes ficará vazio nelas. Reexecute ibge_sidra_pib.py "
              "cobrindo esses anos.", file=sys.stderr)
    df["vinculos_por_mil_habitantes"] = (df["vinculos_ativos"] / df["populacao"]) * 1000
    return df


def main():
    parser = argparse.ArgumentParser(description="ETL Emprego Formal por UF (RAIS via Base dos Dados)")
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2004)
    parser.add_argument("--ano-fim", type=int, default=2023)
    parser.add_argument("--max-gb", type=float, default=200.0,
                        help="Aborta se a estimativa da consulta passar deste volume (GB)")
    args = parser.parse_args()

    df = buscar_emprego_formal(args.credenciais, args.project, args.ano_inicio, args.ano_fim, args.max_gb)
    if not df.empty:
        salvar_csv(df, "emprego_formal_uf.csv")
        print(df.head(10).to_string(index=False))
    else:
        print("[AVISO] Nenhum dado retornado.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
