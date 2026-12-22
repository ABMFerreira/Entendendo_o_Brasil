"""
ETL — Indicador 8: IDEB por Estado (rede estadual)

Fonte: Base dos Dados (BigQuery) — basedosdados.br_inep_ideb.uf

A tabela vem quebrada por rede de ensino e etapa — não existe um "IDEB médio
do estado" único. Filtramos rede = 'estadual' (consistente com a definição
original da ficha técnica: "Estado, rede estadual") e trazemos as etapas
separadas (fundamental anos iniciais, anos finais, e médio), já que a
metodologia oficial do IDEB não combina essas etapas num número só.

Mudanças desta versão (20 anos):
  - Janela padrão 2005-2023 (o IDEB é bienal e começa em 2005).
  - Estimativa de custo antes de consultar (--max-gb).
  - Para cada combinação ensino/etapa, imprime quantas UFs têm valor em cada ano e avisa
    se alguma tem menos de 27. Em anos antigos, algumas etapas na rede estadual podem ter
    menos UFs com dado.
  - Lembrete de interpretação: 2021 foi um ano de pandemia (ensino remoto e interrupções); convém tratar
    esse ponto com cautela em análises de tendência.

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user
    (bq_utils.py na mesma pasta)

Uso:
    python ideb_uf.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID --ano-inicio 2005 --ano-fim 2023

Saída: data/ideb_uf.csv
Colunas: ano, sigla_uf, ensino, anos_escolares, ideb, taxa_aprovacao
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import salvar_csv

QUERY = """
SELECT
  ano,
  sigla_uf,
  ensino,
  anos_escolares,
  ideb,
  taxa_aprovacao
FROM `basedosdados.br_inep_ideb.uf`
WHERE rede = 'estadual'
  AND ano BETWEEN @ano_inicio AND @ano_fim
  AND ideb IS NOT NULL
ORDER BY ano, sigla_uf, ensino, anos_escolares
"""


def buscar_ideb(credenciais_path: str, project_id: str, ano_inicio: int, ano_fim: int, max_gb: float):
    client = criar_cliente(credenciais_path, project_id)
    params = [
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]
    return executar(client, QUERY, params, max_gb, "IDEB")


def checar_cobertura(df) -> None:
    print("\nUFs com IDEB por ensino/etapa e ano (esperado: 27):")
    tabela = (
        df.groupby(["ensino", "anos_escolares", "ano"])["sigla_uf"].nunique()
        .unstack("ano")
        .fillna(0)
        .astype(int)
    )
    print(tabela.to_string())
    incompletas = (tabela < 27).any(axis=1)
    if incompletas.any():
        print("\n[AVISO] Etapas com menos de 27 UFs em algum ano (ver tabela acima):", file=sys.stderr)
        todas = set(df["sigla_uf"].unique())
        for (ensino, etapa) in tabela.index[incompletas]:
            print(f"   {ensino} / {etapa}", file=sys.stderr)
            sub = df[(df["ensino"] == ensino) & (df["anos_escolares"] == etapa)]
            for ano, g in sub.groupby("ano"):
                faltam = sorted(todas - set(g["sigla_uf"]))
                if faltam:
                    print(f"      {ano}: sem {faltam}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="ETL IDEB por UF, rede estadual (Base dos Dados)")
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2005)
    parser.add_argument("--ano-fim", type=int, default=2023)
    parser.add_argument("--max-gb", type=float, default=50.0,
                        help="Aborta se a estimativa da consulta passar deste volume (GB)")
    args = parser.parse_args()

    df = buscar_ideb(args.credenciais, args.project, args.ano_inicio, args.ano_fim, args.max_gb)
    if not df.empty:
        salvar_csv(df, "ideb_uf.csv")
        print(f"Anos encontrados: {sorted(df['ano'].unique())}")
        print(f"Combinações ensino/etapa encontradas: {df[['ensino', 'anos_escolares']].drop_duplicates().values.tolist()}")
        checar_cobertura(df)
        print(df.head(10).to_string(index=False))
    else:
        print("[AVISO] Nenhum dado retornado.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
