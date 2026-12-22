"""
rodar_etls_bigquery.py

Roda em sequência os oito ETLs de BigQuery da janela de 20 anos e junta toda a saída
(terminal e avisos) num único arquivo, logs_etl_bigquery.txt, para você anexar na conversa.
Se um script falhar, os demais continuam; o resumo no final diz quais deram certo.

Uso (a partir da pasta etl):
    python rodar_etls_bigquery.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID

Opções:
    --so homicidios,ideb      roda só alguns (nomes: homicidios, ideb, saneamento, desmatamento,
                              despesas, governadores, emissoes,
                              extras_saude)
    --max-gb 100              repassa o limite de custo a cada script (padrão: o de cada script)

O bq_utils.py NÃO se executa direto; ele é só uma biblioteca usada por estes scripts.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

PASTA = Path(__file__).resolve().parent

SCRIPTS = {
    "homicidios": "sim_sinasc_saude.py",
    "ideb": "ideb_uf.py",
    "saneamento": "snis_saneamento.py",
    "desmatamento": "prodes_desmatamento.py",
    "despesas": "siconfi_despesas_funcao.py",
    "governadores": "governadores_uf.py",
    "emissoes": "emissoes_seeg.py",
    "extras_saude": "sim_sinasc_extras.py",
}


def main():
    parser = argparse.ArgumentParser(description="Roda os ETLs de BigQuery e junta os logs")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--so", default=None, help="Lista separada por vírgula (ex: homicidios,ideb)")
    parser.add_argument("--max-gb", type=float, default=None)
    parser.add_argument("--coluna-prenatal", default=None, help="Só para extras_saude (ex.: pre_natal_agr)")
    args = parser.parse_args()

    nomes = list(SCRIPTS)
    if args.so:
        nomes = [n.strip() for n in args.so.split(",") if n.strip()]
        desconhecidos = [n for n in nomes if n not in SCRIPTS]
        if desconhecidos:
            print(f"Nomes desconhecidos: {desconhecidos}. Válidos: {list(SCRIPTS)}")
            sys.exit(1)

    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    resumo = []
    saida_total = []

    for nome in nomes:
        script = SCRIPTS[nome]
        cmd = [sys.executable, str(PASTA / script), "--credenciais", args.credenciais, "--project", args.project]
        if args.max_gb is not None:
            cmd += ["--max-gb", str(args.max_gb)]
        if nome == "extras_saude" and args.coluna_prenatal:
            cmd += ["--coluna-prenatal", args.coluna_prenatal]
        print(f"\n>>> {nome} ({script}) ...", flush=True)
        inicio = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, cwd=str(PASTA))
        segundos = time.time() - inicio
        status = "OK" if proc.returncode == 0 else f"FALHOU (código {proc.returncode})"
        print(f"    {status} em {segundos:.0f}s", flush=True)
        resumo.append((nome, status, segundos))

        saida_total.append("=" * 78)
        saida_total.append(f"{nome} — {script} — {status} — {segundos:.0f}s")
        saida_total.append("=" * 78)
        saida_total.append("--- saída padrão ---")
        saida_total.append(proc.stdout.rstrip())
        saida_total.append("--- avisos/erros (stderr) ---")
        saida_total.append(proc.stderr.rstrip())
        saida_total.append("")

    saida_total.append("RESUMO")
    for nome, status, segundos in resumo:
        saida_total.append(f"  {nome}: {status} ({segundos:.0f}s)")

    destino = PASTA / "logs_etl_bigquery.txt"
    destino.write_text("\n".join(saida_total), encoding="utf-8")
    print(f"\nResumo:")
    for nome, status, segundos in resumo:
        print(f"  {nome}: {status}")
    print(f"\n[OK] Log completo gravado em {destino}")


if __name__ == "__main__":
    main()
