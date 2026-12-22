"""
ETL — Indicador 10: % da população com água e esgoto por Estado (SNIS, cálculo OFICIAL)

Fonte: Base dos Dados (BigQuery) — basedosdados.br_mdr_snis.municipio_agua_esgoto

Indicadores oficiais do SNIS (conferidos contra o diagnóstico de 2026-11, em Rio Branco, Maceió e
São Paulo, onde o recálculo bate com o índice publicado até a segunda casa decimal):

  IN055 — Índice de atendimento TOTAL de ÁGUA (%)
          = AG001 (população total atendida com água) / G12A (população total residente nos
            municípios com abastecimento de água, segundo o IBGE) x 100
          colunas: populacao_atendida_agua / populacao_urbana_atendida_agua_ibge
          (a coluna indice_atendimento_total_agua da tabela já traz o IN055 por município)

  IN056 — Índice de atendimento TOTAL de ESGOTO referido aos municípios atendidos com ÁGUA (%)
          = ES001 (população total atendida com esgotamento sanitário) / G12A x 100
          colunas: populacao_atentida_esgoto (sic, com esse erro de grafia na fonte) /
                   populacao_urbana_atendida_agua_ibge
          (a coluna indice_atendimento_esgoto_agua traz o IN056 por município)

  A coluna indice_coleta_esgoto é o IN015 (volume coletado / volume de água consumido) e NÃO é
  cobertura: não é usada aqui.

Agregação por UF (Diagnóstico SNIS, seção 2.6): RAZÃO DE SOMAS dos insumos, não média de índices, e
em cada indicador só entram os municípios com os campos preenchidos:

  taxa_atendimento_agua    = soma(AG001) / soma(G12A)   nos municípios com AG001 e G12A informados
  taxa_atendimento_esgoto  = soma(ES001, branco = 0) / soma(G12A)  nos municípios que informaram água.
                             É a que reproduz a série nacional publicada (2019: 54,1%; 2020: 55,0%).
                             Tratar o campo em branco como zero é o que o SNIS publicado faz (conferido
                             contra os números nacionais; a leitura do Diagnóstico 2019 sugeria excluir).
  taxa_atendimento_esgoto_informantes = soma(ES001) / soma(G12A) só onde ES001 foi preenchido
                             (superestima: ~66% contra ~55% publicado em 2020)

Colunas auxiliares:
  pct_pop_municipios_com_esgoto  parcela da população em municípios com ES001 preenchido (NÃO é
                                 falta de dado: indica quantos municípios têm esgoto informado)
  cobertura_informantes_agua (%)
      parcela da população da UF que mora em municípios que entraram na conta. Se for passado
      --populacao-csv (o pib_per_capita_uf.csv, com ano, cod_uf, populacao), o denominador é a
      população da UF; senão, a soma de G12A dos municípios presentes na tabela (neste caso a
      cobertura é um limite superior, porque municípios que nem aparecem na tabela ficam de fora).

Uso na plataforma: mostrar o valor oficial; sinalizar com aviso as UF-ano com cobertura de
informantes abaixo de LIMITE_COBERTURA (70%).

Validação embutida: recalcula o índice por município e compara com os índices publicados pelo SNIS
na própria tabela (IN055 e IN056); lista divergências.

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user
    (bq_utils.py e common.py na mesma pasta)

Uso:
    python snis_saneamento.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID
    python snis_saneamento.py ... --populacao-csv ..\\data\\pib_per_capita_uf.csv

Saída: data/saneamento_uf.csv
Colunas: ano, sigla_uf, taxa_atendimento_agua, taxa_atendimento_esgoto,
         taxa_atendimento_esgoto_informantes, cobertura_informantes_agua, pct_pop_municipios_com_esgoto,
         denominador_cobertura, municipios_agua, municipios_esgoto, municipios_na_tabela,
         pop_atendida_agua, pop_atendida_esgoto, pop_g12a_agua, pop_g12a_esgoto
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import DATA_DIR, ESTADOS_SIGLA, salvar_csv

LIMITE_COBERTURA = 70.0  # % da população da UF que precisa estar nos municípios informantes (água)

# Séries nacionais publicadas pelo SNIS (água, esgoto), para conferência
PUBLICADO = {
    2019: (83.7, 54.1, "Diagnóstico SNIS 2019"),
    2020: (84.1, 55.0, "Money Times, sobre o SNIS 2020"),
}

QUERY = """
SELECT
  ano,
  id_municipio,
  sigla_uf,
  populacao_atendida_agua             AS ag001,
  populacao_atentida_esgoto           AS es001,
  populacao_urbana_atendida_agua_ibge AS g12a,
  indice_atendimento_total_agua       AS in055_snis,
  indice_atendimento_esgoto_agua      AS in056_snis
