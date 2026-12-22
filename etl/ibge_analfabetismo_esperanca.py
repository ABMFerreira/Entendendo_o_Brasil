"""
ETL — analfabetismo e esperança de vida por UF (IBGE/SIDRA, sem credencial)

1) Taxa de analfabetismo, pessoas de 15 anos ou mais, total (PNAD Contínua anual)
   Tabela 7113, variável 10267, sexo = Total (6794), grupo de idade = 15 anos ou mais (2795).
   Diagnóstico de 2026-11-26: nível UF disponível, 2016 a 2025.
2) Esperança de vida ao nascer e mortalidade infantil, total (Projeção da População, revisão 2018)
   Tabela 7362, variáveis 2503 e 1940, sexo = Total (6794). Os anos (2000...) vêm como categorias da
   classificação 1933, dentro de uma única edição (2018). É ESTIMATIVA MODELADA, não dado medido:
   o front-end deve dizer isso. A mortalidade infantil da projeção serve só de conferência da série
   observada (a observada fica no indicador de mortalidade infantil já existente).

Uso:
    python ibge_analfabetismo_esperanca.py
Saídas: data/analfabetismo_uf.csv (ano, cod_uf, sigla_uf, taxa_analfabetismo_15mais, cv)
        data/esperanca_vida_uf.csv (ano, cod_uf, sigla_uf, esperanca_vida, mortalidade_infantil_projecao)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import requests

from common import ESTADOS_SIGLA, salvar_csv

BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
VAZIOS = ("-", "...", "X", "..", "")


def get(url, params=None):
    r = requests.get(url, params=params, timeout=120)
    if r.status_code != 200:
        print(f"[ERRO] HTTP {r.status_code} em {r.url}\n{r.text[:400]}", file=sys.stderr)
        r.raise_for_status()
    return r.json()


def linhas(dados):
    """Achata a resposta do SIDRA em (variavel_id, {classificacao_id: categoria_nome}, cod_uf, periodo, valor)."""
    for bloco in dados:
        for res in bloco.get("resultados", []):
            cats = {}
            for c in res.get("classificacoes", []):
                for cid, nome in (c.get("categoria") or {}).items():
                    cats[str(c["id"])] = nome
            for s in res.get("series", []):
                cod = str(s["localidade"]["id"])
                for per, val in s["serie"].items():
                    yield str(bloco["id"]), cats, cod, str(per), val


def analfabetismo():
    periodos = [str(p["id"]) for p in get(f"{BASE}/7113/periodos")]
    print(f"Tabela 7113: períodos {periodos[0]} a {periodos[-1]} ({len(periodos)})")
    dados = get(f"{BASE}/7113/periodos/{'|'.join(periodos)}/variaveis/10267|10268",
                {"localidades": "N3[all]", "classificacao": "2[6794]|58[2795]"})
    reg = {}
    for var, _, cod, per, val in linhas(dados):
        if val in VAZIOS:
            continue
        r = reg.setdefault((int(per[:4]), cod), {"ano": int(per[:4]), "cod_uf": cod})
        r["taxa_analfabetismo_15mais" if var == "10267" else "cv"] = float(val)
    df = pd.DataFrame(reg.values())
    if df.empty:
        print("[ERRO] 7113 sem dados", file=sys.stderr)
        sys.exit(1)
    df["sigla_uf"] = df["cod_uf"].map(ESTADOS_SIGLA)
    df = df[df["sigla_uf"].notna()].sort_values(["ano", "sigla_uf"])
    print("\nUFs por ano:", df.groupby("ano")["sigla_uf"].nunique().to_dict())
    print("Mediana entre as UFs por ano (conferir: Brasil ~7% em 2016, ~5,3% em 2023):")
    print(df.groupby("ano")["taxa_analfabetismo_15mais"].median().round(1).to_string())
    salvar_csv(df.reindex(columns=["ano", "cod_uf", "sigla_uf", "taxa_analfabetismo_15mais", "cv"]), "analfabetismo_uf.csv")


def esperanca_vida(ano_fim):
    meta = get(f"{BASE}/7362/metadados")
    classe = next(c for c in meta["classificacoes"] if str(c["id"]) == "1933")
    cat_ano = {str(k["id"]): int(str(k["nome"]).strip()) for k in classe["categorias"]
               if str(k["nome"]).strip().isdigit()}
    ids = [i for i, a in cat_ano.items() if a <= ano_fim]
    per = str(get(f"{BASE}/7362/periodos")[-1]["id"])
    print(f"\nTabela 7362: edição {per}, anos {min(cat_ano.values())}-{max(cat_ano.values())}; usando até {ano_fim}")
    dados = get(f"{BASE}/7362/periodos/{per}/variaveis/2503|1940",
                {"localidades": "N3[all]", "classificacao": f"2[6794]|1933[{','.join(ids)}]"})
    reg = {}
    for var, cats, cod, _, val in linhas(dados):
        if val in VAZIOS:
            continue
        ano = int(str(cats["1933"]).strip())
        r = reg.setdefault((ano, cod), {"ano": ano, "cod_uf": cod})
        r["esperanca_vida" if var == "2503" else "mortalidade_infantil_projecao"] = float(val)
    df = pd.DataFrame(reg.values())
    if df.empty:
        print("[ERRO] 7362 sem dados", file=sys.stderr)
        sys.exit(1)
    df["sigla_uf"] = df["cod_uf"].map(ESTADOS_SIGLA)
    df = df[df["sigla_uf"].notna()].sort_values(["ano", "sigla_uf"])
    print("UFs por ano (esperado 27):", df.groupby("ano")["sigla_uf"].nunique().min(), "a",
          df.groupby("ano")["sigla_uf"].nunique().max())
    print("Mediana entre as UFs (conferir: Brasil ~71 anos em 2000 e ~76 em 2019):")
    print(df.groupby("ano")[["esperanca_vida", "mortalidade_infantil_projecao"]].median().round(1).to_string())
    salvar_csv(df.reindex(columns=["ano", "cod_uf", "sigla_uf", "esperanca_vida", "mortalidade_infantil_projecao"]),
               "esperanca_vida_uf.csv")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ano-fim", type=int, default=2025)
    a = p.parse_args()
    analfabetismo()
    esperanca_vida(a.ano_fim)


if __name__ == "__main__":
    main()
