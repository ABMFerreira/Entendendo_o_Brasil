"""
ETL — Indicador 5 (parte 1/2): Taxa de Desocupação por Estado

Fonte: IBGE/SIDRA, tabela 4099 (PNAD Contínua Trimestral — taxas de desocupação e de
subutilização, total), variável 4099. Nível territorial N3 (Estado).

Por que a 4099 e não a 6396: a tabela 6396 (por sexo) e a 4095 (por nível de instrução)
estão VAZIAS ('...') para as 27 UFs de 2020T2 a 2022T1 (confirmado em
diagnostico_desocupacao.py), o que deixava 2021 inteiro sem dado. A tabela 4099 não tem
classificação, traz o total e vem completa em todos os trimestres desde 2012T1. Nos trimestres
em que as três têm valor, os números coincidem (conferido para São Paulo em 2019).

Metodologia: a tabela é trimestral (formato de período AAAAQQ, ex: '201501'
= 1º trimestre de 2015). Calculamos a MÉDIA DOS TRIMESTRES de cada ano
como "taxa de desocupação anual" — evita escolher arbitrariamente um
trimestre (ex.: só o 4º) como representativo do ano inteiro.

Mudança em relação à versão anterior: em vez de pedir um intervalo ("201201-202504"),
o script lista os períodos que a API realmente tem para a tabela, filtra os anos
pedidos e solicita essa lista explícita. Também imprime quantos períodos existem por
ano e avisa se algum ano pedido não existe ou está incompleto (a versão anterior
perdia o ano de 2021 sem avisar).

Uso:
    python ibge_taxa_desocupacao.py --anos 2012-2025

Saída: data/taxa_desocupacao_uf.csv
Colunas: ano, cod_uf, uf, taxa_desocupacao_media_anual, trimestres_disponiveis
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import requests

from common import salvar_csv

TABELA = "4099"
VARIAVEL = "4099"

BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
BASE_URL = f"{BASE}/{TABELA}/periodos/{{periodos}}/variaveis/{VARIAVEL}"

VALORES_VAZIOS = ("-", "...", "X", "..")


def _get(url: str, params: dict = None):
    resp = requests.get(url, params=params, timeout=90)
    if resp.status_code != 200:
        print(f"[ERRO] HTTP {resp.status_code} ao consultar {resp.url}", file=sys.stderr)
        print(f"[ERRO] Corpo da resposta: {resp.text[:500]}", file=sys.stderr)
        resp.raise_for_status()
    return resp.json()


def periodos_disponiveis(ano_inicio: int, ano_fim: int) -> list:
    todos = [str(p["id"]) for p in _get(f"{BASE}/{TABELA}/periodos")]
    escolhidos = [p for p in todos if ano_inicio <= int(p[:4]) <= ano_fim]

    contagem = Counter(p[:4] for p in escolhidos)
    print("Períodos disponíveis na API por ano (tabela %s):" % TABELA)
    for ano in range(ano_inicio, ano_fim + 1):
        n = contagem.get(str(ano), 0)
        marca = "" if n else "   <-- NENHUM PERÍODO"
        print(f"  {ano}: {n}{marca}")
    return escolhidos


def buscar_taxa_desocupacao(ano_inicio: int, ano_fim: int) -> pd.DataFrame:
    periodos = periodos_disponiveis(ano_inicio, ano_fim)
    if not periodos:
        print("[AVISO] Nenhum período disponível no intervalo pedido.", file=sys.stderr)
        return pd.DataFrame()

    url = BASE_URL.format(periodos="|".join(periodos))
    params = {"localidades": "N3[all]"}
    dados = _get(url, params)

    registros = []
    for variavel_bloco in dados:
        for resultado in variavel_bloco.get("resultados", []):
            for serie in resultado.get("series", []):
                localidade = serie["localidade"]
                cod_uf = localidade["id"]
                nome_uf = localidade["nome"]
                for periodo, valor in serie["serie"].items():
                    if valor in VALORES_VAZIOS:
                        continue
                    registros.append(
                        {
                            "ano": int(periodo[:4]),
                            "trimestre": int(periodo[4:6]),
                            "cod_uf": cod_uf,
                            "uf": nome_uf,
                            "taxa_desocupacao": float(valor),
                        }
                    )

    df_trimestral = pd.DataFrame(registros)
    if df_trimestral.empty:
        print("[AVISO] Nenhum registro retornado.", file=sys.stderr)
        return df_trimestral

    # Diagnóstico: períodos pedidos vs. períodos que vieram com valor
    pedidos = Counter(p[:4] for p in periodos)
    vieram = df_trimestral.groupby("ano")["trimestre"].nunique().to_dict()
    for ano_txt, n_pedidos in sorted(pedidos.items()):
        n_vieram = vieram.get(int(ano_txt), 0)
        if n_vieram < n_pedidos:
            print(f"[AVISO] {ano_txt}: {n_pedidos} períodos pedidos, {n_vieram} vieram com valor.",
                  file=sys.stderr)

    df_anual = (
        df_trimestral.groupby(["ano", "cod_uf", "uf"])
        .agg(
            taxa_desocupacao_media_anual=("taxa_desocupacao", "mean"),
            trimestres_disponiveis=("taxa_desocupacao", "count"),
        )
        .reset_index()
    )

    anos_sem_dado = [a for a in range(ano_inicio, ano_fim + 1) if a not in set(df_anual["ano"])]
    if anos_sem_dado:
        print(f"[AVISO] Anos sem nenhum dado no resultado final: {anos_sem_dado}", file=sys.stderr)

    return df_anual.sort_values(["ano", "uf"]).reset_index(drop=True)


def main():
    parser = argparse.ArgumentParser(description="ETL Taxa de Desocupação por UF (IBGE/SIDRA)")
    parser.add_argument("--anos", default="2012-2025", help="Intervalo, ex: 2012-2025")
    args = parser.parse_args()
    ano_inicio, ano_fim = (int(a) for a in args.anos.split("-"))

    df = buscar_taxa_desocupacao(ano_inicio, ano_fim)
    if not df.empty:
        salvar_csv(df, "taxa_desocupacao_uf.csv")
        print(df.head(10).to_string(index=False))
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
