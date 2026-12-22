"""
calcular_scores.py — nota por dimensão (0-100) das 27 UFs, gravada em fato_score

Lê do próprio Supabase (fato_indicador_v2 + dim_indicador_v2), então a nota sempre reflete o que está carregado.
Método (versão 'pct27_v1', descrito em docs/modelo_de_dados_v2.md):

  1. Só entram indicadores com papel = 'pontuacao'. O território 'BR' não entra (a nota é a posição entre UFs).
  2. Para cada indicador, ano e detalhe, calcula-se o PERCENTIL de cada UF entre as 27, orientado pelo sentido:
     100 = melhor posição, 0 = pior. Empates recebem a média das posições. Exige pelo menos 20 UFs com dado.
  3. Indicador com vários detalhes (o IDEB tem 3 etapas) vira UM percentil: a média dos percentis dos detalhes.
  4. Nota da dimensão = média dos percentis dos indicadores de pontuação disponíveis naquele ano, desde que
     haja pelo menos metade dos indicadores previstos para a dimensão.
  5. Grava score (1 casa), posição (1 = melhor; empate leva a mesma posição), n_territorios, n_indicadores
     usados e n_indicadores_possiveis. O front-end deve mostrar "baseada em X de Y indicadores".

Limites que o front-end precisa respeitar:
  - É posição relativa, não distância: um estado pode subir na nota sem melhorar no indicador (e vice-versa).
  - A composição da nota muda com os anos (IDEB só em anos ímpares, analfabetismo só a partir de 2016, Gini e
    desocupação a partir de 2012), então a evolução no tempo deve ser lida por indicador, não pela nota.
    Para comparar estados, usar o mesmo ano e conferir n_indicadores.

Idempotente: numa transação, apaga as linhas do mesmo metodo_versao e reinsere.
Requer: pip install pandas psycopg2-binary python-dotenv --user  (mesmo .env do carregar_modelo_v2.py)

Uso (pasta etl):
    python calcular_scores.py --dry-run     # calcula, mostra o resumo e grava relatorio_scores.txt; não escreve
    python calcular_scores.py               # grava em fato_score
"""
import argparse
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", message=".*pandas only supports SQLAlchemy.*")
METODO = "pct27_v1"
MIN_UFS = 20
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
RELATORIO = Path(__file__).resolve().parent / "relatorio_scores.txt"
LOG = []


def log(t=""):
    print(t)
    LOG.append(str(t))


def percentil(valores: pd.Series, sentido: int) -> pd.Series:
    """0-100 entre os valores da série; 100 = melhor. Empates: posição média."""
    base = valores if sentido == 1 else -valores
    r = base.rank(method="average")
    n = valores.notna().sum()
    return (r - 1) / (n - 1) * 100 if n > 1 else pd.Series(np.nan, index=valores.index)


def calcular(fato: pd.DataFrame, ind: pd.DataFrame):
    """fato: id_indicador, cod_territorio, ano, detalhe, valor (só UFs, só indicadores de pontuação).
    ind: id_indicador, id_dimensao, sentido. Devolve (scores, percentis_por_indicador)."""
    ind = ind.set_index("id_indicador")
    partes = []
    for (id_, ano, det), g in fato.groupby(["id_indicador", "ano", "detalhe"]):
        g = g.dropna(subset=["valor"])
        if g["cod_territorio"].nunique() < MIN_UFS:
            continue
        p = percentil(g["valor"], int(ind.loc[id_, "sentido"]))
        partes.append(pd.DataFrame({"id_indicador": id_, "ano": ano, "detalhe": det,
                                    "cod_territorio": g["cod_territorio"].values, "pct": p.values}))
    if not partes:
        raise RuntimeError("Nenhum percentil calculado (poucas UFs com dado?).")
    pct = pd.concat(partes, ignore_index=True)
    # vários detalhes (IDEB) -> um percentil por indicador
    pi = pct.groupby(["id_indicador", "cod_territorio", "ano"], as_index=False)["pct"].mean()
    pi["id_dimensao"] = pi["id_indicador"].map(ind["id_dimensao"])

    possiveis = ind.groupby("id_dimensao").size().rename("n_indicadores_possiveis")
    sc = (pi.groupby(["cod_territorio", "ano", "id_dimensao"])
            .agg(score=("pct", "mean"), n_indicadores=("pct", "count")).reset_index())
    sc = sc.merge(possiveis, left_on="id_dimensao", right_index=True)
    sc = sc[sc["n_indicadores"] * 2 >= sc["n_indicadores_possiveis"]].copy()
    sc["n_territorios"] = sc.groupby(["ano", "id_dimensao"])["cod_territorio"].transform("nunique")
    sc["posicao"] = sc.groupby(["ano", "id_dimensao"])["score"].rank(method="min", ascending=False).astype(int)
    sc["score"] = sc["score"].round(1)
    sc["metodo_versao"] = METODO
    cols = ["cod_territorio", "ano", "id_dimensao", "score", "posicao", "n_territorios", "n_indicadores",
            "n_indicadores_possiveis", "metodo_versao"]
    return sc[cols].sort_values(["id_dimensao", "ano", "posicao"]).reset_index(drop=True), pi


