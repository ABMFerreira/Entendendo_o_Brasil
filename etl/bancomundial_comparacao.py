"""
ETL — comparação internacional (Banco Mundial, API pública, sem credencial)

Baixa as séries do World Development Indicators (economia, saúde, educação, segurança, saneamento e sustentabilidade) para o Brasil, agregados (OCDE, União Europeia, América Latina e
Caribe, renda média-alta, Mundo), BRICS (calculado) e países individuais de referência.

ANTES de usar os números, o script valida cada código de série contra os metadados da API e imprime o nome
oficial; os códigos vieram de memória, então confira a coluna "nome na API" no terminal. Se um código não
existir, a série é pulada com aviso (nada quebra).

BRICS não existe como agregado no Banco Mundial: aqui é calculado só com os 5 membros originais (Brasil, Rússia,
Índia, China, África do Sul), ponderado pela população do ano, e só nos anos em que os 5 têm valor
(a Rússia tem falhas em algumas séries). Para o Gini a média ponderada é uma aproximação, e a nota diz isso.

Regra de comparabilidade: o Brasil e os demais países vêm da MESMA fonte internacional; o valor oficial
nacional (IBGE, SIM, SNIS) aparece ao lado na página, com a nota de por que difere (campo nota_comparabilidade).

Uso (pasta etl):
    python bancomundial_comparacao.py
    python bancomundial_comparacao.py --ano-inicio 2000 --ano-fim 2025

Saídas (data/):
    bm_indicadores_intl.csv   — id_ind_intl, fonte, codigo_fonte, nome, unidade, sentido, id_indicador_br, id_dimensao, nota_comparabilidade
    bm_paises.csv             — cod_pais, nome, tipo (pais|agregado), grupo
    bm_comparacao_internacional.csv — id_ind_intl, cod_pais, ano, valor
    relatorio_bancomundial.txt (pasta etl)
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import requests

from common import DATA_DIR, salvar_csv

API = "https://api.worldbank.org/v2"
RELATORIO = Path(__file__).resolve().parent / "relatorio_bancomundial.txt"
LOG = []

# id_ind_intl, código WDI, nome, unidade, sentido, id_indicador_br, id_dimensao, nota de comparabilidade
INDICADORES = [
    ("pib_per_capita_ppc", "NY.GDP.PCAP.PP.KD", "PIB per capita (PPC, US$ internacionais constantes)", "US$ PPC", 1,
     "pib_per_capita", "economia", "Paridade de poder de compra em dólares constantes; o valor oficial brasileiro (IBGE) está em reais correntes."),
    ("gini", "SI.POV.GINI", "Índice de Gini", "índice (0-100)", -1, "gini", "economia",
     "Escala 0-100 e metodologia harmonizada do Banco Mundial; o IBGE publica 0-1 com seu próprio recorte de rendimento."),
    ("desemprego", "SL.UEM.TOTL.ZS", "Desemprego, total (% da força de trabalho, estimativa modelada da OIT)", "%", -1,
     "desocupacao", "economia", "Estimativa modelada da OIT; difere da taxa de desocupação da PNAD Contínua."),
    ("inflacao", "FP.CPI.TOTL.ZG", "Inflação ao consumidor (variação anual, %)", "%", None, None, "economia",
     "Inflação média anual; o Brasil usa o IPCA. Sem sentido único: inflação muito alta ou deflação são ruins."),
    ("mortalidade_infantil", "SP.DYN.IMRT.IN", "Mortalidade infantil (por 1.000 nascidos vivos)", "óbitos/1.000 nv", -1,
     "mortalidade_infantil", "saude", "Estimativa harmonizada (UN IGME); difere da série do IBGE."),
    ("esperanca_vida", "SP.DYN.LE00.IN", "Esperança de vida ao nascer, total (anos)", "anos", 1, "esperanca_vida", "saude",
     "Estimativa das Nações Unidas (WPP); difere da projeção do IBGE."),
    ("gasto_saude_publico_pc_ppc", "SH.XPD.GHED.PP.CD", "Gasto público (governo geral) em saúde per capita (PPC, US$ correntes)",
     "US$ PPC/hab.", None, None, "saude", "Todos os níveis de governo (federal, estadual, municipal); o nível de gasto não diz sozinho se é muito ou pouco: comparar com o resultado em saúde."),
    ("gasto_saude_publico_pib", "SH.XPD.GHED.GD.ZS", "Gasto público (governo geral) em saúde (% do PIB)", "% do PIB", None,
     None, "saude", "Todos os níveis de governo."),
    ("gasto_educacao_pib", "SE.XPD.TOTL.GD.ZS", "Gasto do governo em educação (% do PIB)", "% do PIB", None, None, "educacao",
     "Dados do UNESCO Institute for Statistics; cobertura desigual por ano."),
    ("homicidios", "VC.IHR.PSRC.P5", "Homicídios intencionais (por 100.000 habitantes)", "óbitos/100 mil", -1,
     "taxa_homicidios", "seguranca", "Dado do UNODC; o valor oficial brasileiro (SIM) usa outra regra de classificação."),
    ("agua_basica", "SH.H2O.BASW.ZS", "População com serviço básico de água potável (%)", "%", 1, "saneamento_agua",
     "saneamento", "JMP (OMS/UNICEF), serviço básico; difere do atendimento por rede do SNIS (IN055)."),
    ("saneamento_basico", "SH.STA.BASS.ZS", "População com serviço básico de saneamento (%)", "%", 1,
     "saneamento_esgoto", "saneamento", "JMP (OMS/UNICEF), inclui fossa adequada; difere do atendimento por rede de esgoto do SNIS (IN056)."),
    ("emissoes_per_capita", "EN.GHG.ALL.PC.CE.AR5", "Emissões totais de GEE per capita (t CO2e)", "tCO2e/hab.", -1,
     "emissoes_per_capita_sem_mut", "sustentabilidade", "Confira no nome da API se inclui ou exclui uso da terra; o indicador brasileiro exclui."),
]

# séries derivadas de duas séries já baixadas: id, nome, unidade, sentido, dimensão, nota, (id_a, id_b), função(a, b)
DERIVADOS = [
    ("gasto_educacao_pc_ppc", "Gasto do governo em educação per capita (PPC, US$ constantes, derivado)", "US$ PPC/hab.", None,
     "educacao", "Derivado: gasto em educação (% do PIB) × PIB per capita PPC. Todos os níveis de governo; aproximação.",
     ("gasto_educacao_pib", "pib_per_capita_ppc"), lambda a, b: a / 100 * b),
]

# Séries pedidas para a Economia que o Banco Mundial NÃO atende bem (validado em 2026-11-27) e a fonte que as substitui:
#   juros reais (FR.INR.RINR): é a taxa de empréstimo bancário (no Brasil inclui cartão e cheque especial, ~37%), não a Selic;
#   dívida do governo central (GC.DOD.TOTL.GD.ZS): sem OCDE/UE/Mundo e com poucos anos; usar o FMI (dívida bruta do governo geral);
#   carga tributária do governo central (GC.TAX.TOTL.GD.ZS): só o nível central, engana num país federativo; usar a OCDE.
SEM_BRICS = {"SI.POV.GINI"}   # Gini: a Índia usa consumo (não renda) e domina o peso; o BRICS ficaria ~33 contra 50 do Brasil

AGREGADOS = [("OED", "OCDE", "ocde"), ("EUU", "União Europeia", "ue"), ("LCN", "América Latina e Caribe", "america_latina"),
             ("UMC", "Renda média-alta", "renda_media_alta"), ("WLD", "Mundo", "mundo")]
PAISES = ["BRA", "ARG", "CHL", "MEX", "COL", "PER", "URY", "USA", "CAN", "ESP", "PRT", "DEU", "FRA", "GBR", "KOR",
          "JPN", "CHN", "IND", "RUS", "ZAF"]
BRICS = ["BRA", "RUS", "IND", "CHN", "ZAF"]


def log(t=""):
    print(t)
    LOG.append(str(t))


def get(url, params=None, tentativas=6):
    for i in range(tentativas):
        try:
            r = requests.get(url, params=params, timeout=(20, 180), headers={"User-Agent": "entendendo-o-brasil/1.0"})
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            if i == tentativas - 1:
                raise
            espera = 5 * (i + 1)
            log(f"    (tentativa {i + 1} falhou: {type(e).__name__}; nova tentativa em {espera}s)")
            time.sleep(espera)


def meta_indicador(codigo):
    try:
        d = get(f"{API}/indicator/{codigo}", {"format": "json"})
        return d[1][0] if len(d) > 1 and d[1] else None
    except Exception:  # noqa: BLE001
        return None


CACHE = DATA_DIR / "_cache_bancomundial"
USAR_CACHE = True


def baixar(codigo, paises, ini, fim, lote=6):
    """Baixa em lotes de poucos países. Cada lote fica em cache em data/_cache_bancomundial: se a API der
    timeout no meio, é só rodar de novo; os lotes já baixados não são pedidos outra vez."""
    CACHE.mkdir(parents=True, exist_ok=True)
    partes = []
    for i in range(0, len(paises), lote):
        grupo = paises[i:i + lote]
        arq = CACHE / f"{codigo}_{ini}_{fim}_{'-'.join(grupo)}.json"
        if USAR_CACHE and arq.exists():
            d = json.loads(arq.read_text(encoding="utf-8"))
        else:
            d = get(f"{API}/country/{';'.join(grupo)}/indicator/{codigo}",
                    {"format": "json", "per_page": 5000, "date": f"{ini}:{fim}"})
            arq.write_text(json.dumps(d), encoding="utf-8")
        if len(d) < 2 or not d[1]:
            continue
        partes.append(pd.DataFrame([{"cod_pais": x["countryiso3code"] or x["country"]["id"], "ano": int(x["date"]),
                                     "valor": x["value"]} for x in d[1] if x["value"] is not None]))
    if not partes:
        return pd.DataFrame(columns=["cod_pais", "ano", "valor"])
    return pd.concat(partes, ignore_index=True)


def nomes_paises(codigos):
    d = get(f"{API}/country/{';'.join(codigos)}", {"format": "json", "per_page": 500})
    return {x["id"]: x["name"] for x in d[1]} if len(d) > 1 else {}


def brics(valores: pd.DataFrame, pop: pd.DataFrame):
    """valores/pop: cod_pais, ano, valor. Média ponderada pela população, só com os 5 membros presentes."""
    v = valores[valores["cod_pais"].isin(BRICS)].merge(
        pop[pop["cod_pais"].isin(BRICS)].rename(columns={"valor": "pop"}), on=["cod_pais", "ano"])
    g = v.groupby("ano")
    ok = g["cod_pais"].nunique() == len(BRICS)
    s = (v.assign(w=v["valor"] * v["pop"]).groupby("ano")[["w", "pop"]].sum())
    out = (s["w"] / s["pop"])[ok]
    return pd.DataFrame({"cod_pais": "BRICS", "ano": out.index, "valor": out.values}), sorted(ok[~ok].index.tolist())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ano-inicio", type=int, default=2000)
    ap.add_argument("--ano-fim", type=int, default=2025)
    ap.add_argument("--sem-cache", action="store_true", help="ignora o cache e baixa tudo de novo")
    a = ap.parse_args()
    global USAR_CACHE
    USAR_CACHE = not a.sem_cache
    todos = sorted(set(PAISES) | {c for c, _, _ in AGREGADOS})

    try:
        pop = baixar("SP.POP.TOTL", BRICS, a.ano_inicio, a.ano_fim)
    except Exception as e:  # noqa: BLE001
        pop = None
        log(f"[AVISO] Não foi possível baixar a população dos BRICS ({type(e).__name__}); o BRICS não será calculado "
            "nesta rodada. Rode de novo para incluí-lo (o que já foi baixado fica em cache).")
    base, linhas = {}, []
    log("Validação dos códigos (compare o nome na API com o que o indicador deveria medir):")
    for id_, cod, nome, unid, sent, br, dim, nota in INDICADORES:
        try:
            m = meta_indicador(cod)
            if m is None:
                log(f"  [AVISO] {cod}: código NÃO encontrado na API — série {id_} pulada.")
                continue
            log(f"  {id_:<34} {cod:<22} nome na API: {m['name'][:90]}")
            df = baixar(cod, todos, a.ano_inicio, a.ano_fim)
        except Exception as e:  # noqa: BLE001
            log(f"  [AVISO] {cod}: falha de rede ({type(e).__name__}); série {id_} pulada. Rode de novo para tentar outra vez.")
            continue
        if df.empty:
            log(f"  [AVISO] {cod}: sem valores no intervalo — pulada.")
            continue
        base[id_] = df
        linhas.append(dict(id_ind_intl=id_, fonte="Banco Mundial (WDI)", codigo_fonte=cod, nome=nome, unidade=unid,
                           sentido=sent, id_indicador_br=br, id_dimensao=dim, nota_comparabilidade=nota))
    for id_, nome, unid, sent, dim, nota, (ia, ib), f in DERIVADOS:
        if ia in base and ib in base:
            m = base[ia].merge(base[ib], on=["cod_pais", "ano"], suffixes=("_a", "_b"))
            d = pd.DataFrame({"cod_pais": m["cod_pais"], "ano": m["ano"], "valor": f(m["valor_a"], m["valor_b"])})
            base[id_] = d
            linhas.append(dict(id_ind_intl=id_, fonte="Banco Mundial (WDI), derivado", codigo_fonte=f"{ia}×{ib}", nome=nome,
                               unidade=unid, sentido=sent, id_indicador_br=None, id_dimensao=dim, nota_comparabilidade=nota))
            log(f"  {id_:<34} derivado de {ia} e {ib}: {len(d)} valores")
        else:
            log(f"  [AVISO] {id_}: depende de {ia} e {ib}, que não foram baixadas — pulado.")
    if not base:
        log("[ERRO] Nenhuma série baixada.")
        RELATORIO.write_text("\n".join(LOG), encoding="utf-8")
        sys.exit(1)

    series = []
    for id_, df in base.items():
        if id_ in {l_["id_ind_intl"] for l_ in linhas if l_["codigo_fonte"] in SEM_BRICS}:
            b, faltam = pd.DataFrame(columns=["cod_pais", "ano", "valor"]), []
        else:
            if pop is None:
                b, faltam = pd.DataFrame(columns=["cod_pais", "ano", "valor"]), []
            else:
                b, faltam = brics(df, pop)
        if faltam:
            log(f"  {id_}: BRICS sem valor em {len(faltam)} ano(s) (algum membro sem dado): "
                f"{faltam[:10]}{'...' if len(faltam) > 10 else ''}")
        df = pd.concat([df, b], ignore_index=True)
        df.insert(0, "id_ind_intl", id_)
        series.append(df)
    for l_ in linhas:
        if l_["codigo_fonte"] == "SI.POV.GINI":
            l_["nota_comparabilidade"] += " Sem agregados nem BRICS: a Índia mede por consumo e não por renda; compare com países individuais."

    val = pd.concat(series, ignore_index=True)
    val["ano"] = val["ano"].astype(int)
    try:
        nomes = nomes_paises(todos)
    except Exception:  # noqa: BLE001
        nomes = {}
        log("[AVISO] Não foi possível baixar os nomes dos países; usando os códigos como nome.")
    grupos = {c: g for c, _, g in AGREGADOS}
    nomes_agreg = {c: n for c, n, _ in AGREGADOS}
    paises = [dict(cod_pais=c, nome=nomes_agreg.get(c) or nomes.get(c, c), tipo="agregado" if c in grupos else "pais",
                   grupo=grupos.get(c, "referencia")) for c in todos]
    paises.append(dict(cod_pais="BRICS", nome="BRICS (Brasil, Rússia, Índia, China, África do Sul)", tipo="agregado", grupo="brics"))
    paises_df = pd.DataFrame(paises)

    log("\nÚltimo ano com valor por série (Brasil | OCDE | UE | América Latina | BRICS | Mundo):")
    for id_ in val["id_ind_intl"].unique():
        f = val[val["id_ind_intl"] == id_]
        ult = {c: f[f["cod_pais"] == c]["ano"].max() for c in ("BRA", "OED", "EUU", "LCN", "BRICS", "WLD")}
        v = {c: (f[(f["cod_pais"] == c)].sort_values("ano")["valor"].iloc[-1] if (f["cod_pais"] == c).any() else None)
             for c in ult}
        log(f"  {id_:<34} " + " | ".join(f"{c} {ult[c] if pd.notna(ult[c]) else '-'}: "
                                          f"{'' if v[c] is None else f'{v[c]:,.1f}'}" for c in ult))
    lacunas = [i for i in val["id_ind_intl"].unique()
               if val[(val["id_ind_intl"] == i) & (val["cod_pais"] == "BRA")].empty]
    if lacunas:
        log(f"\n[AVISO] Séries sem nenhum valor para o Brasil: {lacunas}")
    esperadas = [i[0] for i in INDICADORES] + [d[0] for d in DERIVADOS]
    faltou = [i for i in esperadas if i not in base]
    if faltou:
        log(f"\n[AVISO] Séries que NÃO foram baixadas (rode de novo): {faltou}")

    salvar_csv(pd.DataFrame(linhas), "bm_indicadores_intl.csv")
    salvar_csv(paises_df, "bm_paises.csv")
    salvar_csv(val[["id_ind_intl", "cod_pais", "ano", "valor"]], "bm_comparacao_internacional.csv")
    RELATORIO.write_text("\n".join(LOG), encoding="utf-8")
    print(f"\n[OK] Relatório gravado em {RELATORIO}")


if __name__ == "__main__":
    main()
