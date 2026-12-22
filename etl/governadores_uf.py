"""
Dimensão — Governadores Eleitos por Estado e Período de Mandato

Fonte: Base dos Dados (BigQuery) — basedosdados.br_tse_eleicoes.resultados_candidato,
filtrando cargo = 'governador' e resultado = 'eleito' (funciona tanto para
eleições resolvidas no 1º turno quanto no 2º turno).

DERIVAÇÃO DO PERÍODO DE MANDATO: o TSE não publica data de posse/fim de mandato nesta
tabela — só o ano da eleição. Calculamos o período pela regra fixa da Constituição: mandato
de 4 anos, começando em 1º de janeiro do ano seguinte à eleição.
    ano_eleicao=2018 → mandato 2019-01-01 a 2022-12-31

⚠️ LIMITAÇÃO CONHECIDA: essa regra NÃO captura mandatos interrompidos por cassação,
renúncia, impeachment ou falecimento (o vice ou outra pessoa assume e passa a ser quem
executa o orçamento). A tabela reflete o CANDIDATO ELEITO, não necessariamente quem
exerceu o cargo durante todo o mandato.

⚠️ CASOS ESPECIAIS TRATADOS (herdados):
  - GOIÁS 2014: o mesmo candidato aparece em 2 turnos; duplicata trivial, mantemos o turno mais alto.
  - AMAZONAS e TOCANTINS 2014: 2 pessoas diferentes no mesmo ciclo (cassação); mantidas as duas
    linhas, com requer_revisao_manual = True e datas de mandato em branco.

NOVO NESTA VERSÃO (janela de 20 anos, eleições de 2002 a 2022):
  A janela ampliada inclui os ciclos 2002 e 2006. Nesses casos a fonte traz UMA linha por estado
  (o eleito), mesmo quando a gestão mudou de mãos no meio do mandato, então o script NÃO detecta
  esses casos sozinho. Mantemos o dicionário SUCESSOES_A_VERIFICAR, que marca esses estado-ciclos com
  sucessao_a_verificar = True e uma observação. As datas nominais do mandato continuam preenchidas
  (provisórias), mas NÃO devem ser usadas na análise por administração sem revisão manual.
  A lista é um ponto de partida, NÃO é exaustiva: outros ciclos (2010-2022) também podem ter
  sucessões não catalogadas.
  Fontes das entradas verificadas: reportagens do ConJur e do Senado sobre as cassações de 2009.

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user
    (bq_utils.py na mesma pasta)

Uso:
    python governadores_uf.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID --ano-inicio 2002 --ano-fim 2022

Saída: data/governadores_uf.csv
Colunas: ano_eleicao, sigla_uf, nome_candidato, sigla_partido, inicio_mandato, fim_mandato,
         requer_revisao_manual, sucessao_a_verificar, observacao
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import salvar_csv

# Casos com 2 pessoas DIFERENTES no mesmo ciclo (cassação) — mantidos, mas
# sinalizados para revisão manual em vez de terem o período calculado.
CASOS_CASSACAO_CONHECIDOS = {(2014, "AM"), (2014, "TO")}

# Sucessões no meio do mandato que a fonte não mostra (uma linha por estado). (ano_eleicao, UF) -> observação.
# [verificado] = confirmado em reportagem; [não verificado] = vem de memória, conferir antes de usar.
SUCESSOES_A_VERIFICAR = {
    (2006, "PB"): "[verificado] Cássio Cunha Lima cassado pelo TSE (fev/2009); assumiu José Maranhão, 2º colocado.",
    (2006, "MA"): "[verificado] Jackson Lago cassado pelo TSE (abr/2009); assumiu Roseana Sarney, 2ª colocada.",
    (2006, "TO"): "[verificado] Marcelo Miranda cassado pelo TSE (2009); Carlos Gaguim, presidente da Assembleia, assumiu interinamente (set/2009) para um mandato-tampão; confirmar datas e quem completou o mandato.",
    (2006, "DF"): "[não verificado] José Roberto Arruda teria sido afastado em 2010 (crise política); conferir quem exerceu o governo e as datas.",
    (2002, "DF"): "[não verificado] Joaquim Roriz teria renunciado em 2006 (candidatura ao Senado), com o vice assumindo; conferir datas.",
    (2018, "RJ"): "[não verificado] Wilson Witzel teria sofrido impeachment em 2021, com Cláudio Castro assumindo; conferir datas.",
}

QUERY = """
SELECT
  ano AS ano_eleicao,
  sigla_uf,
  turno,
  nome_candidato,
  sigla_partido
FROM `basedosdados.br_tse_eleicoes.resultados_candidato`
WHERE cargo = 'governador'
  AND resultado = 'eleito'
  AND ano BETWEEN @ano_inicio AND @ano_fim
