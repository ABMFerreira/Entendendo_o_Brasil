"""
diagnostico_desocupacao.py

Objetivo: entender por que a tabela 6396 (variável 4099) não devolve valores
para quase todos os trimestres de 2020-2022 (2020: 1 de 4; 2021: 0 de 4; 2022: 3 de 4),
apesar de a API listar os períodos.

O script:
  1. Para cada tabela candidata (6396 e outras de taxa de desocupação da PNAD Contínua),
     mostra nome, variável escolhida e quantos períodos existem por ano.
  2. Para os anos 2019-2023, mostra quantas UFs têm valor numérico em cada período.
  3. Imprime os valores BRUTOS (texto que a API devolve) de uma UF (SP) nesses períodos,
     para ver se vêm vazios ('...', '-') ou se faltam.

Uso (a partir da pasta etl):
    python diagnostico_desocupacao.py

A saída também é gravada em diagnostico_desocupacao.txt.
"""
import sys
from collections import Counter

import requests

BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
TABELAS = [6396, 4095, 4099, 6381]
ANO_INI, ANO_FIM = 2019, 2023
UF_AMOSTRA = "35"  # São Paulo

LINHAS = []


def log(texto=""):
    print(texto)
    LINHAS.append(str(texto))


def get(url, params=None):
    r = requests.get(url, params=params, timeout=90)
    r.raise_for_status()
    return r.json()


def escolher_variavel(meta):
    for v in meta.get("variaveis", []):
        if v["nome"].lower().startswith("taxa de desocupação"):
            return v
    return None


def classificacao_total(meta):
    partes = []
    for c in meta.get("classificacoes", []):
        total = next((cat["id"] for cat in c.get("categorias", [])
                      if cat["nome"].strip().lower() == "total"), None)
        if total is None:
            return None, c["nome"]
        partes.append(f"{c['id']}[{total}]")
    return "|".join(partes), None


def numerico(v):
    try:
        float(str(v).replace(",", "."))
        return True
    except ValueError:
        return False


def diagnosticar(tid):
    log(f"\n=== Tabela {tid} ===")
    try:
        meta = get(f"{BASE}/{tid}/metadados")
        pids = [str(p["id"]) for p in get(f"{BASE}/{tid}/periodos")]
    except Exception as e:  # noqa: BLE001
        log(f"  não consegui ler metadados/períodos: {e}")
        return
    log(f"  nome: {meta.get('nome')}")
    nivel = meta.get("nivelTerritorial", {}).get("Administrativo", [])
    log(f"  níveis territoriais: {nivel}")
    log(f"  periodicidade: {meta.get('periodicidade')}")
    if "N3" not in nivel:
        log("  (sem nível UF)")
        return
    var = escolher_variavel(meta)
    if not var:
        log("  (nenhuma variável 'Taxa de desocupação' encontrada)")
        log("  variáveis: " + "; ".join(f"{v['id']}-{v['nome'][:50]}" for v in meta.get("variaveis", [])[:8]))
        return
    log(f"  variável: {var['id']} - {var['nome']}")
    clas, problema = classificacao_total(meta)
    if clas is None:
        log(f"  (classificação sem 'Total': {problema})")
        return
    log(f"  classificação usada: {clas or '(nenhuma)'}")

    pids_alvo = [p for p in pids if ANO_INI <= int(p[:4]) <= ANO_FIM]
    por_ano = Counter(p[:4] for p in pids_alvo)
    log("  períodos listados por ano: " + ", ".join(f"{a}:{n}" for a, n in sorted(por_ano.items())))
    if not pids_alvo:
        return

    params = {"localidades": "N3[all]"}
    if clas:
        params["classificacao"] = clas
    try:
        dados = get(f"{BASE}/{tid}/periodos/{'|'.join(pids_alvo)}/variaveis/{var['id']}", params)
    except Exception as e:  # noqa: BLE001
        log(f"  erro ao buscar valores: {e}")
        return
    resultados = dados[0].get("resultados", []) if dados else []
    if len(resultados) != 1:
        log(f"  {len(resultados)} resultados (esperado 1); não dá para resumir com segurança")
        return
    series = resultados[0]["series"]

    log("  UFs com valor numérico por período (de %d UFs):" % len(series))
    for p in pids_alvo:
        n_ok = sum(1 for s in series if numerico(s["serie"].get(p)))
        log(f"    {p}: {n_ok}")

    amostra = next((s for s in series if str(s["localidade"]["id"]) == UF_AMOSTRA), None)
    if amostra:
        log(f"  valores brutos de {amostra['localidade']['nome']}:")
        for p in pids_alvo:
            log(f"    {p}: {amostra['serie'].get(p)!r}")


def main():
    log(f"DIAGNÓSTICO DA TAXA DE DESOCUPAÇÃO — anos {ANO_INI}-{ANO_FIM}")
    for tid in TABELAS:
        diagnosticar(tid)
    with open("diagnostico_desocupacao.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(LINHAS))
    print("\n[OK] Saída gravada em diagnostico_desocupacao.txt")


if __name__ == "__main__":
    sys.exit(main())
