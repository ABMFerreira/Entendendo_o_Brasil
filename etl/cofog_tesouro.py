"""
ETL — despesa do GOVERNO GERAL por função (COFOG), publicada pelo Tesouro Nacional (já consolidada)

Entrada: a planilha "COFOG General Government" baixada do Tesouro Nacional
         (https://www.gov.br/tesouronacional/en/fiscal-policy/harmonized-fiscal-statistics).
Coloque o .xlsx na pasta data/ (qualquer nome que contenha "COFOG"). Usa as abas:
    1.5    R$ milhões correntes, governo geral consolidado (União + estados + municípios, sem dupla contagem)
    1.5.a  % do PIB
    1.5.b  R$ milhões constantes (IPCA)

A consolidação (eliminação das transferências entre esferas) é do próprio Tesouro; aqui só lemos o resultado.

Uso (pasta etl):
    python cofog_tesouro.py

Saída: data/cofog_governo_geral_brasil.csv
    cod_cofog (TOTAL, 01..10, 03.1...), nome_en, nivel (total|grupo|subgrupo), ano,
    valor_rs_mi_correntes, valor_rs_mi_constantes, pct_pib
Relatório: relatorio_cofog.txt (pasta etl)
"""
import sys
from pathlib import Path

import openpyxl
import pandas as pd

from common import DATA_DIR, salvar_csv

RELATORIO = Path(__file__).resolve().parent / "relatorio_cofog.txt"
_log = []


def log(t=""):
    print(t)
    _log.append(t)


def cod_cofog(c):
    """7 -> TOTAL; 703 -> 03; 710 -> 10; 7031 -> 03.1; 7101 -> 10.1"""
    s = str(c).strip()
    if s.endswith(".0"):
        s = s[:-2]
    if s == "7":
        return "TOTAL", "total"
    if not s.isdigit() or not s.startswith("7"):
        return None, None
    resto = s[1:]
    if len(resto) == 2:
        return resto, "grupo"
    if len(resto) == 3:
        return f"{resto[:2]}.{resto[2]}", "subgrupo"
    return None, None


def ler_aba(wb, nome):
    rows = list(wb[nome].iter_rows(values_only=True))
    cab = next(r for r in rows if sum(isinstance(c, (int, float)) and 1990 < c < 2100 for c in r[2:]) >= 5)
    colunas = {j: int(c) for j, c in enumerate(cab) if j >= 2 and isinstance(c, (int, float)) and 1990 < c < 2100}
    out = []
    for r in rows:
        cod, nivel = cod_cofog(r[0]) if r[0] is not None else (None, None)
        if cod is None:
            continue
        for j, ano in colunas.items():
            v = r[j]
            if isinstance(v, (int, float)):
                out.append({"cod_cofog": cod, "nome_en": str(r[1]).strip(), "nivel": nivel, "ano": ano, "valor": float(v)})
    return pd.DataFrame(out).drop_duplicates(["cod_cofog", "ano"], keep="first")


def main():
    arqs = [p for p in DATA_DIR.glob("*.xlsx") if "cofog" in p.name.lower()]
    if not arqs:
        print(f"[ERRO] Nenhum .xlsx com 'COFOG' no nome em {DATA_DIR}.", file=sys.stderr)
        sys.exit(1)
    wb = openpyxl.load_workbook(arqs[0], read_only=True, data_only=True)
    log(f"Arquivo: {arqs[0].name}")
    cor = ler_aba(wb, "1.5").rename(columns={"valor": "valor_rs_mi_correntes"})
    pib = ler_aba(wb, "1.5.a")[["cod_cofog", "ano", "valor"]].rename(columns={"valor": "pct_pib"})
    con = ler_aba(wb, "1.5.b")[["cod_cofog", "ano", "valor"]].rename(columns={"valor": "valor_rs_mi_constantes"})
    df = cor.merge(pib, on=["cod_cofog", "ano"], how="left").merge(con, on=["cod_cofog", "ano"], how="left")
    df = df.sort_values(["cod_cofog", "ano"])

    # conferências
    grupos = df[df["nivel"] == "grupo"].groupby("ano")["valor_rs_mi_correntes"].sum()
    total = df[df["cod_cofog"] == "TOTAL"].set_index("ano")["valor_rs_mi_correntes"]
    dif = (grupos - total).abs() / total
    log(f"Anos: {int(df['ano'].min())}-{int(df['ano'].max())} | funções (grupos): {df[df['nivel'] == 'grupo']['cod_cofog'].nunique()} "
        f"| subgrupos: {df[df['nivel'] == 'subgrupo']['cod_cofog'].nunique()}")
    log(f"Soma dos 10 grupos vs total: maior diferença relativa {dif.max():.2%} (deve ser ~0)")
    if dif.max() > 0.005:
        log("[AVISO] A soma das funções não bate com o total; conferir a planilha.")
    u = int(df["ano"].max())
    log(f"\nGoverno geral em {u} (% do PIB e R$ bilhões correntes):")
    for cod in ["TOTAL", "01", "02", "03", "03.1", "03.3", "03.4", "04", "05", "06", "07", "08", "09", "10"]:
        l = df[(df["cod_cofog"] == cod) & (df["ano"] == u)]
        if len(l):
            l = l.iloc[0]
            log(f"  {cod:6s} {l['nome_en'][:44]:44s} {l['pct_pib'] * 100:6.2f}% PIB  {l['valor_rs_mi_correntes'] / 1000:9.1f} bi")
    salvar_csv(df[["cod_cofog", "nome_en", "nivel", "ano", "valor_rs_mi_correntes", "valor_rs_mi_constantes", "pct_pib"]],
               "cofog_governo_geral_brasil.csv")
    RELATORIO.write_text("\n".join(_log), encoding="utf-8")
    print(f"\n[OK] Relatório gravado em {RELATORIO.name}")


if __name__ == "__main__":
    main()
