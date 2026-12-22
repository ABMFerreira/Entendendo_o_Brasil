"""
diagnostico_snis_seeg.py

Dois diagnósticos baratos (só leem esquema e fazem agregações pequenas) antes de reescrever
os ETLs de saneamento (SNIS) e de emissões (SEEG).

PARTE A — SNIS (basedosdados.br_mdr_snis)
  Por que: o ETL atual usa 'indice_coleta_esgoto' como "taxa de atendimento de esgoto". No
  glossário oficial, o índice de coleta de esgoto é uma razão entre VOLUMES (esgoto coletado /
  água consumida), não a parcela da população atendida; por isso passa de 100% em alguns casos
  (AL 2005, MA 2008) e dá 87% no Acre em 2004. O indicador oficial de cobertura é outro
  (IN056, população total atendida com esgoto / população total). Precisamos ver:
    1. todas as colunas da tabela, com tipo e descrição;
    2. se existe mais de uma linha por município e ano (isso explicaria os >100% da primeira
       tentativa, que somava populações);
    3. os valores de colunas de índice e de população para 3 municípios em 2019 e 2021.

PARTE B — SEEG (basedosdados.br_seeg_emissoes)
  Por que: a tabela 'uf' existe (1970-2024), mas não sabemos o significado de gas, tipo, recorte e
  setor. Somar sem filtrar pode contar a mesma emissão várias vezes. Vamos ver:
    1. as colunas com descrição;
    2. os valores distintos de gas, tipo, recorte, bioma e setor, com contagem e anos;
    3. o dicionário oficial da Base dos Dados;
    4. somas nacionais por gas/tipo/recorte em alguns anos, para escolher o filtro certo.

Uso (a partir da pasta etl; bq_utils.py na mesma pasta):
    python diagnostico_snis_seeg.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID

Opções:  --so snis | --so seeg    --max-gb 10 (limite por consulta)
Saída: terminal + diagnostico_snis_seeg.txt
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from bq_utils import criar_cliente, executar

SNIS = "basedosdados.br_mdr_snis.municipio_agua_esgoto"
SEEG_UF = "basedosdados.br_seeg_emissoes.uf"
SEEG_DICIONARIO = "basedosdados.br_seeg_emissoes.dicionario"

MUNICIPIOS_AMOSTRA = {"1200401": "Rio Branco (AC)", "3550308": "São Paulo (SP)", "2704302": "Maceió (AL)"}
ANOS_SOMA_SEEG = (2005, 2010, 2015, 2020, 2023)

LINHAS = []


def log(texto=""):
    print(texto)
    LINHAS.append(str(texto))


def mostrar(df: pd.DataFrame, max_linhas: int = 60) -> None:
    with pd.option_context("display.max_columns", None, "display.width", 220,
                           "display.max_colwidth", 70):
        log(df.head(max_linhas).to_string(index=False))
    if len(df) > max_linhas:
        log(f"... (+{len(df) - max_linhas} linhas)")


def esquema(client, tabela: str) -> list:
    t = client.get_table(tabela)
    log(f"\n  {len(t.schema)} colunas em {tabela} (linhas: {t.num_rows}; tamanho: {(t.num_bytes or 0) / 1e9:.2f} GB)")
    for c in t.schema:
        desc = (c.description or "").replace("\n", " ")[:110]
        log(f"    {c.name:<45} {c.field_type:<10} {desc}")
    return [c.name for c in t.schema]


def tentar(rotulo: str, funcao) -> None:
    try:
        funcao()
    except SystemExit:
        log(f"  [ABORTADO] {rotulo}: estimativa acima do limite de GB")
    except Exception as e:  # noqa: BLE001
        log(f"  [ERRO] {rotulo}: {type(e).__name__}: {str(e)[:300]}")


def parte_snis(client, max_gb: float) -> None:
    log("\n" + "=" * 78 + "\nPARTE A — SNIS: " + SNIS + "\n" + "=" * 78)
    colunas = []

    def a1():
        nonlocal colunas
        colunas = esquema(client, SNIS)
    tentar("esquema SNIS", a1)
    if not colunas:
        return

    def a1b():
        log("\n  Outras tabelas do dataset br_mdr_snis:")
        for t in client.list_tables("basedosdados.br_mdr_snis"):
            log(f"    {t.table_id}")
    tentar("lista de tabelas SNIS", a1b)

    def a2():
        log("\n  Linhas e municípios distintos por ano (mais linhas que municípios = duplicidade):")
        df = executar(
            client,
            f"SELECT ano, COUNT(*) AS linhas, COUNT(DISTINCT id_municipio) AS municipios "
            f"FROM `{SNIS}` GROUP BY ano ORDER BY ano",
            [], max_gb, "SNIS linhas por ano",
        )
        df["duplicadas"] = df["linhas"] - df["municipios"]
        mostrar(df, 40)
    tentar("duplicidade SNIS", a2)

    def a3():
        uteis = [c for c in colunas if any(p in c.lower() for p in ("indice", "populacao", "atendid", "id_municipio"))]
        uteis = [c for c in uteis if c not in ("id_municipio",)]
        if not uteis:
            log("  Nenhuma coluna com 'indice'/'populacao'/'atendid' no nome.")
            return
        lista = ", ".join(f"`{c}`" for c in uteis[:60])
        ids = ", ".join(f"'{m}'" for m in MUNICIPIOS_AMOSTRA)
        df = executar(
            client,
            f"SELECT ano, id_municipio, {lista} FROM `{SNIS}` "
            f"WHERE id_municipio IN ({ids}) AND ano IN (2019, 2021) ORDER BY id_municipio, ano",
            [], max_gb, "SNIS amostra",
        )
        log("\n  Amostra (colunas de índice e população) — municípios: " + ", ".join(MUNICIPIOS_AMOSTRA.values()))
        for _, linha in df.iterrows():
            log(f"\n  --- {MUNICIPIOS_AMOSTRA.get(str(linha['id_municipio']), linha['id_municipio'])} / {int(linha['ano'])} ---")
            for c in df.columns[2:]:
                log(f"    {c:<45} {linha[c]}")
    tentar("amostra SNIS", a3)


def parte_seeg(client, max_gb: float) -> None:
    log("\n" + "=" * 78 + "\nPARTE B — SEEG: " + SEEG_UF + "\n" + "=" * 78)
    colunas = []

    def b1():
        nonlocal colunas
        colunas = esquema(client, SEEG_UF)
    tentar("esquema SEEG", b1)
    if not colunas:
        return

    for col in ("gas", "tipo", "recorte", "bioma", "setor"):
        if col not in colunas:
            continue

        def b2(col=col):
            df = executar(
                client,
                f"SELECT {col}, COUNT(*) AS linhas, MIN(ano) AS primeiro, MAX(ano) AS ultimo, "
                f"COUNT(DISTINCT sigla_uf) AS ufs FROM `{SEEG_UF}` GROUP BY {col} ORDER BY linhas DESC",
                [], max_gb, f"SEEG valores de {col}",
            )
            log(f"\n  Valores distintos de '{col}':")
            mostrar(df, 40)
        tentar(f"valores de {col}", b2)

    def b3():
        df = executar(client, f"SELECT * FROM `{SEEG_DICIONARIO}`", [], max_gb, "SEEG dicionário")
        log(f"\n  Dicionário ({len(df)} linhas; colunas: {list(df.columns)}):")
        if "id_tabela" in df.columns:
            df = df[df["id_tabela"].astype(str).str.lower() == "uf"]
            log("  (filtrado para id_tabela = 'uf')")
        mostrar(df, 150)
    tentar("dicionário SEEG", b3)

    def b4():
        anos = ", ".join(str(a) for a in ANOS_SOMA_SEEG)
        chaves = [c for c in ("gas", "tipo", "recorte") if c in colunas]
        sel = ", ".join(chaves)
        df = executar(
            client,
            f"SELECT ano, {sel}, SUM(emissao) AS emissao_total, COUNT(DISTINCT sigla_uf) AS ufs "
            f"FROM `{SEEG_UF}` WHERE ano IN ({anos}) GROUP BY ano, {sel} ORDER BY ano, {sel}",
            [], max_gb, "SEEG somas",
        )
        df["emissao_total"] = df["emissao_total"].astype(float).round(0)
        log("\n  Soma de 'emissao' (todas as UFs) por ano e combinação — procure combinações que se repetem ou somam "
            "bem mais que o total nacional publicado pelo SEEG (compararemos na próxima rodada):")
        mostrar(df, 200)
    tentar("somas SEEG", b4)

    def b5():
        if "setor" not in colunas:
            return
        df = executar(
            client,
            f"SELECT sigla_uf, COUNT(*) AS linhas, MIN(ano) AS primeiro, MAX(ano) AS ultimo "
            f"FROM `{SEEG_UF}` GROUP BY sigla_uf ORDER BY sigla_uf",
            [], max_gb, "SEEG UFs",
        )
        log("\n  Valores de sigla_uf (conferir se há 'BR'/'ND'/total nacional misturado):")
        mostrar(df, 40)
    tentar("UFs SEEG", b5)


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico das tabelas SNIS e SEEG na Base dos Dados")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--so", choices=("snis", "seeg"), default=None)
    parser.add_argument("--max-gb", type=float, default=10.0)
    args = parser.parse_args()

    client = criar_cliente(args.credenciais, args.project)
    if args.so in (None, "snis"):
        parte_snis(client, args.max_gb)
    if args.so in (None, "seeg"):
        parte_seeg(client, args.max_gb)

    Path("diagnostico_snis_seeg.txt").write_text("\n".join(LINHAS), encoding="utf-8")
    print("\n[OK] Saída gravada em diagnostico_snis_seeg.txt")


if __name__ == "__main__":
    main()