FROM `basedosdados.br_mdr_snis.municipio_agua_esgoto`
WHERE ano BETWEEN @ano_inicio AND @ano_fim
"""


def buscar_municipios(credenciais_path: str, project_id: str, ano_inicio: int, ano_fim: int,
                      max_gb: float) -> pd.DataFrame:
    client = criar_cliente(credenciais_path, project_id)
    params = [
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]
    return executar(client, QUERY, params, max_gb, "SNIS")


def conferir_indices_municipais(mun: pd.DataFrame) -> None:
    """Recalcula IN055/IN056 por município e compara com o que o SNIS publica."""
    print("\nConferência do recálculo contra os índices publicados pelo SNIS (por município):")
    for nome, num, publicado in (("IN055 água", "ag001", "in055_snis"),
                                 ("IN056 esgoto", "es001", "in056_snis")):
        base = mun.dropna(subset=[num, "g12a", publicado])
        base = base[base["g12a"] > 0]
        if base.empty:
            print(f"  {nome}: sem linhas comparáveis")
            continue
        recalc = base[num] / base["g12a"] * 100
        dif = (recalc - base[publicado]).abs()
        ruins = base[dif > 0.5]
        print(f"  {nome}: {len(base):,} municípios-ano comparados; "
              f"diferença mediana {dif.median():.3f} p.p.; acima de 0,5 p.p.: {len(ruins):,} "
              f"({len(ruins) / len(base):.2%})")
        if len(ruins) / len(base) > 0.02:
            print(f"  [AVISO] {nome}: mais de 2% de divergência; anos afetados:", file=sys.stderr)
            print(ruins.groupby("ano").size().to_string(), file=sys.stderr)


def agregar_uf(mun: pd.DataFrame, pop_uf: pd.DataFrame = None) -> pd.DataFrame:
    """Razão de somas por UF e ano. `mun` tem ano, id_municipio, sigla_uf, ag001, es001, g12a."""
    m = mun.copy()
    for c in ("ag001", "es001", "g12a"):
        m[c] = pd.to_numeric(m[c], errors="coerce").astype(float)
    m["cod_uf"] = m["id_municipio"].astype(str).str[:2].astype(int)
    com_g12a = m["g12a"].notna() & (m["g12a"] > 0)

    agua = m[com_g12a & m["ag001"].notna()]
    esgoto = m[com_g12a & m["es001"].notna()]
    # piso: quem informou água mas deixou esgoto em branco conta como zero
    piso = m[com_g12a & m["ag001"].notna()].copy()
    piso["es001"] = piso["es001"].fillna(0)

    chaves = ["ano", "sigla_uf", "cod_uf"]
    a = agua.groupby(chaves).agg(pop_atendida_agua=("ag001", "sum"), pop_g12a_agua=("g12a", "sum"),
                                 municipios_agua=("id_municipio", "nunique"))
    e = esgoto.groupby(chaves).agg(pop_atendida_esgoto=("es001", "sum"), pop_g12a_esgoto=("g12a", "sum"),
                                   municipios_esgoto=("id_municipio", "nunique"))
    p = piso.groupby(chaves).agg(es_piso=("es001", "sum"), g12a_piso=("g12a", "sum"))
    t = m.groupby(chaves).agg(municipios_na_tabela=("id_municipio", "nunique"),
                              g12a_tabela=("g12a", "sum"))

    df = t.join([a, e, p], how="left").reset_index()
    df["taxa_atendimento_agua"] = df["pop_atendida_agua"] / df["pop_g12a_agua"] * 100
    # Esgoto PRINCIPAL = campo em branco conta como zero (município com água que não informa esgoto).
    # É o que reproduz a série nacional publicada pelo SNIS (2019: 54,1%; 2020: 55,0%).
    df["taxa_atendimento_esgoto"] = df["es_piso"] / df["g12a_piso"] * 100
    # Variante só com quem preencheu ES001: superestima (~11 p.p. no Brasil), fica como sensibilidade.
    df["taxa_atendimento_esgoto_informantes"] = df["pop_atendida_esgoto"] / df["pop_g12a_esgoto"] * 100
    df["pop_atendida_esgoto_piso"] = df["es_piso"]

    if pop_uf is not None:
        df = df.merge(pop_uf, on=["ano", "cod_uf"], how="left")
        # sem população para o ano, cai para a soma de G12A da tabela
        denom = df["populacao"].fillna(df["g12a_tabela"])
        df["denominador_cobertura"] = np.where(df["populacao"].notna(), "populacao_uf_ibge", "g12a_tabela")
    else:
        denom = df["g12a_tabela"]
        df["denominador_cobertura"] = "g12a_tabela"
    df["cobertura_informantes_agua"] = df["pop_g12a_agua"].fillna(0) / denom * 100
    df["pct_pop_municipios_com_esgoto"] = df["pop_g12a_esgoto"].fillna(0) / denom * 100

    colunas = ["ano", "sigla_uf", "taxa_atendimento_agua", "taxa_atendimento_esgoto",
               "taxa_atendimento_esgoto_informantes", "cobertura_informantes_agua",
               "pct_pop_municipios_com_esgoto", "denominador_cobertura",
               "municipios_agua", "municipios_esgoto", "municipios_na_tabela",
               "pop_atendida_agua", "pop_atendida_esgoto", "pop_atendida_esgoto_piso",
               "pop_g12a_agua", "pop_g12a_esgoto"]
    return df[colunas].sort_values(["ano", "sigla_uf"]).reset_index(drop=True)


def ler_populacao(caminho: str) -> pd.DataFrame:
    pop = pd.read_csv(caminho)
    faltam = {"ano", "cod_uf", "populacao"} - set(pop.columns)
    if faltam:
        sys.exit(f"[ERRO] {caminho} sem as colunas {sorted(faltam)}")
    return pop[["ano", "cod_uf", "populacao"]].astype({"ano": int, "cod_uf": int})


def validar(df: pd.DataFrame) -> pd.DataFrame:
    validas = set(ESTADOS_SIGLA.values())
    invalidas = df[~df["sigla_uf"].isin(validas)]
    if not invalidas.empty:
        print(f"[INFO] Removidas {len(invalidas)} linhas com UF inválida: "
              f"{sorted(invalidas['sigla_uf'].astype(str).unique())}")
        df = df[df["sigla_uf"].isin(validas)].copy()

    print("\nPor ano: nº de UFs, cobertura mediana dos informantes de ÁGUA (%) e UFs abaixo de "
          f"{LIMITE_COBERTURA:.0f}%:")
    linhas = []
    for ano, g in df.groupby("ano"):
        linhas.append({
            "ano": int(ano), "ufs": g["sigla_uf"].nunique(),
            "cob_agua_med": round(g["cobertura_informantes_agua"].median(), 1),
            "ufs_abaixo_agua": int((g["cobertura_informantes_agua"] < LIMITE_COBERTURA).sum()),
        })
    resumo = pd.DataFrame(linhas)
    print(resumo.to_string(index=False))
    incompletos = resumo[resumo["ufs"] != 27]
    if not incompletos.empty:
        print(f"[AVISO] Anos com número de UFs diferente de 27: "
              f"{dict(zip(incompletos['ano'], incompletos['ufs']))}", file=sys.stderr)

    acima = df[df["taxa_atendimento_agua"] > 100.5]
    if not acima.empty:
        print(f"\n[AVISO] {len(acima)} UF-ano de ÁGUA acima de 100% (população atendida informada pelo "
              "prestador maior que a do IBGE; o front-end deve limitar a 100%):", file=sys.stderr)
        print(acima[["ano", "sigla_uf", "taxa_atendimento_agua"]].to_string(index=False), file=sys.stderr)

    print("\nSérie nacional implícita (soma das UFs) contra o SNIS publicado:")
    nac = df.groupby("ano").agg(a=("pop_atendida_agua", "sum"), ag=("pop_g12a_agua", "sum"),
                                ep=("pop_atendida_esgoto_piso", "sum"),
                                ei=("pop_atendida_esgoto", "sum"), eig=("pop_g12a_esgoto", "sum"))
    nac["agua_%"] = (nac["a"] / nac["ag"] * 100).round(1)
    nac["esgoto_%"] = (nac["ep"] / nac["ag"] * 100).round(1)
    nac["esgoto_so_informantes_%"] = (nac["ei"] / nac["eig"] * 100).round(1)
    print(nac[["agua_%", "esgoto_%", "esgoto_so_informantes_%"]].to_string())
    for ano, (agua_pub, esg_pub, fonte) in PUBLICADO.items():
        if ano in nac.index:
            da = abs(nac.loc[ano, "agua_%"] - agua_pub)
            de = abs(nac.loc[ano, "esgoto_%"] - esg_pub)
            ok = da <= 0.5 and de <= 0.5
            print(f"Conferência {ano} (SNIS publicado: água {agua_pub}%, esgoto {esg_pub}%; {fonte}): "
                  f"água {nac.loc[ano, 'agua_%']}%, esgoto {nac.loc[ano, 'esgoto_%']}% -> "
                  f"{'OK' if ok else '[CONFERIR] diferença acima de 0,5 p.p.'}")
    return df


def main():
    parser = argparse.ArgumentParser(description="ETL Atendimento Água/Esgoto por UF (SNIS oficial)")
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2002)
    parser.add_argument("--ano-fim", type=int, default=2022)
    parser.add_argument("--populacao-csv", default=None,
                        help="pib_per_capita_uf.csv (ano, cod_uf, populacao) para a cobertura dos informantes")
    parser.add_argument("--max-gb", type=float, default=5.0)
    args = parser.parse_args()

    mun = buscar_municipios(args.credenciais, args.project, args.ano_inicio, args.ano_fim, args.max_gb)
    if mun.empty:
        print("[AVISO] Nenhum dado retornado.", file=sys.stderr)
        sys.exit(1)
    conferir_indices_municipais(mun)
    caminho_pop = args.populacao_csv or str(DATA_DIR / "pib_per_capita_uf.csv")
    pop = ler_populacao(caminho_pop) if Path(caminho_pop).exists() else None
    if pop is None:
        print("[INFO] pib_per_capita_uf.csv não encontrado: cobertura calculada sobre G12A da tabela "
              "(limite superior).")
    df = validar(agregar_uf(mun, pop))
    salvar_csv(df, "saneamento_uf.csv")
    print(df.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
