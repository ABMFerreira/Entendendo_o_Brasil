"""
ETL — indicadores macroeconômicos nacionais (Banco Central do Brasil, API SGS, pública e sem credencial)

Séries (código SGS):
    433    IPCA, variação mensal (%)                      -> ipca_anual (acumulado do ano) e deflator
    4390   Taxa Selic acumulada no mês (%)                -> selic_acumulada_ano
    432    Meta da taxa Selic definida pelo Copom (% a.a.) -> selic_meta_fim_ano (último valor do ano)
    13762  Dívida bruta do governo geral (% do PIB)       -> dbgg_pib (valor de dezembro)
    4513   Dívida líquida do setor público (% do PIB)     -> dlsp_pib (valor de dezembro)
Derivada:
    selic_real_ex_post = (1 + Selic acumulada do ano) / (1 + IPCA do ano) - 1

Os códigos SGS vêm de memória: o relatório imprime o último valor de cada série e uma referência aproximada
para você conferir (IPCA e Selic acumulada são bem conhecidos). Se algo destoar, avise antes de carregar.

Uso (pasta etl):
    python bcb_macro.py
    python bcb_macro.py --ano-inicio 2002 --ano-fim 2025

Saídas (data/):
    bcb_macro_anual.csv     — id_indicador, ano, valor, unidade, nota
    bcb_deflator_ipca.csv   — ano, indice_medio, ano_base   (para dim_deflator_ipca)
    relatorio_bcb_macro.txt (pasta etl)
"""
import argparse
import sys
import time
from pathlib import Path

import pandas as pd
import requests

from common import salvar_csv

API = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{}/dados"
RELATORIO = Path(__file__).resolve().parent / "relatorio_bcb_macro.txt"
ANO_BASE_DEFLATOR = 2025

# referências aproximadas, só para conferência visual (não são usadas nos cálculos)
REF_IPCA = {2019: 4.31, 2020: 4.52, 2021: 10.06, 2022: 5.79, 2023: 4.62, 2024: 4.83}
REF_SELIC_ACUM = {2019: 5.96, 2020: 2.76, 2021: 4.42, 2022: 12.39, 2023: 13.04, 2024: 10.88}

_log = []


def log(msg=""):
    print(msg)
    _log.append(msg)


def get(url, params, tentativas=6):
    ultimo = None
    for i in range(tentativas):
        try:
            r = requests.get(url, params=params, timeout=(20, 120),
                             headers={"User-Agent": "entendendo-o-brasil/1.0"})
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            ultimo = e
            espera = 5 * (i + 1)
            print(f"   tentativa {i + 1}/{tentativas} falhou ({type(e).__name__}); aguardando {espera}s")
            time.sleep(espera)
    raise RuntimeError(f"Falha após {tentativas} tentativas: {ultimo}")


def serie(codigo, ano_ini, ano_fim):
    """Baixa a série em janelas de 10 anos (limite da API) e devolve DataFrame data/valor."""
    partes = []
    for ini in range(ano_ini, ano_fim + 1, 10):
        fim = min(ini + 9, ano_fim)
        d = get(API.format(codigo), {"formato": "json", "dataInicial": f"01/01/{ini}",
                                     "dataFinal": f"31/12/{fim}"})
        if d:
            partes.append(pd.DataFrame(d))
    if not partes:
        return pd.DataFrame(columns=["data", "valor"])
    df = pd.concat(partes, ignore_index=True).drop_duplicates()
    df["data"] = pd.to_datetime(df["data"], format="%d/%m/%Y")
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")
    return df.dropna(subset=["valor"]).sort_values("data").reset_index(drop=True)


def acumulado_anual(df):
    """Composição dos 12 meses; só anos com 12 observações."""
    g = df.assign(ano=df["data"].dt.year).groupby("ano")["valor"]
    out = g.apply(lambda s: ((1 + s / 100).prod() - 1) * 100 if len(s) == 12 else None).dropna()
    return out


