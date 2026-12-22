"""
ETL — indicadores de fluxo escolar por UF (INEP, via Base dos Dados)

Fonte: basedosdados.br_inep_indicadores_educacionais.uf (2006-2024 no diagnóstico de 2026-11-25;
       9.021 linhas, 19 anos). Uma linha por ano x UF x localização x rede.

Indicadores (todos em %):
  taxa_abandono_ef / taxa_abandono_em        — menor é melhor
  tdi_ef / tdi_em                             — taxa de distorção idade-série; menor é melhor
  taxa_aprovacao_ef / taxa_aprovacao_em       — maior é melhor

O script mantém só localizacao = 'Total' (urbana + rural) e deixa TODAS as redes numa coluna 'rede'
(Total, Estadual, Municipal, Federal, Privada, conforme existirem), porque a escolha da rede (para
alinhar com o IDEB da rede estadual, por exemplo) é uma decisão do modelo de dados e não do ETL.
Antes de filtrar, imprime os valores distintos de localizacao e rede; se não houver um valor 'total'
em localizacao, para e mostra a lista.

Ressalvas (vão para dim_quebra_serie): em 2020 e 2021 os indicadores de aprovação e abandono foram
afetados pela pandemia (aprovação automática, ensino remoto, redes sem registro completo).

Requer: pip install google-cloud-bigquery db-dtypes pandas --user (bq_utils.py na mesma pasta)

Uso:
    python inep_fluxo_educacional.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID

Saída: data/inep_fluxo_uf.csv — ano, sigla_uf, rede, taxa_abandono_ef, taxa_abandono_em, tdi_ef, tdi_em,
       taxa_aprovacao_ef, taxa_aprovacao_em
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import ESTADOS_SIGLA, salvar_csv

TABELA = "basedosdados.br_inep_indicadores_educacionais.uf"
INDICADORES = ["taxa_abandono_ef", "taxa_abandono_em", "tdi_ef", "tdi_em", "taxa_aprovacao_ef", "taxa_aprovacao_em"]

QUERY = f"""
SELECT ano, sigla_uf, localizacao, rede, {", ".join(INDICADORES)}
FROM `{TABELA}`
WHERE ano BETWEEN @ano_inicio AND @ano_fim
ORDER BY ano, sigla_uf, localizacao, rede
"""


def main():
    parser = argparse.ArgumentParser(description="ETL fluxo escolar por UF (INEP)")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--ano-inicio", type=int, default=2006)
    parser.add_argument("--ano-fim", type=int, default=2024)
    parser.add_argument("--max-gb", type=float, default=5.0)
    args = parser.parse_args()

    client = criar_cliente(args.credenciais, args.project)
    params = [bigquery.ScalarQueryParameter("ano_inicio", "INT64", args.ano_inicio),
              bigquery.ScalarQueryParameter("ano_fim", "INT64", args.ano_fim)]
    df = executar(client, QUERY, params, args.max_gb, "INEP fluxo escolar")

    for col in ("localizacao", "rede"):
        print(f"\nValores de '{col}':")
        print(df[col].value_counts(dropna=False).to_string())

    total = df[df["localizacao"].astype(str).str.strip().str.lower() == "total"]
    if total.empty:
        print("[ERRO] Não há localizacao 'total'; ajuste o filtro com base na lista acima.", file=sys.stderr)
        sys.exit(1)
    df = total.drop(columns=["localizacao"])

    validas = set(ESTADOS_SIGLA.values())
    ruins = df[~df["sigla_uf"].isin(validas)]
    if not ruins.empty:
        print(f"[INFO] removidas {len(ruins)} linhas com UF inválida: {sorted(ruins['sigla_uf'].astype(str).unique())}")
        df = df[df["sigla_uf"].isin(validas)].copy()

    print("\nUFs por ano e rede (esperado 27; menos indica rede inexistente ou dado ausente):")
    cont = df.groupby(["rede", "ano"])["sigla_uf"].nunique().unstack("rede")
    print(cont.to_string())

    print("\nPercentual de valores vazios por indicador e rede:")
    vazios = df.groupby("rede")[INDICADORES].apply(lambda g: g.isna().mean() * 100).round(0)
    print(vazios.to_string())

    print("\nMediana entre as UFs por ano (rede com mais linhas), para conferir ordem de grandeza:")
    rede_ref = df["rede"].value_counts().idxmax()
    med = df[df["rede"] == rede_ref].groupby("ano")[INDICADORES].median().round(1)
    print(f"(rede = {rede_ref})")
    print(med.to_string())
    for col in INDICADORES:
        saltos = med[col].diff().abs()
        for ano in saltos[saltos > 4].index:
            print(f"[AVISO] {col}: salto de {saltos[ano]:.1f} p.p. na mediana em {ano} (2020-2021: efeito da pandemia)",
                  file=sys.stderr)

    salvar_csv(df[["ano", "sigla_uf", "rede"] + INDICADORES], "inep_fluxo_uf.csv")


if __name__ == "__main__":
    main()
