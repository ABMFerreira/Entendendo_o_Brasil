"""
ETL — Indicador 1: PIB per capita por Estado (IBGE/SIDRA)

O IBGE não publica "PIB per capita por UF" como variável pronta em nenhuma
tabela do SIDRA (confirmado via diagnóstico em diagnostico_ibge.py). Por isso,
calculamos aqui a partir de tabelas oficiais:

  - Tabela 5938 (Contas Regionais): PIB total a preços correntes, variável 37,
    em Mil Reais. Nível N3 (UF). Cobre 2002 a 2023.
  - População residente, por ordem de prioridade:
      * Tabela 6579 (Estimativas de População), variável 9324 — anual, mas
        NÃO tem 2007, 2010, 2022 nem 2023 (confirmado em diagnostico_populacao.py).
      * 2007: Tabela 793 (Contagem da População 2007), variável 93.
      * 2010: Tabela 200 (Censo 2010), variável 93 (soma nacional confere: 190.755.799).
      * 2022: Tabela 9514 (Censo 2022), variável 93 (soma nacional confere: 203.080.756).
      * Demais anos faltantes entre dois anos com dado (hoje, 2023): interpolação
        geométrica entre o ano anterior e o seguinte, por UF.

A coluna populacao_fonte indica a origem de cada valor.

ATENÇÃO — quebra de série em 2022: as estimativas até 2021 foram feitas com base
no Censo 2010; o Censo 2022 revisou a população do país para baixo. O PIB per
capita de 2022 em diante NÃO é estritamente comparável com o de 2021 e anos
anteriores. Marcar como quebra_serie no modelo de dados.

PIB per capita = (PIB em Mil Reais * 1000) / População

Uso:
    python ibge_sidra_pib.py --anos 2002-2023
    python ibge_sidra_pib.py --anos 2019,2020,2021

Saída: data/pib_per_capita_uf.csv
Colunas: ano, cod_uf, uf, pib_mil_reais, populacao, pib_per_capita_reais, populacao_fonte
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import requests

from common import salvar_csv

BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
BASE_URL = BASE + "/{tabela}/periodos/{periodos}/variaveis/{variavel}"

TABELA_PIB = "5938"
VARIAVEL_PIB = "37"
TABELA_POP = "6579"
VARIAVEL_POP = "9324"

# Anos que a tabela 6579 não cobre e têm outra fonte oficial: ano -> (tabela, variável, rótulo)
FONTES_POP_EXTRA = {
    2007: ("793", "93", "contagem_2007_t793"),
    2010: ("200", "93", "censo_2010_t200"),
    2022: ("9514", "93", "censo_2022_t9514"),
}

VALORES_VAZIOS = ("-", "...", "X", "..")


def parse_anos(texto: str) -> list:
    """'2002-2023' -> [2002..2023]; '2019,2020,2021' -> [2019, 2020, 2021]."""
    texto = texto.strip()
    if "-" in texto:
        ini, fim = (int(x) for x in texto.split("-"))
        return list(range(ini, fim + 1))
    return sorted(int(x) for x in texto.split(",") if x.strip())


def periodos_str(anos: list) -> str:
    anos = sorted(anos)
    if len(anos) > 1 and anos == list(range(anos[0], anos[-1] + 1)):
        return f"{anos[0]}-{anos[-1]}"
    return "|".join(str(a) for a in anos)


def _get(url: str, params: dict = None):
    resp = requests.get(url, params=params, timeout=90)
    if resp.status_code != 200:
        print(f"[ERRO] HTTP {resp.status_code} ao consultar {resp.url}", file=sys.stderr)
        print(f"[ERRO] Corpo da resposta: {resp.text[:500]}", file=sys.stderr)
        resp.raise_for_status()
    return resp.json()


def _classificacao_total(tabela: str) -> str:
    """Monta 'id[categoria Total]|...' para todas as classificações da tabela."""
    meta = _get(f"{BASE}/{tabela}/metadados")
    partes = []
    for c in meta.get("classificacoes", []):
        total = next(
            (cat["id"] for cat in c.get("categorias", []) if cat["nome"].strip().lower() == "total"),
            None,
        )
        if total is None:
            raise RuntimeError(f"Tabela {tabela}: classificação '{c['nome']}' sem categoria 'Total'")
        partes.append(f"{c['id']}[{total}]")
    return "|".join(partes)


def _buscar_serie(tabela: str, variavel: str, periodos: str, nome_valor: str,
                  classificacao: str = "") -> pd.DataFrame:
    """Busca uma variável do SIDRA para todos os estados (N3) e retorna formato longo."""
    url = BASE_URL.format(tabela=tabela, periodos=periodos, variavel=variavel)
    params = {"localidades": "N3[all]"}
    if classificacao:
        params["classificacao"] = classificacao

    dados = _get(url, params)
    registros = []
    for variavel_bloco in dados:
        resultados = variavel_bloco.get("resultados", [])
        if len(resultados) > 1:
            raise RuntimeError(
                f"Tabela {tabela}: {len(resultados)} resultados (esperado 1) — soma ambígua"
            )
        for resultado in resultados:
            for serie in resultado.get("series", []):
                localidade = serie["localidade"]
                for ano, valor in serie["serie"].items():
                    if valor in VALORES_VAZIOS:
                        continue
                    registros.append(
                        {
                            "ano": int(ano[:4]),
                            "cod_uf": str(localidade["id"]),
                            "uf": localidade["nome"],
                            nome_valor: float(valor),
                        }
                    )
    return pd.DataFrame(registros)


def _populacao_estimativas(anos: list) -> pd.DataFrame:
    """Tabela 6579. Pede um ano a mais no fim (para poder interpolar o último ano)."""
    ini, fim = min(anos), max(anos)
    try:
        df = _buscar_serie(TABELA_POP, VARIAVEL_POP, f"{ini}-{fim + 1}", "populacao")
    except requests.HTTPError:
        df = _buscar_serie(TABELA_POP, VARIAVEL_POP, f"{ini}-{fim}", "populacao")
    df["populacao_fonte"] = "estimativa_t6579"
    return df


def _populacao_extra(anos: list, ja_tem: set) -> list:
    partes = []
    for ano in anos:
        if ano in ja_tem or ano not in FONTES_POP_EXTRA:
            continue
        tabela, variavel, rotulo = FONTES_POP_EXTRA[ano]
        clas = _classificacao_total(tabela)
        df = _buscar_serie(tabela, variavel, str(ano), "populacao", clas)
        if df.empty:
            print(f"[AVISO] Tabela {tabela} não devolveu população para {ano}.", file=sys.stderr)
            continue
        df["populacao_fonte"] = rotulo
        partes.append(df)
        print(f"[INFO] População {ano}: {len(df)} UFs da tabela {tabela}, soma {df['populacao'].sum():,.0f}")
    return partes


def _interpolar(pop: pd.DataFrame, anos: list) -> list:
    """Interpolação geométrica por UF para anos isolados sem dado, entre o anterior e o seguinte."""
    partes = []
    presentes = set(pop["ano"])
    for ano in anos:
        if ano in presentes:
            continue
        ant = pop[pop["ano"] == ano - 1].set_index("cod_uf")
        pos = pop[pop["ano"] == ano + 1].set_index("cod_uf")
        if ant.empty or pos.empty:
            print(f"[AVISO] Sem população para {ano} e sem anos vizinhos para interpolar.", file=sys.stderr)
            continue
        comuns = ant.index.intersection(pos.index)
        df = pd.DataFrame(
            {
                "ano": ano,
                "cod_uf": comuns,
                "uf": ant.loc[comuns, "uf"].values,
                "populacao": (ant.loc[comuns, "populacao"] * pos.loc[comuns, "populacao"]) ** 0.5,
                "populacao_fonte": f"interpolada_{ano - 1}_{ano + 1}",
            }
        )
        partes.append(df)
        print(f"[INFO] População {ano}: interpolada entre {ano - 1} e {ano + 1} ({len(df)} UFs)")
    return partes


def montar_populacao(anos: list) -> pd.DataFrame:
    est = _populacao_estimativas(anos)
    partes = [est]
    partes += _populacao_extra(anos, set(est["ano"]))
    pop = pd.concat(partes, ignore_index=True)
    partes_interp = _interpolar(pop, anos)
    if partes_interp:
        pop = pd.concat([pop] + partes_interp, ignore_index=True)
    return pop


def buscar_pib_per_capita(anos: list) -> pd.DataFrame:
    df_pib = _buscar_serie(TABELA_PIB, VARIAVEL_PIB, periodos_str(anos), "pib_mil_reais")
    if df_pib.empty:
        print("[AVISO] A série de PIB veio vazia.", file=sys.stderr)
        return pd.DataFrame()

    pop = montar_populacao(anos)
    pop = pop[["ano", "cod_uf", "populacao", "populacao_fonte"]]

    df = df_pib.merge(pop, on=["ano", "cod_uf"], how="left")

    sem_pop = df[df["populacao"].isna()]
    if not sem_pop.empty:
        anos_sem = sorted(sem_pop["ano"].unique())
        print(f"[AVISO] {len(sem_pop)} linhas de PIB sem população (anos {anos_sem}); "
              f"serão descartadas.", file=sys.stderr)
        df = df.dropna(subset=["populacao"])

    anos_pedidos = set(anos)
    anos_obtidos = set(df["ano"])
    if anos_pedidos - anos_obtidos:
        print(f"[AVISO] Anos pedidos sem resultado final: {sorted(anos_pedidos - anos_obtidos)}",
              file=sys.stderr)
    por_ano = df.groupby("ano")["cod_uf"].nunique()
    incompletos = por_ano[por_ano != 27]
    if not incompletos.empty:
        print(f"[AVISO] Anos com número de UFs diferente de 27: {incompletos.to_dict()}", file=sys.stderr)

    df["pib_per_capita_reais"] = (df["pib_mil_reais"] * 1000) / df["populacao"]
    df = df[["ano", "cod_uf", "uf", "pib_mil_reais", "populacao",
             "pib_per_capita_reais", "populacao_fonte"]]
    return df.sort_values(["ano", "uf"]).reset_index(drop=True)


def main():
    parser = argparse.ArgumentParser(description="ETL PIB per capita por UF (IBGE/SIDRA, calculado)")
    parser.add_argument(
        "--anos",
        default="2002-2023",
        help="Intervalo (ex: 2002-2023) ou lista separada por vírgula (ex: 2019,2020,2021)",
    )
    args = parser.parse_args()
    anos = parse_anos(args.anos)

    df = buscar_pib_per_capita(anos)
    if df.empty:
        sys.exit(1)

    salvar_csv(df, "pib_per_capita_uf.csv")
    print("\nFonte da população por ano:")
    print(df.groupby(["ano", "populacao_fonte"]).size().unstack(fill_value=0).to_string())
    print()
    print(df.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
