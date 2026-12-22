"""
diagnostico_indicadores_extras.py

Diagnóstico barato (esquemas e agregações pequenas) para escolher os indicadores extras de
Saúde, Educação e Segurança antes de escrever os ETLs. Nada é gravado em data/; a saída vai para
o terminal e para diagnostico_indicadores_extras.txt.

PARTE A — SIM (basedosdados.br_ms_sim.microdados): causas externas e maternas
  Conta, por ano e no Brasil, as mortes por: trânsito (CID V01-V89), agressão de mulheres
  (X85-Y09 com sexo feminino), intervenção legal (Y35-Y36), causas maternas (O00-O99) e
  neonatais (óbito com menos de 28 dias). Serve para conferir a ordem de grandeza com o que o
  Ministério da Saúde publica e para ver como as colunas sexo/idade/datas vêm preenchidas.

PARTE B — SINASC (basedosdados.br_ms_sinasc.microdados): pré-natal e gravidez na adolescência
  Mostra as colunas candidatas (consultas de pré-natal, idade da mãe, semanas de gestação) e a
  distribuição de valores em 2019, para decidir como calcular "% com 7 ou mais consultas".

PARTE C — INEP (basedosdados.br_inep_indicadores_educacionais): abandono, distorção, aprovação
  Lista as tabelas do dataset, o esquema das de nível UF e a cobertura de anos.

PARTE D — IBGE/SIDRA (sem credencial): procura tabelas de analfabetismo e de esperança de vida
  por UF e mostra periodicidade, níveis territoriais e anos disponíveis.

Uso (a partir da pasta etl; bq_utils.py na mesma pasta):
    python diagnostico_indicadores_extras.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID

Opções: --so sim,sinasc,inep,ibge   --max-gb 100 (limite por consulta)
Saída: terminal + diagnostico_indicadores_extras.txt
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from bq_utils import criar_cliente, executar

SIM = "basedosdados.br_ms_sim.microdados"
SINASC = "basedosdados.br_ms_sinasc.microdados"
INEP_DATASET = "basedosdados.br_inep_indicadores_educacionais"

LINHAS = []


def log(texto=""):
    print(texto)
    LINHAS.append(str(texto))


def mostrar(df: pd.DataFrame, max_linhas: int = 60) -> None:
    with pd.option_context("display.max_columns", None, "display.width", 220, "display.max_colwidth", 70):
        log(df.head(max_linhas).to_string(index=False))
    if len(df) > max_linhas:
        log(f"... (+{len(df) - max_linhas} linhas)")


def esquema(client, tabela: str, filtro: str = None) -> list:
    t = client.get_table(tabela)
    log(f"\n  {len(t.schema)} colunas em {tabela} (linhas: {t.num_rows}; tamanho: {(t.num_bytes or 0) / 1e9:.2f} GB)")
    for c in t.schema:
        if filtro and not re.search(filtro, c.name, re.I):
            continue
        desc = (c.description or "").replace("\n", " ")[:110]
        log(f"    {c.name:<40} {c.field_type:<10} {desc}")
    return [c.name for c in t.schema]


def tentar(rotulo: str, funcao) -> None:
    try:
        funcao()
    except SystemExit:
        log(f"  [ABORTADO] {rotulo}: estimativa acima do limite de GB")
    except Exception as e:  # noqa: BLE001
        log(f"  [ERRO] {rotulo}: {type(e).__name__}: {str(e)[:300]}")


# ---------------------------------------------------------------------------
def parte_a(client, max_gb):
    log("\n" + "=" * 78 + "\nPARTE A — SIM: causas externas, maternas e neonatais\n" + "=" * 78)
    cols = tentar("esquema SIM", lambda: esquema(
        client, SIM, r"^(ano|sigla_uf|sexo|idade|data_|causa|tipo_obito|obito_|local|circunst|raca|escol)"))

    def contagens():
        q = f"""
        SELECT ano,
          COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'V01' AND 'V89')                          AS transito,
          COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'X85' AND 'Y09' AND sexo = '2')           AS agressao_mulheres_sexo2,
          COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'X85' AND 'Y09' AND sexo = 'feminino')    AS agressao_mulheres_feminino,
          COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'X85' AND 'Y09')                          AS agressao_total,
          COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'Y35' AND 'Y36')                          AS intervencao_legal,
          COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'O00' AND 'O99')                          AS causas_maternas,
          COUNTIF(data_obito IS NOT NULL AND data_nascimento IS NOT NULL
                  AND DATE_DIFF(data_obito, data_nascimento, DAY) < 28)                        AS neonatais_por_data,
          COUNT(*)                                                                             AS obitos_total
        FROM `{SIM}`
        WHERE ano BETWEEN 2012 AND 2023 AND tipo_obito = 'nao-fetal'
        GROUP BY ano ORDER BY ano
        """
        log("\n  Contagens nacionais por ano (comparar com a ordem de grandeza publicada pelo Ministério da Saúde):")
        mostrar(executar(client, q, [], max_gb, "SIM causas"))
    tentar("contagens SIM", contagens)

    def valores_sexo():
        q = f"SELECT sexo, COUNT(*) AS n FROM `{SIM}` WHERE ano = 2019 GROUP BY sexo ORDER BY n DESC"
        log("\n  Valores de 'sexo' em 2019 (para escolher o filtro certo):")
        mostrar(executar(client, q, [], max_gb, "SIM sexo"))
    tentar("sexo SIM", valores_sexo)

    def valores_idade():
        q = f"""SELECT idade IS NULL AS idade_nula, data_nascimento IS NULL AS nasc_nulo, COUNT(*) AS n
                FROM `{SIM}` WHERE ano = 2019 AND tipo_obito = 'nao-fetal' GROUP BY 1, 2 ORDER BY n DESC"""
        log("\n  Preenchimento de idade e data de nascimento em 2019:")
        mostrar(executar(client, q, [], max_gb, "SIM idade"))
    tentar("idade SIM", valores_idade)


# ---------------------------------------------------------------------------
def parte_b(client, max_gb):
    log("\n" + "=" * 78 + "\nPARTE B — SINASC: pré-natal e idade da mãe\n" + "=" * 78)
    cols = []

    def esq():
        nonlocal cols
        cols = esquema(client, SINASC, r"consult|idade_mae|gestac|parto|^ano$|sigla_uf|peso|raca|escol")
    tentar("esquema SINASC", esq)

    for padrao in (r"consult", r"gestac", r"parto"):
        for c in [c for c in cols if re.search(padrao, c, re.I)][:3]:
            def dist(c=c):
                q = f"SELECT CAST({c} AS STRING) AS valor, COUNT(*) AS n FROM `{SINASC}` WHERE ano = 2019 GROUP BY 1 ORDER BY n DESC LIMIT 15"
                log(f"\n  Distribuição de '{c}' em 2019:")
                mostrar(executar(client, q, [], max_gb, f"SINASC {c}"))
            tentar(f"SINASC {c}", dist)

    def idade_mae():
        q = f"""SELECT ano,
                  COUNT(*) AS nascidos,
                  COUNTIF(idade_mae < 20) AS maes_menores_20,
                  COUNTIF(idade_mae < 15) AS maes_menores_15,
                  COUNTIF(idade_mae IS NULL) AS idade_mae_nula
                FROM `{SINASC}` WHERE ano IN (2004, 2010, 2015, 2019, 2023) GROUP BY ano ORDER BY ano"""
        log("\n  Nascimentos e idade da mãe (conferir ordem de grandeza: ~2,8 a 3 milhões de nascidos por ano):")
        mostrar(executar(client, q, [], max_gb, "SINASC idade_mae"))
    tentar("idade_mae SINASC", idade_mae)


# ---------------------------------------------------------------------------
def parte_c(client, max_gb):
    log("\n" + "=" * 78 + "\nPARTE C — INEP: indicadores educacionais\n" + "=" * 78)

    def tabelas():
        tabs = [t.table_id for t in client.list_tables(INEP_DATASET)]
        log(f"\n  Tabelas em {INEP_DATASET}: {tabs}")
        for t in tabs:
            if re.search(r"uf|estado", t, re.I):
                esquema(client, f"{INEP_DATASET}.{t}")
                q = f"SELECT MIN(ano) AS ano_min, MAX(ano) AS ano_max, COUNT(DISTINCT ano) AS anos, COUNT(*) AS linhas FROM `{INEP_DATASET}.{t}`"
                log(f"\n  Cobertura de {t}:")
                mostrar(executar(client, q, [], max_gb, f"INEP {t}"))
    tentar("INEP tabelas", tabelas)


# ---------------------------------------------------------------------------
def parte_d():
    log("\n" + "=" * 78 + "\nPARTE D — IBGE/SIDRA: analfabetismo e esperança de vida por UF\n" + "=" * 78)
    import requests

    def buscar():
        resp = requests.get("https://servicodados.ibge.gov.br/api/v3/agregados", timeout=60)
        resp.raise_for_status()
        achados = []
        for grupo in resp.json():
            for agr in grupo.get("agregados", []):
                nome = agr.get("nome", "")
                if re.search(r"analfabet|esperan[çc]a de vida|expectativa de vida|escolaridade m[ée]dia|anos de estudo", nome, re.I):
                    achados.append((agr["id"], grupo.get("nome", ""), nome))
        log(f"\n  {len(achados)} tabelas candidatas (id | pesquisa | nome):")
        for id_, pesq, nome in achados[:40]:
            log(f"    {id_:>6} | {pesq[:40]:<40} | {nome[:110]}")
        for id_, _, _ in achados[:25]:
            try:
                meta = requests.get(f"https://servicodados.ibge.gov.br/api/v3/agregados/{id_}/metadados", timeout=30).json()
                per = requests.get(f"https://servicodados.ibge.gov.br/api/v3/agregados/{id_}/periodos", timeout=30).json()
                anos = [p["id"] for p in per]
                niveis = meta.get("nivelTerritorial", {})
                n3 = "N3" in (niveis.get("Administrativo", []) or [])
                log(f"\n    Tabela {id_}: {meta.get('nome', '')[:100]}")
                log(f"      periodicidade: {meta.get('periodicidade', {}).get('frequencia')}; "
                    f"UF (N3): {'sim' if n3 else 'NÃO'}; períodos: {anos[0] if anos else '?'} a {anos[-1] if anos else '?'} ({len(anos)})")
                log("      variáveis: " + "; ".join(f"{v['id']}={v['nome'][:50]}" for v in meta.get("variaveis", [])[:4]))
            except Exception as e:  # noqa: BLE001
                log(f"    Tabela {id_}: erro ao ler metadados ({type(e).__name__})")
    tentar("SIDRA", buscar)


# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Diagnóstico das fontes dos indicadores extras")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--so", default="sim,sinasc,inep,ibge")
    parser.add_argument("--max-gb", type=float, default=100.0)
    args = parser.parse_args()
    partes = {p.strip() for p in args.so.split(",")}

    if partes & {"sim", "sinasc", "inep"}:
        client = criar_cliente(args.credenciais, args.project)
        if "sim" in partes:
            parte_a(client, args.max_gb)
        if "sinasc" in partes:
            parte_b(client, args.max_gb)
        if "inep" in partes:
            parte_c(client, args.max_gb)
    if "ibge" in partes:
        parte_d()

    destino = Path(__file__).resolve().parent / "diagnostico_indicadores_extras.txt"
    destino.write_text("\n".join(LINHAS), encoding="utf-8")
    print(f"\n[OK] Diagnóstico gravado em {destino}")


if __name__ == "__main__":
    main()