def conectar():
    import psycopg2
    from dotenv import load_dotenv
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    url = os.getenv("SUPABASE_DB_URL")
    if not url or "SUA_SENHA" in url:
        print(f"[ERRO] SUPABASE_DB_URL não configurada (arquivo esperado: {ENV_PATH}).", file=sys.stderr)
        sys.exit(1)
    return psycopg2.connect(url)


def ler(conn):
    ind = pd.read_sql("select id_indicador, id_dimensao, sentido, nome from dim_indicador_v2 "
                      "where papel = 'pontuacao'", conn)
    nulos = ind[ind["sentido"].isna()]
    if len(nulos):
        raise RuntimeError(f"Indicadores de pontuação sem sentido: {nulos['id_indicador'].tolist()}")
    fato = pd.read_sql("select f.id_indicador, f.cod_territorio, f.ano, f.detalhe, f.valor "
                       "from fato_indicador_v2 f join dim_indicador_v2 i using (id_indicador) "
                       "where i.papel = 'pontuacao' and f.cod_territorio <> 'BR'", conn)
    terr = pd.read_sql("select cod_territorio, sigla_uf from dim_territorio where nivel = 'uf'", conn)
    return ind, fato, terr


def resumo(sc, ind, terr):
    sig = terr.set_index("cod_territorio")["sigla_uf"]
    log(f"\nfato_score: {len(sc)} linhas ({METODO})")
    log("\nIndicadores de pontuação por dimensão:")
    for d, g in ind.groupby("id_dimensao"):
        log(f"  {d:<18} {len(g)}: {', '.join(g['id_indicador'])}")
    log("\nCobertura por dimensão (anos com nota; n_indicadores usados / possíveis):")
    for d, g in sc.groupby("id_dimensao"):
        anos = g.groupby("ano")["n_indicadores"].first()
        completos = anos[anos == g["n_indicadores_possiveis"].iloc[0]]
        ult = completos.index.max() if len(completos) else None
        log(f"  {d:<18} {g['ano'].min()}-{g['ano'].max()} ({g['ano'].nunique()} anos); "
            f"anos com todos os indicadores: {len(completos)}; último completo: {ult}")
    log("\nMelhores e piores 5 UFs por dimensão, no último ano com todos os indicadores:")
    for d, g in sc.groupby("id_dimensao"):
        full = g[g["n_indicadores"] == g["n_indicadores_possiveis"]]
        if full.empty:
            continue
        ano = full["ano"].max()
        x = full[full["ano"] == ano].sort_values("posicao")
        f = lambda r: f"{sig[r.cod_territorio]} {r.score:.0f}"
        log(f"  {d:<18} {ano} | melhores: {', '.join(f(r) for r in x.head(5).itertuples())} | "
            f"piores: {', '.join(f(r) for r in x.tail(5).itertuples())}")
    log("\nPosição de cada UF por dimensão no último ano em comum (para ver o perfil dos estados):")
    ano_comum = sc.groupby("id_dimensao")["ano"].max().min()
    t = sc[sc["ano"] == ano_comum].pivot(index="cod_territorio", columns="id_dimensao", values="score")
    t.index = [sig[c] for c in t.index]
    log(f"  (ano {ano_comum}; nota 0-100)")
    log(t.round(0).astype("Int64").sort_index().to_string())
    RELATORIO.write_text("\n".join(LOG), encoding="utf-8")
    print(f"\n[OK] Relatório gravado em {RELATORIO}")


def gravar(conn, sc):
    from psycopg2.extras import execute_values
    d = sc.astype(object).where(sc.notna(), None)
    rows = [tuple(r) for r in d.itertuples(index=False, name=None)]
    cols = list(sc.columns)
    chaves = ["cod_territorio", "ano", "id_dimensao", "metodo_versao"]
    upd = ", ".join(f"{c} = excluded.{c}" for c in cols if c not in chaves)
    with conn:
        with conn.cursor() as cur:
            cur.execute("delete from fato_score where metodo_versao = %s", (METODO,))
            execute_values(cur, f"insert into fato_score ({', '.join(cols)}) values %s "
                                f"on conflict ({', '.join(chaves)}) do update set {upd}", rows, page_size=2000)
    log("[OK] fato_score gravada (uma transação).")


def main():
    p = argparse.ArgumentParser(description="Calcula a nota por dimensão e grava em fato_score")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    conn = conectar()
    try:
        ind, fato, terr = ler(conn)
        sc, _ = calcular(fato, ind)
        resumo(sc, ind, terr)
        if args.dry_run:
            log("\n[DRY RUN] Nada foi escrito.")
            return
        gravar(conn, sc)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
