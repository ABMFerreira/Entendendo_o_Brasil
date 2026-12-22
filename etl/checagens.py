import pandas as pd

D = "../data/"

def col_ano(df):
    return next(c for c in df.columns if c.lower() in ("ano", "year"))

for arq, ini, fim in [("pib_per_capita_uf.csv", 2002, 2023),
                      ("taxa_desocupacao_uf.csv", 2012, 2025),
                      ("gini_uf.csv", 2012, 2025)]:
    df = pd.read_csv(D + arq)
    anos = set(df[col_ano(df)].astype(int))
    print(arq, "-> anos faltando:", sorted(set(range(ini, fim + 1)) - anos))

df = pd.read_csv(D + "emprego_formal_uf.csv")
print("\nemprego_formal colunas:", df.columns.tolist())
c = next(c for c in df.columns if c.lower() in ("sigla_uf", "uf", "cod_uf", "id_uf"))
print("valores distintos de UF:", sorted(df[c].astype(str).unique()))