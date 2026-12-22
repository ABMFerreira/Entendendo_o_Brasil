"""
bq_utils.py — utilidades compartilhadas pelos ETLs de BigQuery (versões de 20 anos).

Colocar na mesma pasta (etl) dos scripts. Fornece:
  - criar_cliente(): cliente BigQuery a partir da chave JSON.
  - executar(): faz um dry run, imprime quantos GB a consulta vai processar, aborta se passar
    de --max-gb e só então executa de verdade.
  - variacoes_anuais(): imprime uma série anual e marca variações acima de um limite.
"""
import sys

import pandas as pd
from google.cloud import bigquery
from google.oauth2 import service_account


def criar_cliente(credenciais_path: str, project_id: str) -> bigquery.Client:
    credentials = service_account.Credentials.from_service_account_file(credenciais_path)
    return bigquery.Client(project=project_id, credentials=credentials)


def executar(client: bigquery.Client, query: str, parametros: list, max_gb: float,
             rotulo: str = "consulta") -> pd.DataFrame:
    """Estima o custo, aborta se passar de max_gb, executa e devolve um DataFrame."""
    cfg_estimativa = bigquery.QueryJobConfig(
        dry_run=True, use_query_cache=False, query_parameters=parametros
    )
    gb = client.query(query, job_config=cfg_estimativa).total_bytes_processed / 1e9
    print(f"[INFO] {rotulo}: estimativa de {gb:,.1f} GB a processar (limite: {max_gb:,.0f} GB)")
    if gb > max_gb:
        print(f"[ERRO] {rotulo}: estimativa acima do limite; abortando. "
              "Aumente --max-gb se quiser prosseguir.", file=sys.stderr)
        sys.exit(2)
    cfg = bigquery.QueryJobConfig(query_parameters=parametros)
    return client.query(query, job_config=cfg).to_dataframe()


def variacoes_anuais(serie: pd.Series, titulo: str, limite: float = 0.15, formato: str = "{:,.0f}") -> None:
    """Imprime uma série indexada por ano e marca variações anuais acima do limite."""
    print(f"\n{titulo}")
    anterior = None
    for ano, valor in serie.items():
        extra = ""
        if anterior:
            var = valor / anterior - 1
            extra = f"  ({var:+.1%})"
            if abs(var) > limite:
                extra += f"   <-- VARIAÇÃO ACIMA DE {limite:.0%}, CONFERIR"
        print(f"  {int(ano)}: {formato.format(valor)}{extra}")
        anterior = valor
