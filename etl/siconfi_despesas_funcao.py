"""
ETL — Indicador 4 (ampliado): Despesa por TODAS as funções de governo, por Estado

Fonte: Base dos Dados (BigQuery) — dataset `br_me_siconfi`, tabela
`uf_despesas_funcao`, que já processa os dados brutos do SICONFI (Tesouro
Nacional). Pivotamos para esta via depois que a API pública direta do
SICONFI se mostrou não confiável para automação.

Decisões de modelagem (herdadas, confirmadas por inspeção real dos dados):
  - Usamos as linhas de TOTAL por função (id_conta_bd terminando em '.000'),
    não a soma manual das subfunções.
  - EXCLUÍMOS '3.00.000' ("Despesas Exceto Intraorçamentárias"), que é o
    total geral do estado, não uma função.
  - Fase da despesa: 'Despesas Liquidadas' por padrão.
  - Pequena duplicidade em '3.07.000' tratada somando as linhas (GROUP BY).

Mudanças desta versão (20 anos):
  1. ANTES de extrair, consulta a cobertura da tabela por ano (nº de UFs e nº de contas) e
     imprime. Isso mostra desde que ano a fonte realmente tem dado e em que anos a
     classificação muda (o nº de contas varia). A extração principal pede só os anos que existem.
  2. Estimativa de custo (dry run) para as duas consultas, com --max-gb.
  3. Depois da extração, imprime para cada função o primeiro e o último ano em que aparece e
     avisa das que não aparecem em todos os anos (mudanças de classificação funcional). Séries
     assim NÃO devem ser comparadas entre períodos sem uma tabela de equivalência.
  4. Confere 27 UFs por ano.

⚠️ Os valores estão em reais NOMINAIS (preços correntes de cada ano). Para uma série de 20 anos,
comparar 2005 com 2023 sem corrigir pela inflação é enganoso. A correção (IPCA) é um passo
posterior; por ora o CSV traz só o valor nominal. Participações percentuais por função dentro
do mesmo ano não são afetadas.

Requer:
    pip install google-cloud-bigquery db-dtypes --user
    (bq_utils.py na mesma pasta)

Uso:
    python siconfi_despesas_funcao.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID --ano-inicio 2004 --ano-fim 2025

    # Para restringir a algumas funções específicas (opcional):
    python siconfi_despesas_funcao.py --credenciais ... --project ... --funcoes Saúde,Educação

Saída: data/despesas_funcao_uf.csv
Colunas: ano, uf, funcao, estagio, valor_reais
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import salvar_csv

CODIGO_TOTAL_GERAL = "3.00.000"  # excluído: é o total do estado, não uma função

QUERY_COBERTURA = """
SELECT
  ano,
  COUNT(DISTINCT sigla_uf) AS ufs,
  COUNT(DISTINCT id_conta_bd) AS contas
FROM `basedosdados.br_me_siconfi.uf_despesas_funcao`
WHERE estagio_bd = @estagio
  AND ano BETWEEN @ano_inicio AND @ano_fim
GROUP BY ano
ORDER BY ano
"""

QUERY_TEMPLATE = """
SELECT
  ano,
  sigla_uf AS uf,
  conta_bd AS funcao,
  estagio_bd AS estagio,
  SUM(valor) AS valor_reais
FROM `basedosdados.br_me_siconfi.uf_despesas_funcao`
WHERE estagio_bd = @estagio
  AND id_conta_bd LIKE '3.%.000'
  AND id_conta_bd != @codigo_total_geral
  AND ano BETWEEN @ano_inicio AND @ano_fim
  {filtro_funcoes}