def ultimo_do_ano(df, mes_minimo=None):
    d = df.assign(ano=df["data"].dt.year, mes=df["data"].dt.month)
    d = d.sort_values("data").groupby("ano").tail(1)
    if mes_minimo:
        d = d[d["mes"] >= mes_minimo]
    return d.set_index("ano")["valor"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ano-inicio", type=int, default=2002)
    ap.add_argument("--ano-fim", type=int, default=2025)
    a = ap.parse_args()

    linhas = []

    def add(id_ind, s, unidade, nota=""):
        for ano, v in s.items():
            linhas.append({"id_indicador": id_ind, "ano": int(ano), "valor": round(float(v), 4),
                           "unidade": unidade, "nota": nota})

    falhas = []

    def baixar(nome, codigo):
        try:
            df = serie(codigo, a.ano_inicio, a.ano_fim)
            log(f"SGS {codigo} ({nome}): {len(df)} observações, {df['data'].min():%Y-%m} a {df['data'].max():%Y-%m}")
            return df
        except Exception as e:  # noqa: BLE001
            falhas.append(f"{nome} (SGS {codigo}): {e}")
            return pd.DataFrame(columns=["data", "valor"])

    ipca_m = baixar("IPCA mensal", 433)
    selic_m = baixar("Selic acumulada no mês", 4390)
    meta = baixar("Meta Selic", 432)
    dbgg = baixar("DBGG % PIB", 13762)
    dlsp = baixar("DLSP % PIB", 4513)

    ipca = acumulado_anual(ipca_m) if len(ipca_m) else pd.Series(dtype=float)
    selic = acumulado_anual(selic_m) if len(selic_m) else pd.Series(dtype=float)
    add("ipca_anual", ipca, "% a.a.", "IPCA acumulado de janeiro a dezembro")
    add("selic_acumulada_ano", selic, "% a.a.", "Selic efetiva acumulada no ano")
    if len(meta):
        add("selic_meta_fim_ano", ultimo_do_ano(meta), "% a.a.", "Meta Selic vigente no último dia com dado do ano")
    comuns = ipca.index.intersection(selic.index)
    if len(comuns):
        real = ((1 + selic[comuns] / 100) / (1 + ipca[comuns] / 100) - 1) * 100
        add("selic_real_ex_post", real, "% a.a.", "Selic acumulada no ano deflacionada pelo IPCA do mesmo ano (ex-post)")
    if len(dbgg):
        add("dbgg_pib", ultimo_do_ano(dbgg, 12), "% do PIB", "Dívida bruta do governo geral, valor de dezembro (metodologia BCB)")
    if len(dlsp):
        add("dlsp_pib", ultimo_do_ano(dlsp, 12), "% do PIB", "Dívida líquida do setor público, valor de dezembro")

    # deflator: índice encadeado a partir das variações mensais, média anual, re-base no ano_base
    if len(ipca_m):
        idx = (1 + ipca_m["valor"] / 100).cumprod()
        d = pd.DataFrame({"ano": ipca_m["data"].dt.year, "indice": idx})
        med = d.groupby("ano")["indice"].agg(["mean", "count"])
        med = med[med["count"] == 12]["mean"]
        if ANO_BASE_DEFLATOR in med.index:
            med = med / med[ANO_BASE_DEFLATOR] * 100
        else:
            log(f"[AVISO] Ano-base {ANO_BASE_DEFLATOR} sem 12 meses de IPCA; deflator fica na base do primeiro mês.")
        defl = pd.DataFrame({"ano": med.index.astype(int), "indice_medio": med.round(6).values,
                             "ano_base": ANO_BASE_DEFLATOR})
        salvar_csv(defl, "bcb_deflator_ipca.csv")

    if not linhas:
        log("Nada foi baixado.")
        sys.exit(1)
    out = pd.DataFrame(linhas).sort_values(["id_indicador", "ano"])
    salvar_csv(out, "bcb_macro_anual.csv")

    log("\nResumo por indicador:")
    for k, g in out.groupby("id_indicador"):
        log(f"  {k:22s} {int(g['ano'].min())}-{int(g['ano'].max())}  ({len(g)} anos)  último: {g.iloc[-1]['valor']:.2f}")

    log("\nConferência com valores publicados (aprox.):")
    for nome, ref in (("ipca_anual", REF_IPCA), ("selic_acumulada_ano", REF_SELIC_ACUM)):
        g = out[out.id_indicador == nome].set_index("ano")["valor"]
        for ano, r in ref.items():
            if ano in g.index:
                log(f"  {nome:22s} {ano}: calculado {g[ano]:.2f} | referência {r:.2f}"
                    + ("" if abs(g[ano] - r) < 0.15 else "   <-- CONFERIR"))
    if falhas:
        log("\n[AVISO] Séries que NÃO foram baixadas (rode de novo):")
        for f in falhas:
            log("  - " + f)
    RELATORIO.write_text("\n".join(_log), encoding="utf-8")
    print(f"\n[OK] Relatório gravado em {RELATORIO.name}")


if __name__ == "__main__":
    main()
