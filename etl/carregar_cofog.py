"""
Carga da despesa do GOVERNO GERAL por função COFOG (Tesouro Nacional) no modelo v2, território 'BR'.

Lê data/cofog_governo_geral_brasil.csv (gerado por cofog_tesouro.py) e grava, numa transação:
    dim_indicador_v2   (papel 'diagnostico', niveis {pais}); ids  cofog_gg_<cod>_pib  (ex.: cofog_gg_03_pib)
    fato_indicador_v2  (cod_territorio 'BR'; valor = % do PIB; numerador = R$ milhões correntes; denominador = PIB em R$ milhões)
Só carrega o total, as 10 funções e os subgrupos de ordem pública e segurança (polícia, bombeiros, tribunais, presídios).

Uso (pasta etl):
    python carregar_cofog.py --dry-run
    python carregar_cofog.py
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

from common import DATA_DIR

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"

# cod -> (nome, dimensão)
FUNCOES = {
    "TOTAL": ("Despesa total do governo geral", "economia"),
    "01": ("Serviços públicos gerais (inclui juros da dívida)", "economia"),
    "02": ("Defesa", "economia"),
    "03": ("Ordem pública e segurança", "seguranca"),
    "03.1": ("Ordem pública e segurança: polícia", "seguranca"),
    "03.2": ("Ordem pública e segurança: bombeiros", "seguranca"),
    "03.3": ("Ordem pública e segurança: tribunais", "seguranca"),
    "03.4": ("Ordem pública e segurança: presídios", "seguranca"),
    "04": ("Assuntos econômicos", "economia"),
    "05": ("Proteção ambiental", "sustentabilidade"),
    "06": ("Habitação e serviços comunitários", "saneamento"),
    "07": ("Saúde", "saude"),
    "08": ("Recreação, cultura e religião", "economia"),
    "09": ("Educação", "educacao"),
    "10": ("Proteção social", "economia"),
}
AVISO = ("Governo geral (União, estados e municípios) consolidado pelo Tesouro Nacional, padrão COFOG/GFSM 2014, "
         "base de competência. Pode diferir de outras fontes (Banco Mundial, SIOPS).")


def montar():
    d = pd.read_csv(DATA_DIR / "cofog_governo_geral_brasil.csv", dtype={"cod_cofog": str})
    d = d[d["cod_cofog"].isin(FUNCOES)].dropna(subset=["pct_pib"])
    d["id_indicador"] = "cofog_gg_" + d["cod_cofog"].str.replace(".", "", regex=False).str.lower() + "_pib"
    anos = d.groupby("id_indicador")["ano"].agg(["min", "max"])
    ids = d.drop_duplicates("cod_cofog").set_index("cod_cofog")["id_indicador"]
    cat = pd.DataFrame([{
        "id_indicador": ids[c], "nome": f"Gasto do governo geral: {n}", "id_dimensao": dim, "papel": "diagnostico",
        "sentido": None, "unidade": "% do PIB", "casas_decimais": 2, "fonte": "Tesouro Nacional, COFOG governo geral",
        "periodicidade": "anual", "ano_inicio": int(anos.loc[ids[c], "min"]), "ano_fim": int(anos.loc[ids[c], "max"]),
        "niveis": ["pais"], "regra_agregacao": "nao_agregavel", "fator_escala": None,
        "descricao": "Despesa do governo geral por função (COFOG) em % do PIB.", "aviso": AVISO,
        "comparavel_internacional": False,
    } for c, (n, dim) in FUNCOES.items() if c in ids.index])
    fato = pd.DataFrame({
        "id_indicador": d["id_indicador"], "cod_territorio": "BR", "ano": d["ano"].astype(int), "detalhe": "",
        "valor": (d["pct_pib"] * 100).round(4), "numerador": d["valor_rs_mi_correntes"].round(2),
        "denominador": (d["valor_rs_mi_correntes"] / d["pct_pib"]).round(2), "qualidade": "ok", "nota_qualidade": None})
    return cat, fato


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
    cat, fato = montar()
    print(f"indicadores: {len(cat)} | fato (BR): {len(fato)}")
    print(fato.groupby("id_indicador")["ano"].agg(["count", "min", "max"]))
    ult = fato[fato["ano"] == fato["ano"].max()].set_index("id_indicador")["valor"]
    print("\nÚltimo ano (% do PIB):")
    print(ult.round(2).to_string())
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
        print("[OK] Carga concluída (uma transação).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
