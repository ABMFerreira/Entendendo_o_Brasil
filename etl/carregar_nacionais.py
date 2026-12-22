"""
Carga dos indicadores NACIONAIS (só Brasil, cod_territorio = 'BR') no modelo v2 + deflator do IPCA.

Lê (pasta data/): bcb_macro_anual.csv e bcb_deflator_ipca.csv (gerados por bcb_macro.py).
Grava no Supabase, numa única transação:
    dim_indicador_v2        (papel 'diagnostico', niveis {pais}, dimensão economia)
    fato_indicador_v2       (cod_territorio 'BR'; apaga e regrava só estes indicadores)
    dim_deflator_ipca

Uso (pasta etl):
    python carregar_nacionais.py --dry-run
    python carregar_nacionais.py
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

from common import DATA_DIR

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"

# id, nome, sentido (1 maior é melhor, -1 menor é melhor, None sem juízo), unidade, casas, fonte, aviso
CAT = {
    "ipca_anual": ("Inflação (IPCA acumulado no ano)", -1, "% a.a.", 2, "IBGE/BCB (SGS 433)",
                   "IPCA de janeiro a dezembro. A série de inflação do Banco Mundial usa a média anual dos preços e pode diferir."),
    "selic_acumulada_ano": ("Selic efetiva acumulada no ano", None, "% a.a.", 2, "BCB (SGS 4390)", None),
    "selic_meta_fim_ano": ("Meta Selic no fim do ano", None, "% a.a.", 2, "BCB (SGS 432)", None),
    "selic_real_ex_post": ("Juro real ex-post (Selic do ano menos IPCA do ano)", None, "% a.a.", 2, "BCB (SGS 4390 e 433), cálculo próprio",
                           "Calculado com a inflação já ocorrida no mesmo ano; não é a taxa real esperada pelo mercado."),
    "dbgg_pib": ("Dívida bruta do governo geral", -1, "% do PIB", 1, "BCB (SGS 13762)",
                 "Metodologia do Banco Central; difere da usada pelo FMI. Série a partir de 2006."),
    "dlsp_pib": ("Dívida líquida do setor público", -1, "% do PIB", 1, "BCB (SGS 4513)", None),
}


def montar():
    m = pd.read_csv(DATA_DIR / "bcb_macro_anual.csv")
    m = m[m["id_indicador"].isin(CAT)]
    anos = m.groupby("id_indicador")["ano"].agg(["min", "max"])
    cat = pd.DataFrame([{
        "id_indicador": k, "nome": v[0], "id_dimensao": "economia", "papel": "diagnostico",
        "sentido": v[1], "unidade": v[2], "casas_decimais": v[3], "fonte": v[4], "periodicidade": "anual",
        "ano_inicio": int(anos.loc[k, "min"]), "ano_fim": int(anos.loc[k, "max"]),
        "niveis": ["pais"], "regra_agregacao": "nao_agregavel", "fator_escala": None,
        "descricao": "Indicador nacional de diagnóstico (sem recorte por UF).", "aviso": v[5],
        "comparavel_internacional": False,
    } for k, v in CAT.items() if k in anos.index])
    fato = pd.DataFrame({"id_indicador": m["id_indicador"], "cod_territorio": "BR", "ano": m["ano"].astype(int),
                         "detalhe": "", "valor": m["valor"], "numerador": None, "denominador": None,
                         "qualidade": "ok", "nota_qualidade": m["nota"]})
    defl = pd.read_csv(DATA_DIR / "bcb_deflator_ipca.csv")
    return cat, fato, defl


def reg(df):
    d = df.copy().astype(object)
    return [tuple(r) for r in d.where(d.notna(), None).itertuples(index=False, name=None)]


def up(cur, tabela, df, chaves):
    from psycopg2.extras import execute_values
    cols = list(df.columns)
    upd = [c for c in cols if c not in chaves]
    acao = "update set " + ", ".join(f"{c} = excluded.{c}" for c in upd) if upd else "nothing"
    execute_values(cur, f"insert into {tabela} ({', '.join(cols)}) values %s on conflict ({', '.join(chaves)}) do {acao}",
                   reg(df), page_size=2000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    cat, fato, defl = montar()
    print(f"indicadores: {len(cat)} | fato (BR): {len(fato)} | deflator: {len(defl)} anos")
    print(fato.groupby("id_indicador")["ano"].agg(["count", "min", "max"]))
    if a.dry_run:
        print("[dry-run] nada foi gravado.")
        return
    import psycopg2
    from dotenv import load_dotenv
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    url = os.getenv("SUPABASE_DB_URL")
    if not url or "SUA_SENHA" in url:
        print(f"[ERRO] SUPABASE_DB_URL não configurada ({ENV_PATH}).", file=sys.stderr)
        sys.exit(1)
    conn = psycopg2.connect(url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("select 1 from dim_territorio where cod_territorio = 'BR'")
            if cur.fetchone() is None:
                raise RuntimeError("Território 'BR' não existe: rode carregar_modelo_v2.py antes.")
            up(cur, "dim_indicador_v2", cat, ["id_indicador"])
            cur.execute("delete from fato_indicador_v2 where id_indicador = any(%s) and cod_territorio = 'BR'",
                        (cat["id_indicador"].tolist(),))
            up(cur, "fato_indicador_v2", fato, ["id_indicador", "cod_territorio", "ano", "detalhe"])
            up(cur, "dim_deflator_ipca", defl[["ano", "indice_medio", "ano_base"]], ["ano"])
        print("[OK] Carga concluída (uma transação).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
