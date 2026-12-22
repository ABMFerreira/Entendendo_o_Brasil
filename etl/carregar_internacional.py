"""
carregar_internacional.py — carrega a comparação internacional (CSVs do bancomundial_comparacao.py) no Supabase

Lê data/bm_paises.csv, data/bm_indicadores_intl.csv e data/bm_comparacao_internacional.csv e grava em
dim_pais, dim_indicador_internacional e fato_comparacao_internacional.
Pré-requisitos: sql/001_modelo_v2.sql e sql/002_internacional_dimensao.sql rodados; carregar_modelo_v2.py já
executado (id_indicador_br referencia dim_indicador_v2).
Idempotente: numa transação, apaga as séries carregadas e reinsere; se algo falhar, nada muda.

Uso (pasta etl):
    python carregar_internacional.py --dry-run
    python carregar_internacional.py
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from common import DATA_DIR

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def ler(nome):
    caminho = DATA_DIR / nome
    if not caminho.exists():
        print(f"[ERRO] {caminho} não encontrado; rode bancomundial_comparacao.py primeiro.", file=sys.stderr)
        sys.exit(1)
    return pd.read_csv(caminho)


def limpar(df):
    d = df.astype(object)
    return d.where(d.notna(), None)


def registros(df):
    return [tuple(r) for r in limpar(df).itertuples(index=False, name=None)]


def upsert(cur, tabela, df, chaves):
    from psycopg2.extras import execute_values
    cols = list(df.columns)
    upd = [c for c in cols if c not in chaves]
    acao = "update set " + ", ".join(f"{c} = excluded.{c}" for c in upd) if upd else "nothing"
    execute_values(cur, f"insert into {tabela} ({', '.join(cols)}) values %s on conflict ({', '.join(chaves)}) do {acao}",
                   registros(df), page_size=2000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--prefixo", default="bm", help="prefixo dos CSV em data/ (bm = Banco Mundial; fmi = FMI)")
    args = ap.parse_args()
    pf = args.prefixo

    paises = ler(f"{pf}_paises.csv")[["cod_pais", "nome", "tipo", "grupo"]]
    ind = ler(f"{pf}_indicadores_intl.csv")
    val = ler(f"{pf}_comparacao_internacional.csv")
    ind["sentido"] = ind["sentido"].map(lambda x: None if pd.isna(x) else int(x))
    ind = ind[["id_ind_intl", "fonte", "codigo_fonte", "nome", "unidade", "sentido", "id_indicador_br", "id_dimensao",
               "nota_comparabilidade"]]
    val = val[val["id_ind_intl"].isin(ind["id_ind_intl"]) & val["cod_pais"].isin(paises["cod_pais"])].dropna(subset=["valor"])
    val["ano"] = val["ano"].astype(int)
    dup = val.duplicated(["id_ind_intl", "cod_pais", "ano"], keep="last")
    if dup.any():
        print(f"[AVISO] {int(dup.sum())} linhas duplicadas; mantida a última.")
        val = val[~dup]

    print(f"dim_pais: {len(paises)} | dim_indicador_internacional: {len(ind)} | fato_comparacao_internacional: {len(val)}")
    res = val.groupby("id_ind_intl").agg(linhas=("valor", "size"), paises=("cod_pais", "nunique"),
                                         ano_min=("ano", "min"), ano_max=("ano", "max"))
    print(res.to_string())
    if args.dry_run:
        print("\n[DRY RUN] Nada foi escrito no Supabase.")
        return

    import psycopg2
    from dotenv import load_dotenv
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    url = os.getenv("SUPABASE_DB_URL")
    if not url or "SUA_SENHA" in url:
        print(f"[ERRO] SUPABASE_DB_URL não configurada (arquivo esperado: {ENV_PATH}).", file=sys.stderr)
        sys.exit(1)
    conn = psycopg2.connect(url)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("select id_indicador from dim_indicador_v2")
                existentes = {r[0] for r in cur.fetchall()}
                sem = ind[ind["id_indicador_br"].notna() & ~ind["id_indicador_br"].isin(existentes)]
                if len(sem):
                    print(f"[AVISO] id_indicador_br inexistente em dim_indicador_v2 (ficará vazio): {sem['id_ind_intl'].tolist()}")
                    ind.loc[sem.index, "id_indicador_br"] = None
                upsert(cur, "dim_pais", paises, ["cod_pais"])
                upsert(cur, "dim_indicador_internacional", ind, ["id_ind_intl"])
                cur.execute("delete from fato_comparacao_internacional where id_ind_intl = any(%s)",
                            (ind["id_ind_intl"].tolist(),))
                upsert(cur, "fato_comparacao_internacional", val, ["id_ind_intl", "cod_pais", "ano"])
        print("[OK] Carga concluída (uma transação).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
