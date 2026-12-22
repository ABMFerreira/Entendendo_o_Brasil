"""
diagnostico_ibge_extras.py

Procura no IBGE/SIDRA (sem credencial) as tabelas anuais, por UF, de:
  - taxa de analfabetismo (PNAD Contínua)
  - esperança de vida ao nascer (Projeção da População / Tábuas de mortalidade)

O diagnóstico anterior encontrou 125 tabelas candidatas, mas imprimiu só as 40 primeiras, todas do
Censo Demográfico (que tem um ano só) e do Censo do Mercosul. Este aqui ignora Censo e Mercosul,
imprime TODAS as candidatas restantes e, para cada uma, mostra se há nível UF (N3), a faixa de
períodos e as variáveis. Também lista as tabelas vizinhas da 7362 (mortalidade infantil), que
pertence à mesma pesquisa e provavelmente guarda a esperança de vida.

Uso:
    python diagnostico_ibge_extras.py
    python diagnostico_ibge_extras.py --tabelas 7362 7361 7360   (inspeciona tabelas específicas)

Saída: terminal + diagnostico_ibge_extras.txt (mesma pasta)
"""
import argparse
import re
import sys
from pathlib import Path

import requests

BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
LINHAS = []


def log(texto=""):
    print(texto)
    LINHAS.append(str(texto))


def get(url, tentativas=3):
    for i in range(tentativas):
        try:
            r = requests.get(url, timeout=90)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            if i == tentativas - 1:
                raise
            log(f"    (nova tentativa após {type(e).__name__})")


def resumo_tabela(id_):
    try:
        meta = get(f"{BASE}/{id_}/metadados")
        per = get(f"{BASE}/{id_}/periodos")
    except Exception as e:  # noqa: BLE001
        log(f"  Tabela {id_}: erro ({type(e).__name__})")
        return
    anos = [p["id"] for p in per]
    n3 = "N3" in (meta.get("nivelTerritorial", {}).get("Administrativo", []) or [])
    log(f"\n  Tabela {id_}: {meta.get('nome', '')[:130]}")
    log(f"    pesquisa: {meta.get('pesquisa')}; periodicidade: {meta.get('periodicidade', {}).get('frequencia')}; "
        f"UF (N3): {'sim' if n3 else 'NÃO'}; períodos: {anos[0] if anos else '?'} a {anos[-1] if anos else '?'} ({len(anos)})")
    log("    variáveis: " + "; ".join(f"{v['id']}={v['nome'][:60]}" for v in meta.get("variaveis", [])[:6]))
    for c in meta.get("classificacoes", [])[:5]:
        cats = "; ".join(f"{k['id']}={k['nome'][:28]}" for k in c.get("categorias", [])[:6])
        log(f"    classificação {c['id']} ({c['nome'][:40]}): {cats}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tabelas", nargs="*", default=None)
    args = parser.parse_args()

    if args.tabelas:
        for t in args.tabelas:
            resumo_tabela(t)
    else:
        log("Procurando candidatas (ignorando Censo e Mercosul)...")
        grupos = get(BASE)
        achados = []
        padrao = re.compile(r"analfabet|esperan[çc]a de vida|expectativa de vida|escolaridade m[ée]dia|anos de estudo", re.I)
        for g in grupos:
            if re.search(r"censo|mercosul", g.get("nome", ""), re.I):
                continue
            for a in g.get("agregados", []):
                if padrao.search(a.get("nome", "")):
                    achados.append((a["id"], g.get("nome", ""), a["nome"]))
        log(f"\n{len(achados)} candidatas (id | pesquisa | nome):")
        for id_, pesq, nome in achados:
            log(f"  {id_:>6} | {pesq[:45]:<45} | {nome[:120]}")
        for id_, _, _ in achados[:30]:
            resumo_tabela(id_)

        log("\nVizinhas da tabela 7362 (mortalidade infantil, mesma pesquisa):")
        for id_ in range(7355, 7366):
            try:
                meta = get(f"{BASE}/{id_}/metadados")
                n3 = "N3" in (meta.get("nivelTerritorial", {}).get("Administrativo", []) or [])
                log(f"  {id_}: {meta.get('nome', '')[:120]}  [UF: {'sim' if n3 else 'não'}]")
            except Exception:  # noqa: BLE001
                log(f"  {id_}: (sem metadados)")

    destino = Path(__file__).resolve().parent / "diagnostico_ibge_extras.txt"
    destino.write_text("\n".join(LINHAS), encoding="utf-8")
    print(f"\n[OK] Gravado em {destino}")


if __name__ == "__main__":
    main()
