"""
ETL — indicadores extras de Saúde e Segurança por UF (SIM e SINASC, via Base dos Dados)

Fontes:
  br_ms_sim.microdados    (mortalidade)   — filtro tipo_obito = 'nao-fetal'
  br_ms_sinasc.microdados (nascidos vivos)

Saídas (data/):
  seguranca_extras_uf.csv
      ano, sigla_uf, obitos_transito, obitos_mulheres_agressao, obitos_mulheres_indeterminada,
      populacao, taxa_transito_100mil, taxa_mulheres_agressao_100mil, pct_indeterminada_mulheres
  saude_materno_infantil_uf.csv
      ano, sigla_uf, nascidos_vivos, obitos_maternos, razao_mortalidade_materna_100mil,
      razao_mortalidade_materna_3anos, pct_maes_menores_20, pct_prematuros, pct_baixo_peso,
      pct_cesareas, pct_prenatal_7mais (se a coluna do SINASC for identificada), mais as contagens

Definições (decididas com o diagnóstico de 2026-11-25):
  - Mortes no trânsito: causa básica CID-10 V01-V89 (acidentes de transporte terrestre).
  - Mortes de mulheres por agressão: X85-Y09 com sexo = 'feminino'. É um indicador aproximado
    de feminicídio, NÃO a tipificação legal. Taxa por 100 mil habitantes (população total; a
    população feminina por UF não está nos CSVs). Herda o aviso dos homicídios: a categoria de
    intenção indeterminada (Y10-Y34) absorve parte dos casos; por isso sai também o percentual.
  - Razão de mortalidade materna: óbitos com causa básica O00-O99, EXCETO O96 e O97 (morte materna
    tardia), por 100 mil nascidos vivos. É uma definição simplificada: o Ministério da Saúde também
    inclui alguns códigos fora do capítulo O quando a declaração marca gravidez ou puerpério, então
    este número tende a ficar um pouco abaixo do publicado. Números pequenos em UFs pequenas fazem a
    razão oscilar muito: por isso há também a razão de 3 anos (soma dos óbitos / soma dos nascidos).
  - Gravidez na adolescência: % de nascidos vivos de mães com menos de 20 anos.
  - Prematuros: % com menos de 37 semanas (entre os nascidos com gestação informada).
  - Baixo peso: % com menos de 2.500 g (entre os com peso informado).
  - Cesáreas: % com tipo_parto = '2' (entre os com tipo informado).
  - Pré-natal adequado: % com 7 ou mais consultas. A coluna não apareceu no filtro do diagnóstico;
    o script procura colunas com 'consult' ou 'natal' no esquema, imprime as candidatas e só usa
    uma se os valores forem inequívocos. Pode ser forçada com --coluna-prenatal NOME.
  - Intervenção policial (Y35-Y36) NÃO é extraída: o SIM registra poucos casos (2,3 mil em 2023)
    frente ao que as polícias e o Fórum Brasileiro de Segurança Pública contabilizam.
  - Mortalidade neonatal NÃO é extraída: é redundante com a mortalidade infantil (IBGE) e a idade
    em dias só é recuperável pela data de nascimento, ausente em parte dos registros.

Requer: pip install google-cloud-bigquery db-dtypes pandas --user (bq_utils.py na mesma pasta)
        data/pib_per_capita_uf.csv (população) para as taxas por 100 mil habitantes

Uso:
    python sim_sinasc_extras.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import ESTADOS_SIGLA, DATA_DIR, salvar_csv

SIM = "basedosdados.br_ms_sim.microdados"
SINASC = "basedosdados.br_ms_sinasc.microdados"

QUERY_SIM = f"""
SELECT
  ano, sigla_uf,
  COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'V01' AND 'V89') AS obitos_transito,
  COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'X85' AND 'Y09' AND sexo = 'feminino') AS obitos_mulheres_agressao,
  COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'Y10' AND 'Y34' AND sexo = 'feminino') AS obitos_mulheres_indeterminada,
  COUNTIF(SUBSTR(causa_basica, 1, 3) BETWEEN 'O00' AND 'O99'
          AND SUBSTR(causa_basica, 1, 3) NOT IN ('O96', 'O97')) AS obitos_maternos
