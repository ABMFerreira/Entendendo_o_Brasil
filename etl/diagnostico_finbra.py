"""
diagnostico_finbra.py

Objetivo: descobrir se a Base dos Dados tem despesa estadual por função ANTES de 2013
(a tabela br_me_siconfi.uf_despesas_funcao só começa em 2013, como mostrou o log).

O script:
  1. Tenta listar os datasets do projeto público 'basedosdados' e filtra os que parecem de
     finanças públicas (finbra, siconfi, tesouro, stn, orcament, despesa). Se a listagem for
     negada, tenta uma lista de nomes candidatos.
  2. Lista as tabelas de cada dataset encontrado.
  3. Nas tabelas que têm coluna 'ano' e cujo nome sugere UF/estado/despesa, consulta primeiro
     ano, último ano e número de anos (consulta barata, com dry run e limite --max-gb).

Uso (a partir da pasta etl):
    python diagnostico_finbra.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID

A saída também é gravada em diagnostico_finbra.txt.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bq_utils import criar_cliente, executar

PALAVRAS = ("finbra", "siconfi", "tesouro", "stn", "orcament", "despesa", "seeg", "emiss")
CANDIDATOS = ["br_me_siconfi", "br_tesouro_finbra", "br_stn_finbra", "br_stn_siconfi", "br_tn_siconfi",
              "br_seeg_emissoes"]
FILTRO_TABELA = ("uf", "estado", "despesa")

LINHAS = []


def log(texto=""):
    print(texto)
    LINHAS.append(str(texto))


def descobrir_datasets(client):
    try:
        todos = [d.dataset_id for d in client.list_datasets(project="basedosdados", max_results=2000)]
        log(f"[INFO] {len(todos)} datasets listados no projeto basedosdados.")
        return [d for d in todos if any(p in d.lower() for p in PALAVRAS)]
    except Exception as e:  # noqa: BLE001
        log(f"[AVISO] Não consegui listar os datasets ({type(e).__name__}); tentando nomes candidatos.")
        return CANDIDATOS


def main():
    parser = argparse.ArgumentParser(description="Procura despesa estadual por função antes de 2013")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--max-gb", type=float, default=5.0)
    args = parser.parse_args()

    client = criar_cliente(args.credenciais, args.project)
    datasets = descobrir_datasets(client)
    log(f"Datasets candidatos: {datasets}")

    for ds in datasets:
        log(f"\n=== {ds} ===")
        try:
            tabelas = list(client.list_tables(f"basedosdados.{ds}"))
        except Exception as e:  # noqa: BLE001
            log(f"  não existe ou sem acesso ({type(e).__name__})")
            continue
        for t in tabelas:
            nome = t.table_id
            log(f"  tabela: {nome}")
            if not any(p in nome.lower() for p in FILTRO_TABELA):
                continue
            try:
                schema = client.get_table(f"basedosdados.{ds}.{nome}").schema
            except Exception as e:  # noqa: BLE001
                log(f"    erro ao ler o esquema ({type(e).__name__})")
                continue
            colunas = [c.name for c in schema]
            if "ano" not in colunas:
                log(f"    (sem coluna 'ano'; colunas: {colunas[:8]})")
                continue
            try:
                df = executar(
                    client,
                    f"SELECT MIN(ano) AS primeiro, MAX(ano) AS ultimo, COUNT(DISTINCT ano) AS n_anos "
                    f"FROM `basedosdados.{ds}.{nome}`",
                    [], args.max_gb, f"{ds}.{nome}",
                )
                r = df.iloc[0]
                log(f"    anos: {int(r['primeiro'])} a {int(r['ultimo'])} ({int(r['n_anos'])} anos distintos)")
                log(f"    colunas: {colunas[:14]}")
            except SystemExit:
                log("    consulta abortada por passar do limite de GB")
            except Exception as e:  # noqa: BLE001
                log(f"    erro na consulta ({type(e).__name__}: {str(e)[:120]})")

    Path("diagnostico_finbra.txt").write_text("\n".join(LINHAS), encoding="utf-8")
    print("\n[OK] Saída gravada em diagnostico_finbra.txt")


if __name__ == "__main__":
    main()
