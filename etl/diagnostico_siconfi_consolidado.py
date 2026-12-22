"""
diagnostico_siconfi_consolidado.py

Objetivo: decidir como calcular o GASTO PÚBLICO TOTAL DO BRASIL (União + estados + municípios) por função
(saúde, educação, segurança pública...) para comparar com outros países. Nada é gravado em data/.

A fonte é o dataset basedosdados.br_me_siconfi, que já tem as três esferas:
    brasil_despesas_funcao (União), uf_despesas_funcao (estados), municipio_despesas_funcao (municípios)

PARTE A — estrutura: valores distintos de estágio e padrões de código de conta em cada tabela.
PARTE B — totais por função (2023) em cada esfera; confere se os códigos 3.06 / 3.10 / 3.12 são mesmo
          Segurança Pública / Saúde / Educação.
PARTE C — cobertura dos municípios por ano (quantos municípios entregaram) e totais por esfera e ano
          para as 3 funções; mostra se a soma das esferas dá ordens de grandeza plausíveis.
PARTE D — risco de DUPLA CONTAGEM: parte do gasto da União em saúde/educação é transferida a estados e
          municípios, que a gastam e registram de novo. Lista as subfunções de saúde da União e as contas
          de transferência em despesas orçamentárias para ver se dá para descontar.

Uso (a partir da pasta etl; bq_utils.py na mesma pasta):
    python diagnostico_siconfi_consolidado.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID

Opções: --max-gb 20 (limite por consulta)   --ano 2023
Saída: terminal + diagnostico_siconfi_consolidado.txt
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar

DS = "basedosdados.br_me_siconfi"
TABELAS = {"União": "brasil_despesas_funcao", "Estados": "uf_despesas_funcao", "Municípios": "municipio_despesas_funcao"}
FUNCOES_REGEX = r"(?i)(sa[úu]de|educa[çc][ãa]o|seguran[çc]a p[úu]blica)"
LINHAS = []


def log(t=""):
    print(t)
    LINHAS.append(str(t))


def mostrar(df, n=60):
    with pd.option_context("display.max_columns", None, "display.width", 220, "display.max_colwidth", 60,
                           "display.float_format", "{:,.0f}".format):
        log(df.head(n).to_string(index=False))
    if len(df) > n:
        log(f"... (+{len(df) - n} linhas)")


def rodar(client, sql, params, max_gb, rotulo):
    try:
        return executar(client, sql, params, max_gb, rotulo)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        log(f"  [ERRO] {rotulo}: {type(e).__name__}: {str(e)[:300]}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--credenciais", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--max-gb", type=float, default=20.0)
    ap.add_argument("--ano", type=int, default=2023)
    a = ap.parse_args()
    client = criar_cliente(a.credenciais, a.project)
    p_ano = bigquery.ScalarQueryParameter("ano", "INT64", a.ano)

    log("=== PARTE A — estrutura ===")
    for esfera, t in TABELAS.items():
        log(f"\n[{esfera}] {DS}.{t}")
        df = rodar(client, f"SELECT estagio_bd, COUNT(*) linhas, MIN(ano) ano_min, MAX(ano) ano_max "
                           f"FROM `{DS}.{t}` GROUP BY estagio_bd ORDER BY linhas DESC", [], a.max_gb, f"A-estagios {esfera}")
        if df is not None:
            mostrar(df)
        df = rodar(client, f"SELECT LENGTH(id_conta_bd) tam, COUNT(DISTINCT id_conta_bd) contas, MIN(id_conta_bd) exemplo_min, "
                           f"MAX(id_conta_bd) exemplo_max FROM `{DS}.{t}` WHERE ano = @ano GROUP BY tam ORDER BY tam",
                   [p_ano], a.max_gb, f"A-codigos {esfera}")
        if df is not None:
            mostrar(df)

    log(f"\n=== PARTE B — totais por função em {a.ano} (Despesas Liquidadas) ===")
    p_est = bigquery.ScalarQueryParameter("est", "STRING", "Despesas Liquidadas")
    for esfera, t in TABELAS.items():
        log(f"\n[{esfera}] funções (id_conta_bd 3.NN.000), R$")
        df = rodar(client, f"SELECT id_conta_bd, conta_bd, SUM(valor) valor FROM `{DS}.{t}` "
                           f"WHERE ano = @ano AND estagio_bd = @est AND id_conta_bd LIKE '3.__.000' "
                           f"GROUP BY id_conta_bd, conta_bd ORDER BY id_conta_bd", [p_ano, p_est], a.max_gb, f"B {esfera}")
        if df is not None:
            mostrar(df, 40)
        df = rodar(client, f"SELECT id_conta_bd, conta_bd, SUM(valor) valor FROM `{DS}.{t}` "
                           f"WHERE ano = @ano AND estagio_bd = @est AND id_conta_bd IN ('3.00.000', '3.99.000') "
                           f"GROUP BY id_conta_bd, conta_bd", [p_ano, p_est], a.max_gb, f"B-total {esfera}")
        if df is not None and len(df):
            log("  totais gerais:")
            mostrar(df)

    log("\n=== PARTE C — Saúde, Educação e Segurança por esfera e ano (R$ bilhões) e cobertura de municípios ===")
    partes = []
    for esfera, t in TABELAS.items():
        mun = ", COUNT(DISTINCT id_municipio) AS municipios" if esfera == "Municípios" else ", NULL AS municipios"
        partes.append(f"SELECT '{esfera}' esfera, ano, conta_bd, SUM(valor)/1e9 bi{mun} FROM `{DS}.{t}` "
                      f"WHERE estagio_bd = @est AND id_conta_bd LIKE '3.__.000' AND REGEXP_CONTAINS(conta_bd, r'{FUNCOES_REGEX}') "
                      f"AND ano >= 2013 GROUP BY esfera, ano, conta_bd")
    df = rodar(client, " UNION ALL ".join(partes), [p_est], a.max_gb, "C")
    if df is not None:
        df["conta_bd"] = df["conta_bd"].astype(str)
        for fn, g in df.groupby("conta_bd"):
            log(f"\n{fn}")
            pv = g.pivot_table(index="ano", columns="esfera", values="bi", aggfunc="sum")
            pv["Soma"] = pv.sum(axis=1)
            if "Municípios" in g["esfera"].values:
                pv["n_municipios"] = g[g["esfera"] == "Municípios"].set_index("ano")["municipios"]
            with pd.option_context("display.width", 200, "display.float_format", "{:,.1f}".format):
                log(pv.to_string())

    log("\n=== PARTE D — dupla contagem (transferências União -> estados/municípios) ===")
    df = rodar(client, f"SELECT id_conta_bd, conta_bd, SUM(valor)/1e9 bi FROM `{DS}.brasil_despesas_funcao` "
                       f"WHERE ano = @ano AND estagio_bd = @est AND id_conta_bd LIKE '3.10.%' GROUP BY id_conta_bd, conta_bd "
                       f"ORDER BY id_conta_bd", [p_ano, p_est], a.max_gb, "D-saude União")
    if df is not None:
        log(f"\nUnião — subfunções de Saúde (R$ bi, {a.ano}):")
        mostrar(df, 40)
    df = rodar(client, f"SELECT id_conta_bd, conta_bd, SUM(valor)/1e9 bi FROM `{DS}.brasil_despesas_orcamentarias` "
                       f"WHERE ano = @ano AND estagio_bd = @est GROUP BY id_conta_bd, conta_bd ORDER BY bi DESC",
               [p_ano, p_est], a.max_gb, "D-orcamentarias União")
    if df is not None:
        log(f"\nUnião — despesas orçamentárias por conta, maiores primeiro (R$ bi, {a.ano}); procure 'Transferências':")
        mostrar(df, 45)
        t = df[df["conta_bd"].astype(str).str.contains("ransfer", case=False)]
        if len(t):
            log("\n  contas com 'Transfer':")
            mostrar(t, 20)

    Path(__file__).resolve().parent.joinpath("diagnostico_siconfi_consolidado.txt").write_text("\n".join(LINHAS), encoding="utf-8")
    print("\n[OK] Saída gravada em diagnostico_siconfi_consolidado.txt")


if __name__ == "__main__":
    main()
