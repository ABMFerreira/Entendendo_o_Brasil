"""
ETL — finanças públicas comparadas (FMI DataMapper), a partir dos arquivos .xls baixados do site

Como baixar: na página do DataMapper escolha o indicador, selecione os países e use "Download data" (tabela).
Coloque os .xls na pasta data/fmi_manual/ (qualquer nome). O script identifica o indicador pelo título da tabela:
    "General government gross debt"            -> divida_bruta_gg_pib   (% do PIB)
    "Revenue (% of GDP)"      (Fiscal Monitor)  -> receita_gg_pib        (% do PIB)
    "Expenditure (% of GDP)"  (Fiscal Monitor)  -> despesa_gg_pib        (% do PIB)
Arquivos de outro indicador (ex.: crescimento do PIB) são ignorados com aviso.

Uso (pasta etl):
    python fmi_datamapper.py
Depois:
    python carregar_internacional.py --prefixo fmi --dry-run
    python carregar_internacional.py --prefixo fmi

Saídas (data/): fmi_indicadores_intl.csv, fmi_paises.csv, fmi_comparacao_internacional.csv; relatorio_fmi.txt (pasta etl)
"""
import sys
from pathlib import Path

import pandas as pd

from common import DATA_DIR, salvar_csv

ANO_MIN, ANO_MAX = 2000, 2025  # o arquivo traz projeções até 2031: ficam de fora
PASTA = DATA_DIR / "fmi_manual"
RELATORIO = Path(__file__).resolve().parent / "relatorio_fmi.txt"
NOTA_BASE = "Dados do FMI (WEO/Fiscal Monitor); os últimos anos (2024-2025) podem ser estimativas do FMI. "

# id, trecho do título (minúsculas), nome, sentido, id_indicador_br, nota
INDICADORES = [
    ("divida_bruta_gg_pib", "general government gross debt", "Dívida bruta do governo geral (% do PIB)", -1, "dbgg_pib",
     NOTA_BASE + "Metodologia do FMI; o Banco Central publica a DBGG com critério próprio, então os valores do Brasil diferem."),
    ("receita_gg_pib", "revenue (% of gdp)", "Receita total do governo geral (% do PIB)", None, None,
     NOTA_BASE + "Receita total (tributária e não tributária); é uma aproximação, não a carga tributária da OCDE/Receita Federal, que é menor."),
    ("despesa_gg_pib", "expenditure (% of gdp)", "Despesa total do governo geral (% do PIB)", None, None,
     NOTA_BASE + "Despesa total (inclui juros e transferências)."),
]
PAISES = {  # nome no FMI -> ISO3
    "Argentina": "ARG", "Brazil": "BRA", "Canada": "CAN", "Chile": "CHL", "China, People's Republic of": "CHN",
    "Colombia": "COL", "France": "FRA", "Germany": "DEU", "India": "IND", "Japan": "JPN", "Korea, Republic of": "KOR",
    "Mexico": "MEX", "Peru": "PER", "Portugal": "PRT", "Russian Federation": "RUS", "South Africa": "ZAF",
    "Spain": "ESP", "United Kingdom": "GBR", "United States": "USA", "Uruguay": "URY",
}
_log = []


def log(t=""):
    print(t)
    _log.append(t)


def ler(arq):
    # os .xls do DataMapper às vezes vêm com a estrutura do arquivo "corrompida" para o pandas; o xlrd tolera.
    if arq.suffix.lower() == ".xls":
        import xlrd
        sh = xlrd.open_workbook(str(arq), ignore_workbook_corruption=True).sheet_by_index(0)
        x = pd.DataFrame([sh.row_values(i) for i in range(sh.nrows)])
    else:
        x = pd.read_excel(arq, sheet_name=0, header=None)
    titulo = str(x.iloc[0, 0])
    anos = {}
    for j in range(1, x.shape[1]):
        try:
            anos[j] = int(float(x.iloc[0, j]))
        except (ValueError, TypeError):
            pass  # coluna "Estimates start after"
    regs = []
    for i in range(2, len(x)):
        nome = x.iloc[i, 0]
        if nome not in PAISES:
            continue
        for j, ano in anos.items():
            v = pd.to_numeric(x.iloc[i, j], errors="coerce")
            if pd.notna(v) and ANO_MIN <= ano <= ANO_MAX:
                regs.append({"cod_pais": PAISES[nome], "ano": ano, "valor": float(v)})
    return titulo, regs


def main():
    arquivos = sorted(PASTA.glob("*.xls")) + sorted(PASTA.glob("*.xlsx"))
    if not arquivos:
        print(f"[ERRO] Nenhum .xls em {PASTA}. Crie a pasta e coloque os arquivos baixados do FMI.", file=sys.stderr)
        sys.exit(1)
    linhas, vals, vistos = [], [], set()
    for arq in arquivos:
        titulo, regs = ler(arq)
        alvo = next((i for i in INDICADORES if titulo.lower().startswith(i[1])), None)
        if alvo is None:
            log(f"[AVISO] {arq.name}: indicador não reconhecido ('{titulo}'); ignorado.")
            continue
        if alvo[0] in vistos:
            log(f"[AVISO] {arq.name}: {alvo[0]} já lido em outro arquivo; ignorado.")
            continue
        if not regs:
            log(f"[AVISO] {arq.name}: sem valores para os 20 países de referência; ignorado.")
            continue
        vistos.add(alvo[0])
        log(f"{arq.name}: '{titulo}' -> {alvo[0]} ({len(regs)} valores, {len({r['cod_pais'] for r in regs})} países)")
        vals += [{"id_ind_intl": alvo[0], **r} for r in regs]
        linhas.append({"id_ind_intl": alvo[0], "fonte": "FMI DataMapper", "codigo_fonte": alvo[1], "nome": alvo[2],
                       "unidade": "% do PIB", "sentido": alvo[3], "id_indicador_br": alvo[4],
                       "id_dimensao": "economia", "nota_comparabilidade": alvo[5]})
    if not vals:
        log("Nada foi lido.")
        sys.exit(1)
    val = pd.DataFrame(vals)
    log("\nÚltimo ano com valor (Brasil e alguns comparadores):")
    for id_, g in val.groupby("id_ind_intl"):
        partes = []
        for p in ("BRA", "USA", "DEU", "CHL", "CHN"):
            gp = g[g.cod_pais == p].sort_values("ano")
            partes.append(f"{p} {int(gp.ano.iloc[-1])}: {gp.valor.iloc[-1]:.1f}" if len(gp) else f"{p} -")
        log(f"  {id_:22s} " + " | ".join(partes))
    falta = [i[0] for i in INDICADORES if i[0] not in vistos]
    if falta:
        log(f"\n[AVISO] Indicadores sem arquivo correto (não serão carregados agora): {falta}")
    nomes = {}
    if (DATA_DIR / "bm_paises.csv").exists():
        b = pd.read_csv(DATA_DIR / "bm_paises.csv")
        nomes = dict(zip(b["cod_pais"], b["nome"]))
    paises_df = pd.DataFrame([{"cod_pais": p, "nome": nomes.get(p, p), "tipo": "pais", "grupo": None}
                              for p in PAISES.values()])
    salvar_csv(pd.DataFrame(linhas), "fmi_indicadores_intl.csv")
    salvar_csv(paises_df, "fmi_paises.csv")
    salvar_csv(val, "fmi_comparacao_internacional.csv")
    RELATORIO.write_text("\n".join(_log), encoding="utf-8")
    print(f"\n[OK] Relatório gravado em {RELATORIO.name}")


if __name__ == "__main__":
    main()
