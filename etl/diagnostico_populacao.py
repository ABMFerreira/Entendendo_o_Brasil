"""
diagnostico_populacao.py

Objetivo: descobrir por que pib_per_capita_uf.csv não tem 2007, 2010, 2022 e 2023.
Hipótese: a tabela de população usada (6579) não cobre anos de Contagem/Censo
(2007, 2010) nem os anos posteriores ao Censo 2022. O script:

  1. Mostra, para cada tabela candidata do IBGE, o nome e os períodos disponíveis.
  2. Para as tabelas de população, busca a população total por UF nos anos alvo
     e compara a soma com o total nacional conhecido (Censo 2010: 190.755.799;
     Censo 2022: 203.080.756), para validar que o dado é o certo.
  3. Procura outras tabelas de população/projeção/estimativa na lista do IBGE.

Uso (a partir da pasta etl):
    python diagnostico_populacao.py

Não precisa de credenciais. Se faltar a biblioteca requests:
    pip install requests --user

A saída também é gravada em diagnostico_populacao.txt (na pasta atual).
"""

import sys

import requests

BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
ANOS_ALVO = [2007, 2010, 2022, 2023]

# Tabelas candidatas. 5938 = PIB (só se verificam os períodos).
TABELAS_POPULACAO = [6579, 200, 202, 793, 9514, 7358]
TABELA_PIB = 5938

TOTAIS_REFERENCIA = {2010: 190_755_799, 2022: 203_080_756}

LINHAS = []


def log(texto=""):
    print(texto)
    LINHAS.append(str(texto))


def get(url, params=None):
    r = requests.get(url, params=params, timeout=90)
    r.raise_for_status()
    return r.json()


def periodos(tid):
    return [str(p["id"]) for p in get(f"{BASE}/{tid}/periodos")]


def resumo_periodos(pids):
    anos = sorted({p[:4] for p in pids})
    presentes = [a for a in ANOS_ALVO if str(a) in anos]
    ausentes = [a for a in ANOS_ALVO if str(a) not in anos]
    faixa = f"{anos[0]} a {anos[-1]} ({len(anos)} anos)" if anos else "sem períodos"
    return faixa, presentes, ausentes


def escolher_variavel(meta):
    variaveis = meta.get("variaveis", [])
    for v in variaveis:
        if "população residente" in v["nome"].lower():
            return v
    for v in variaveis:
        if "população" in v["nome"].lower():
            return v
    return None


def categorias_total(meta):
    """Para cada classificação, devolve o id da categoria 'Total'. None se alguma não tiver."""
    partes = []
    for c in meta.get("classificacoes", []):
        total = None
        for cat in c.get("categorias", []):
            if cat["nome"].strip().lower() == "total":
                total = cat["id"]
                break
        if total is None:
            return None, c["nome"]
        partes.append(f"{c['id']}[{total}]")
    return "|".join(partes), None


def numero(valor):
    try:
        return float(str(valor).replace(",", "."))
    except ValueError:
        return None


def populacao_por_uf(tid, meta, variavel_id, periodo):
    clas, problema = categorias_total(meta)
    if clas is None:
        return None, f"classificação sem categoria 'Total': {problema}"
    params = {"localidades": "N3[all]"}
    if clas:
        params["classificacao"] = clas
    dados = get(f"{BASE}/{tid}/periodos/{periodo}/variaveis/{variavel_id}", params)
    if not dados or not dados[0].get("resultados"):
        return None, "resposta vazia"
    resultados = dados[0]["resultados"]
    if len(resultados) != 1:
        return None, f"{len(resultados)} resultados (esperado 1); soma ambígua"
    por_uf = {}
    for s in resultados[0]["series"]:
        v = numero(s["serie"].get(periodo))
        if v is not None:
            por_uf[s["localidade"]["id"]] = v
    return por_uf, None


def secao_tabela_populacao(tid):
    log(f"\n--- Tabela {tid} ---")
    try:
        meta = get(f"{BASE}/{tid}/metadados")
        pids = periodos(tid)
    except Exception as e:  # noqa: BLE001
        log(f"  erro ao consultar metadados/períodos: {e}")
        return
    log(f"  nome: {meta.get('nome')}")
    nivel = meta.get("nivelTerritorial", {}).get("Administrativo", [])
    log(f"  níveis territoriais: {nivel}")
    faixa, presentes, ausentes = resumo_periodos(pids)
    log(f"  períodos: {faixa}")
    log(f"  anos alvo presentes: {presentes} | ausentes: {ausentes}")

    if "N3" not in nivel:
        log("  (sem nível UF; não dá para usar direto)")
        return
    var = escolher_variavel(meta)
    if not var:
        log("  (nenhuma variável de população encontrada)")
        return
    log(f"  variável usada: {var['id']} - {var['nome']}")

    for ano in presentes:
        # escolhe o período cujo id começa com o ano (anuais: '2010')
        periodo = next(p for p in pids if p.startswith(str(ano)))
        try:
            por_uf, problema = populacao_por_uf(tid, meta, var["id"], periodo)
        except Exception as e:  # noqa: BLE001
            log(f"  {ano}: erro na consulta ({e})")
            continue
        if por_uf is None:
            log(f"  {ano}: não consegui ler ({problema})")
            continue
        soma = sum(por_uf.values())
        ref = TOTAIS_REFERENCIA.get(ano)
        comparacao = ""
        if ref:
            comparacao = f" | referência {ref:,.0f} | diferença {soma - ref:+,.0f}"
        log(f"  {ano}: {len(por_uf)} UFs, soma {soma:,.0f}{comparacao}")


def secao_pib():
    log(f"\n--- Tabela {TABELA_PIB} (PIB) ---")
    try:
        meta = get(f"{BASE}/{TABELA_PIB}/metadados")
        pids = periodos(TABELA_PIB)
    except Exception as e:  # noqa: BLE001
        log(f"  erro: {e}")
        return
    log(f"  nome: {meta.get('nome')}")
    faixa, presentes, ausentes = resumo_periodos(pids)
    log(f"  períodos: {faixa}")
    log(f"  anos alvo presentes: {presentes} | ausentes: {ausentes}")


def procurar(palavras):
    achados = []
    for pesquisa in get(BASE):
        for ag in pesquisa.get("agregados", []):
            nome = ag["nome"].lower()
            if all(p in nome for p in palavras):
                achados.append((ag["id"], pesquisa["nome"], ag["nome"]))
    return achados


def secao_busca():
    log("\n--- Outras tabelas encontradas por palavra-chave ---")
    for palavras in (["projeç", "população"], ["estimativa", "população"],
                     ["população", "residente", "unidades da federação"]):
        log(f"\n  busca: {' + '.join(palavras)}")
        try:
            achados = procurar(palavras)
        except Exception as e:  # noqa: BLE001
            log(f"  erro na busca: {e}")
            continue
        for tid, pesquisa, nome in achados[:12]:
            log(f"    {tid} | {pesquisa[:30]} | {nome[:110]}")
        if len(achados) > 12:
            log(f"    ... (+{len(achados) - 12} tabelas)")
        if not achados:
            log("    (nada encontrado)")


def main():
    log("DIAGNÓSTICO DE POPULAÇÃO / PIB — anos alvo: " + ", ".join(map(str, ANOS_ALVO)))
    secao_pib()
    for tid in TABELAS_POPULACAO:
        secao_tabela_populacao(tid)
    secao_busca()

    with open("diagnostico_populacao.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(LINHAS))
    print("\n[OK] Saída gravada em diagnostico_populacao.txt")


if __name__ == "__main__":
    sys.exit(main())
