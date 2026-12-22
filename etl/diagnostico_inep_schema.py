"""
diagnostico_inep_schema.py

As medianas do inep_fluxo_uf.csv não batem com a ordem de grandeza conhecida (ex.: abandono no ensino médio
~35% e aprovação no EM ~10%, quando o esperado é abandono ~5% e aprovação ~80%; tdi_ef ~3% quando o esperado
é ~25%), e há saltos em 2023-2024. Isso sugere que os nomes das colunas não correspondem ao que pensamos.
Este script lista TODAS as colunas da tabela br_inep_indicadores_educacionais.uf com suas descrições
e imprime as linhas de SP e PE (localizacao Total, rede Estadual e Total) de 2013, 2019 e 2023,
com todas as colunas numéricas, para comparar com o que o INEP publica.

Uso:
    python diagnostico_inep_schema.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID
Saída: terminal + diagnostico_inep_schema.txt
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from bq_utils import criar_cliente, executar

TABELA = "basedosdados.br_inep_indicadores_educacionais.uf"
LINHAS = []


def log(t=""):
    print(t)
    LINHAS.append(str(t))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--credenciais", required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--max-gb", type=float, default=5.0)
    a = p.parse_args()
    client = criar_cliente(a.credenciais, a.project)

    tabela = client.get_table(TABELA)
    log(f"Colunas de {TABELA} ({len(tabela.schema)}):")
    for c in tabela.schema:
        log(f"  {c.name:<45} {c.field_type:<8} {(c.description or '')[:110]}")

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", None)
    q = f"""
    SELECT * FROM `{TABELA}`
    WHERE ano IN (2013, 2019, 2023) AND sigla_uf IN ('SP', 'PE')
      AND LOWER(localizacao) = 'total' AND rede IN ('Estadual', 'Total')
    ORDER BY sigla_uf, rede, ano
    """
    df = executar(client, q, [], a.max_gb, "INEP amostra SP/PE")
    num = [c for c in df.columns if c not in ("ano", "sigla_uf", "localizacao", "rede")]
    for _, r in df.iterrows():
        log(f"\n--- {r['sigla_uf']} | rede {r['rede']} | {int(r['ano'])} ---")
        for c in num:
            if pd.notna(r[c]):
                log(f"  {c:<45} {r[c]}")

    destino = Path(__file__).resolve().parent / "diagnostico_inep_schema.txt"
    destino.write_text("\n".join(LINHAS), encoding="utf-8")
    print(f"\n[OK] Gravado em {destino}")


if __name__ == "__main__":
    main()