FROM `{SIM}`
WHERE ano BETWEEN @ano_inicio AND @ano_fim AND tipo_obito = 'nao-fetal'
GROUP BY ano, sigla_uf
ORDER BY ano, sigla_uf
"""

QUERY_SINASC = """
SELECT
  ano, sigla_uf,
  COUNT(*) AS nascidos_vivos,
  COUNTIF(idade_mae < 20) AS nascidos_mae_menor_20,
  COUNTIF(idade_mae IS NOT NULL) AS nascidos_idade_mae_informada,
  COUNTIF(semana_gestacao IS NOT NULL) AS nascidos_gestacao_informada,
  COUNTIF(semana_gestacao < 37) AS nascidos_prematuros,
  COUNTIF(peso BETWEEN 1 AND 9998) AS nascidos_peso_informado,
  COUNTIF(peso BETWEEN 1 AND 2499) AS nascidos_baixo_peso,
  COUNTIF(tipo_parto IN ('1', '2')) AS partos_tipo_informado,
  COUNTIF(tipo_parto = '2') AS partos_cesareos{extra}
FROM `{tabela}`
WHERE ano BETWEEN @ano_inicio AND @ano_fim
GROUP BY ano, sigla_uf
ORDER BY ano, sigla_uf
"""


def _params(ano_inicio: int, ano_fim: int) -> list:
    return [
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]


def _ufs_validas(df: pd.DataFrame, rotulo: str) -> pd.DataFrame:
    validas = set(ESTADOS_SIGLA.values())
    ruins = df[~df["sigla_uf"].isin(validas)]
    if not ruins.empty:
        print(f"[INFO] {rotulo}: removidas {len(ruins)} linhas com UF inválida: "
              f"{sorted(ruins['sigla_uf'].astype(str).unique())}")
        df = df[df["sigla_uf"].isin(validas)].copy()
    por_ano = df.groupby("ano")["sigla_uf"].nunique()
    if (por_ano != 27).any():
        print(f"[AVISO] {rotulo}: anos com número de UFs diferente de 27: "
              f"{por_ano[por_ano != 27].to_dict()}", file=sys.stderr)
    return df


# ---------------------------------------------------------------------------
# Detecção da coluna de pré-natal no SINASC
# ---------------------------------------------------------------------------
def descobrir_prenatal(client, max_gb: float, forcada: str = None):
    """Devolve (expr_informado, expr_adequado, descricao) ou None se não for inequívoco."""
    tabela = client.get_table(SINASC)
    candidatas = [c for c in tabela.schema if re.search(r"consult|natal", c.name, re.I)]
    print("\nColunas do SINASC com 'consult' ou 'natal':")
    if not candidatas:
        print("  (nenhuma)")
    for c in candidatas:
        print(f"  {c.name:<40} {c.field_type:<10} {(c.description or '')[:100]}")
    if forcada:
        escolhida = next((c for c in tabela.schema if c.name == forcada), None)
        if escolhida is None:
            print(f"[AVISO] --coluna-prenatal {forcada} não existe no SINASC; pré-natal ignorado.", file=sys.stderr)
            return None
    else:
        boas = [c for c in candidatas if re.search(r"consult", c.name, re.I) and not re.search(r"mes|m[eê]s", c.name, re.I)]
        if len(boas) != 1:
            print("[AVISO] Não há uma única coluna de consultas de pré-natal; pré-natal ignorado "
                  "(rode de novo com --coluna-prenatal NOME).", file=sys.stderr)
            return None
        escolhida = boas[0]

    nome = escolhida.name
    q = f"SELECT CAST({nome} AS STRING) AS valor, COUNT(*) AS n FROM `{SINASC}` WHERE ano = 2019 GROUP BY 1 ORDER BY n DESC LIMIT 40"
    dist = executar(client, q, [], max_gb, f"SINASC valores de {nome}")
    print(f"\nValores de '{nome}' em 2019:")
    print(dist.to_string(index=False))
    valores = {str(v) for v in dist["valor"].dropna()}
    numericos = {int(v) for v in valores if re.fullmatch(r"\d+", v)}

    if valores and valores <= {"1", "2", "3", "4", "9"}:        # faixas: 4 = 7 ou mais
        return (f"CAST({nome} AS STRING) IN ('1','2','3','4')", f"CAST({nome} AS STRING) = '4'",
                f"{nome} (faixas; código 4 = 7 ou mais consultas)")
    if numericos and len(numericos) == len(valores) and max(numericos) >= 20:   # contagem
        return (f"SAFE_CAST({nome} AS INT64) BETWEEN 0 AND 90", f"SAFE_CAST({nome} AS INT64) >= 7",
                f"{nome} (contagem; 7 ou mais)")
    print(f"[AVISO] Valores de {nome} não reconhecidos como faixas (1-4, 9) nem contagem; pré-natal ignorado.",
          file=sys.stderr)
    return None


# ---------------------------------------------------------------------------
def _juntar_populacao(df: pd.DataFrame) -> pd.DataFrame:
    caminho = DATA_DIR / "pib_per_capita_uf.csv"
    if not caminho.exists():
        print(f"[AVISO] {caminho} não encontrado; taxas por 100 mil habitantes ficarão vazias.", file=sys.stderr)
        df["populacao"] = pd.NA
        return df
    pop = pd.read_csv(caminho)[["ano", "cod_uf", "populacao"]].drop_duplicates()
    pop["sigla_uf"] = pop["cod_uf"].astype(str).map(ESTADOS_SIGLA)
    df = df.merge(pop[["ano", "sigla_uf", "populacao"]], on=["ano", "sigla_uf"], how="left")
    sem = df[df["populacao"].isna()]
    if not sem.empty:
        print(f"[AVISO] {len(sem)} linhas sem população (anos {sorted(sem['ano'].unique())}).", file=sys.stderr)
    return df


def montar_seguranca(sim: pd.DataFrame) -> pd.DataFrame:
    df = _juntar_populacao(sim.copy())
    df["taxa_transito_100mil"] = df["obitos_transito"] / df["populacao"] * 100000
    df["taxa_mulheres_agressao_100mil"] = df["obitos_mulheres_agressao"] / df["populacao"] * 100000
    tot = df["obitos_mulheres_agressao"] + df["obitos_mulheres_indeterminada"]
    df["pct_indeterminada_mulheres"] = df["obitos_mulheres_indeterminada"] / tot * 100
    altos = df[df["pct_indeterminada_mulheres"] > 20]
    if not altos.empty:
        print(f"\n[AVISO] {len(altos)} UF-ano com mais de 20% das mortes violentas de mulheres de intenção "
              "indeterminada (a taxa de agressão tende a estar subestimada). Mais altas:", file=sys.stderr)
        for _, r in altos.sort_values("pct_indeterminada_mulheres", ascending=False).head(8).iterrows():
            print(f"   {int(r['ano'])} {r['sigla_uf']}: {r['pct_indeterminada_mulheres']:.1f}%", file=sys.stderr)
    return df[["ano", "sigla_uf", "obitos_transito", "obitos_mulheres_agressao", "obitos_mulheres_indeterminada",
               "populacao", "taxa_transito_100mil", "taxa_mulheres_agressao_100mil", "pct_indeterminada_mulheres"]]


def montar_saude(sim: pd.DataFrame, sinasc: pd.DataFrame, tem_prenatal: bool) -> pd.DataFrame:
    df = sinasc.merge(sim[["ano", "sigla_uf", "obitos_maternos"]], on=["ano", "sigla_uf"], how="left")
    df["obitos_maternos"] = df["obitos_maternos"].fillna(0)
    df["razao_mortalidade_materna_100mil"] = df["obitos_maternos"] / df["nascidos_vivos"] * 100000
    df = df.sort_values(["sigla_uf", "ano"])
    g = df.groupby("sigla_uf")
    mortes3 = g["obitos_maternos"].transform(lambda s: s.rolling(3, min_periods=3).sum())
    nasc3 = g["nascidos_vivos"].transform(lambda s: s.rolling(3, min_periods=3).sum())
    df["razao_mortalidade_materna_3anos"] = mortes3 / nasc3 * 100000
    pct = lambda a, b: df[a] / df[b] * 100
    df["pct_maes_menores_20"] = pct("nascidos_mae_menor_20", "nascidos_idade_mae_informada")
    df["pct_prematuros"] = pct("nascidos_prematuros", "nascidos_gestacao_informada")
    df["pct_baixo_peso"] = pct("nascidos_baixo_peso", "nascidos_peso_informado")
    df["pct_cesareas"] = pct("partos_cesareos", "partos_tipo_informado")
    colunas = ["ano", "sigla_uf", "nascidos_vivos", "obitos_maternos", "razao_mortalidade_materna_100mil",
               "razao_mortalidade_materna_3anos", "pct_maes_menores_20", "pct_prematuros", "pct_baixo_peso",
               "pct_cesareas"]
    if tem_prenatal:
        df["pct_prenatal_7mais"] = pct("prenatal_7mais", "prenatal_informado")
        colunas.append("pct_prenatal_7mais")
    colunas += [c for c in df.columns if c.startswith(("nascidos_", "partos_", "prenatal_")) and c not in colunas]
    return df[colunas]


def conferir_nacional(seg: pd.DataFrame, saude: pd.DataFrame, tem_prenatal: bool) -> None:
    n = saude.groupby("ano").agg(nasc=("nascidos_vivos", "sum"), mat=("obitos_maternos", "sum"),
                                 m20=("nascidos_mae_menor_20", "sum"), mi20=("nascidos_idade_mae_informada", "sum"),
                                 pre=("nascidos_prematuros", "sum"), gi=("nascidos_gestacao_informada", "sum"),
                                 bp=("nascidos_baixo_peso", "sum"), pi=("nascidos_peso_informado", "sum"),
                                 ces=("partos_cesareos", "sum"), ti=("partos_tipo_informado", "sum"))
    out = pd.DataFrame({
        "nascidos_mil": (n["nasc"] / 1000).round(0),
        "RMM_100mil": (n["mat"] / n["nasc"] * 1e5).round(1),
        "%mae<20": (n["m20"] / n["mi20"] * 100).round(1),
        "%prematuros": (n["pre"] / n["gi"] * 100).round(1),
        "cobertura_gestacao_%": (n["gi"] / n["nasc"] * 100).round(0),
        "%baixo_peso": (n["bp"] / n["pi"] * 100).round(1),
        "%cesareas": (n["ces"] / n["ti"] * 100).round(1),
    })
    if tem_prenatal:
        p = saude.groupby("ano")[["prenatal_7mais", "prenatal_informado"]].sum()
        out["%prenatal_7+"] = (p["prenatal_7mais"] / p["prenatal_informado"] * 100).round(1)
        out["cobertura_prenatal_%"] = (p["prenatal_informado"] / n["nasc"] * 100).round(0)
    s = seg.groupby("ano")[["obitos_transito", "obitos_mulheres_agressao"]].sum()
    out = out.join(s)
    print("\nSérie nacional (conferir ordem de grandeza; em 2019 a RMM publicada pelo Ministério da Saúde é de "
          "cerca de 55, e a de cesáreas fica perto de 57%):")
    with pd.option_context("display.width", 250, "display.max_columns", None):
        print(out.to_string())
    for col, lim in (("%mae<20", 3.0), ("%cesareas", 3.0), ("%prematuros", 2.0), ("%baixo_peso", 1.5)):
        saltos = out[col].diff().abs()
        for ano in saltos[saltos > lim].index:
            print(f"[AVISO] {col}: salto de {saltos[ano]:.1f} p.p. em {ano} (possível mudança de preenchimento)",
                  file=sys.stderr)
    for ano in out.index[out["cobertura_gestacao_%"] < 90]:
        print(f"[AVISO] {ano}: semana de gestação informada em menos de 90% dos nascimentos; "
              "% de prematuros pouco confiável nesse ano.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="ETL indicadores extras de saúde e segurança (SIM/SINASC)")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--ano-inicio", type=int, default=2004)
    parser.add_argument("--ano-fim", type=int, default=2023)
    parser.add_argument("--max-gb", type=float, default=100.0)
    parser.add_argument("--coluna-prenatal", default=None, help="Nome da coluna de consultas de pré-natal no SINASC")
    args = parser.parse_args()

    client = criar_cliente(args.credenciais, args.project)
    params = _params(args.ano_inicio, args.ano_fim)

    prenatal = descobrir_prenatal(client, args.max_gb, args.coluna_prenatal)
    extra = ""
    if prenatal:
        informado, adequado, desc = prenatal
        print(f"[INFO] Pré-natal: {desc}")
        extra = (f",\n  COUNTIF({informado}) AS prenatal_informado,\n  COUNTIF({adequado}) AS prenatal_7mais")

    sim = executar(client, QUERY_SIM, params, args.max_gb, "SIM: trânsito, mulheres, maternas")
    sim = _ufs_validas(sim, "SIM")
    sinasc = executar(client, QUERY_SINASC.format(tabela=SINASC, extra=extra), params, args.max_gb,
                      "SINASC: nascidos vivos e perfil")
    sinasc = _ufs_validas(sinasc, "SINASC")

    seg = montar_seguranca(sim)
    saude = montar_saude(sim, sinasc, tem_prenatal=bool(prenatal))
    conferir_nacional(seg, saude, tem_prenatal=bool(prenatal))

    salvar_csv(seg, "seguranca_extras_uf.csv")
    salvar_csv(saude, "saude_materno_infantil_uf.csv")


if __name__ == "__main__":
    main()
