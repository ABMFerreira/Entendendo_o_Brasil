import glob
import os
import pandas as pd

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
COLS_ANO = ["ano", "year", "periodo", "período"]
COLS_UF = ["sigla_uf", "uf", "cod_uf", "id_uf", "estado", "uf_codigo"]


def achar(colunas, candidatas):
    baixas = {c.lower(): c for c in colunas}
    for cand in candidatas:
        if cand in baixas:
            return baixas[cand]
    return None


for caminho in sorted(glob.glob(os.path.join(DATA, "*.csv"))):
    nome = os.path.basename(caminho)
    try:
        df = pd.read_csv(caminho)
    except Exception as e:
        print(f"\n== {nome}: erro ao ler ({e})")
        continue

    col_ano = achar(df.columns, COLS_ANO)
    col_uf = achar(df.columns, COLS_UF)
    print(f"\n== {nome}  ({len(df)} linhas)")
    if not col_ano:
        print("   colunas:", list(df.columns))
        continue

    anos = pd.to_numeric(df[col_ano], errors="coerce").dropna().astype(int)
    print(f"   anos: {anos.min()} a {anos.max()}  ({anos.nunique()} anos distintos)")
    if col_uf:
        por_ano = df.assign(_a=anos).groupby("_a")[col_uf].nunique()
        incompletos = por_ano[por_ano < 27]
        print(f"   UFs por ano: min {por_ano.min()}, max {por_ano.max()}")
        if len(incompletos):
            print("   anos com menos de 27 UFs:", dict(incompletos))
    else:
        print("   (coluna de UF não detectada) colunas:", list(df.columns))