ORDER BY ano, sigla_uf, turno
"""


def buscar_governadores(credenciais_path: str, project_id: str, ano_inicio: int, ano_fim: int,
                        max_gb: float) -> pd.DataFrame:
    client = criar_cliente(credenciais_path, project_id)
    params = [
        bigquery.ScalarQueryParameter("ano_inicio", "INT64", ano_inicio),
        bigquery.ScalarQueryParameter("ano_fim", "INT64", ano_fim),
    ]
    df = executar(client, QUERY, params, max_gb, "governadores")
    if df.empty:
        return df

    # --- Passo 1: resolver duplicatas do MESMO candidato em turnos diferentes
    # (caso Goiás) — mantém só o turno mais alto por (ano, uf, candidato).
    df = df.sort_values("turno").drop_duplicates(
        subset=["ano_eleicao", "sigla_uf", "nome_candidato", "sigla_partido"], keep="last"
    )

    # --- Passo 2: identificar linhas ainda duplicadas por (ano, uf) — agora
    # só sobram os casos de cassação com pessoas DIFERENTES.
    contagem = df.groupby(["ano_eleicao", "sigla_uf"])["nome_candidato"].transform("count")
    df["requer_revisao_manual"] = contagem > 1

    casos_nao_catalogados = set(
        df.loc[df["requer_revisao_manual"], ["ano_eleicao", "sigla_uf"]]
        .apply(tuple, axis=1)
        .unique()
    ) - CASOS_CASSACAO_CONHECIDOS
    if casos_nao_catalogados:
        print(
            f"[AVISO] Novos casos de duplicata não catalogados encontrados: {casos_nao_catalogados}. "
            "Investigar manualmente antes de confiar no período de mandato desses estados/anos.",
            file=sys.stderr,
        )

    # --- Passo 3: marcar sucessões conhecidas ou a verificar (não aparecem como duplicata)
    chaves = list(zip(df["ano_eleicao"], df["sigla_uf"]))
    df["sucessao_a_verificar"] = [k in SUCESSOES_A_VERIFICAR for k in chaves]
    df["observacao"] = [SUCESSOES_A_VERIFICAR.get(k, "") for k in chaves]

    df["inicio_mandato"] = pd.NaT
    df["fim_mandato"] = pd.NaT
    linhas_normais = ~df["requer_revisao_manual"]
    df.loc[linhas_normais, "inicio_mandato"] = pd.to_datetime(
        (df.loc[linhas_normais, "ano_eleicao"] + 1).astype(str) + "-01-01"
    )
    df.loc[linhas_normais, "fim_mandato"] = pd.to_datetime(
        (df.loc[linhas_normais, "ano_eleicao"] + 4).astype(str) + "-12-31"
    )

    return df.drop(columns="turno").sort_values(["ano_eleicao", "sigla_uf"])


def validar(df: pd.DataFrame) -> None:
    por_ciclo = df.groupby("ano_eleicao")["sigla_uf"].nunique()
    print("\nUFs por ciclo eleitoral (esperado: 27):")
    for ano, n in por_ciclo.items():
        marca = "" if n == 27 else "   <-- CONFERIR"
        print(f"  {int(ano)}: {n}{marca}")
    revisar = df[df["requer_revisao_manual"] | df["sucessao_a_verificar"]]
    if not revisar.empty:
        print(f"\n[AVISO] {len(revisar)} linhas para revisão manual antes da análise por administração:",
              file=sys.stderr)
        for _, r in revisar.iterrows():
            motivo = r["observacao"] if r["observacao"] else "duas pessoas no mesmo ciclo (cassação)"
            print(f"   {int(r['ano_eleicao'])} {r['sigla_uf']} {r['nome_candidato']}: {motivo}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Governadores eleitos por UF/período (TSE via Base dos Dados)")
    parser.add_argument("--credenciais", required=True, help="Caminho para o JSON da conta de serviço")
    parser.add_argument("--project", required=True, help="ID do seu projeto Google Cloud (faturamento)")
    parser.add_argument("--ano-inicio", type=int, default=2002, help="Ano de ELEIÇÃO inicial (não de mandato)")
    parser.add_argument("--ano-fim", type=int, default=2022, help="Ano de ELEIÇÃO final (não de mandato)")
    parser.add_argument("--max-gb", type=float, default=10.0,
                        help="Aborta se a estimativa da consulta passar deste volume (GB)")
    args = parser.parse_args()

    df = buscar_governadores(args.credenciais, args.project, args.ano_inicio, args.ano_fim, args.max_gb)
    if not df.empty:
        salvar_csv(df, "governadores_uf.csv")
        print(f"Eleições cobertas: {sorted(df['ano_eleicao'].unique())}")
        validar(df)
        print(df.head(10).to_string(index=False))
    else:
        print("[AVISO] Nenhum dado retornado.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