GROUP BY ano, uf, funcao, estagio
ORDER BY ano, uf, funcao
"""


def mapear_cobertura(client, ano_inicio: int, ano_fim: int, estagio: str, max_gb: float) -> pd.DataFrame:
    params = [
        bigquery.ScalarQueryParameter("estagio", "STRING", estagio),
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]
    cob = executar(client, QUERY_COBERTURA, params, max_gb, "cobertura por ano")
    print("\nCobertura da tabela por ano (fase: %s):" % estagio)
    print(cob.to_string(index=False))
    pouco = cob[cob["ufs"] != 27]
    if not pouco.empty:
        print(f"[AVISO] Anos com número de UFs diferente de 27 na fonte: {pouco['ano'].tolist()}", file=sys.stderr)
    return cob


def buscar_despesas_funcao(
    client,
    ano_inicio: int,
    ano_fim: int,
    estagio: str,
    funcoes: list | None,
    max_gb: float,
) -> pd.DataFrame:
    query_parameters = [
        bigquery.ScalarQueryParameter("estagio", "STRING", estagio),
        bigquery.ScalarQueryParameter("codigo_total_geral", "STRING", CODIGO_TOTAL_GERAL),
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]

    filtro_funcoes = ""
    if funcoes:
        filtro_funcoes = "AND conta_bd IN UNNEST(@funcoes)"
        query_parameters.append(bigquery.ArrayQueryParameter("funcoes", "STRING", funcoes))

    query = QUERY_TEMPLATE.format(filtro_funcoes=filtro_funcoes)
    return executar(client, query, query_parameters, max_gb, "despesas por função")


def checar_funcoes(df: pd.DataFrame) -> None:
    anos = sorted(df["ano"].unique())
    resumo = (
        df.groupby("funcao")["ano"]
        .agg(primeiro="min", ultimo="max", n_anos="nunique")
        .reset_index()
        .sort_values(["primeiro", "funcao"])
    )
    print(f"\nFunções por primeiro/último ano (total de {len(anos)} anos: {anos[0]}-{anos[-1]}):")
    print(resumo.to_string(index=False))
    parciais = resumo[resumo["n_anos"] < len(anos)]
    if not parciais.empty:
        print(f"\n[AVISO] {len(parciais)} funções não aparecem em todos os anos (mudança de "
              "classificação funcional ou função sem gasto). Não comparar entre períodos sem "
              "tabela de equivalência:", file=sys.stderr)
        for _, r in parciais.iterrows():
            print(f"   {r['funcao']}: {int(r['primeiro'])}-{int(r['ultimo'])} ({int(r['n_anos'])} anos)",
                  file=sys.stderr)

    ufs = df.groupby("ano")["uf"].nunique()
    if (ufs != 27).any():
        print(f"[AVISO] Anos com número de UFs diferente de 27: {ufs[ufs != 27].to_dict()}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(
        description="ETL Despesas por Função (todas, ou uma lista específica) por UF via Base dos Dados"
    )
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2004)
    parser.add_argument("--ano-fim", type=int, default=2025)
    parser.add_argument(
        "--estagio",
        default="Despesas Liquidadas",
        help="Fase da despesa (padrão: Despesas Liquidadas)",
    )
    parser.add_argument(
        "--funcoes",
        default=None,
        help="Lista de funções separadas por vírgula (ex: 'Saúde,Educação'). Se omitido, traz TODAS.",
    )
    parser.add_argument("--max-gb", type=float, default=50.0,
                        help="Aborta se a estimativa de uma consulta passar deste volume (GB)")
    args = parser.parse_args()

    funcoes = [f.strip() for f in args.funcoes.split(",")] if args.funcoes else None
    client = criar_cliente(args.credenciais, args.project)

    cobertura = mapear_cobertura(client, args.ano_inicio, args.ano_fim, args.estagio, args.max_gb)
    if cobertura.empty:
        print("[AVISO] A fonte não tem dado nesse intervalo/fase. Confira ano e --estagio.", file=sys.stderr)
        sys.exit(1)
    primeiro, ultimo = int(cobertura["ano"].min()), int(cobertura["ano"].max())
    print(f"[INFO] A fonte tem dado de {primeiro} a {ultimo} neste intervalo; extraindo esse período.")

    df = buscar_despesas_funcao(client, primeiro, ultimo, args.estagio, funcoes, args.max_gb)
    if not df.empty:
        salvar_csv(df, "despesas_funcao_uf.csv")
        checar_funcoes(df)
        print(df.head(10).to_string(index=False))
    else:
        print("[AVISO] Nenhum dado retornado. Confira ano/estagio/funções.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
