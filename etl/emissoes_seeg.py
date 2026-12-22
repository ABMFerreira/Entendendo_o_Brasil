"""
ETL — Emissões de gases de efeito estufa por UF (SEEG / Observatório do Clima)

Fonte: Base dos Dados (BigQuery) — basedosdados.br_seeg_emissoes.uf  (1970-2024, 27 UFs)
Dicionário: basedosdados.br_seeg_emissoes.dicionario

A tabela guarda gas, tipo, recorte, setor e bioma como CÓDIGOS numéricos; o script decodifica pelo
dicionário oficial. Regras (decididas com o log de 2026-11-23):
  - tipo "Emissão"            -> emissão BRUTA
  - tipo "Remoção"            -> remoções (negativas)
  - tipos "... NCI"           -> "Não Contabilizadas no Inventário" (sobretudo queimadas em vegetação
                                 nativa sem desmatamento e carbono do solo na agropecuária). Ficam em
                                 colunas separadas e NÃO entram no bruto nem no líquido: com elas o total
                                 de 2023 dava 2,70 Gt contra 2,58 Gt publicados pelo SEEG 13.
  - tipo "Bunker"             -> ignorado (combustível internacional)
  - gás: CO2e GWP-AR5 ou GWP-AR6, o que melhor reproduzir os totais publicados (o script testa os dois).
  - setor "Mudança de Uso da Terra e Floresta" (MUT) separado, porque se sobrepõe ao desmatamento.

Conferência automática contra o SEEG 13 (publicado em março/2026): bruto 2023 = 2,576 Gt, bruto
2024 = 2,145 Gt, líquido 2024 = 1,489 Gt, tolerância de 5%.

Requer:
    pip install google-cloud-bigquery db-dtypes pandas --user
    (bq_utils.py e common.py na mesma pasta)

Uso:
    python emissoes_seeg.py --credenciais ..\\credenciais\\chave.json --project SEU_PROJECT_ID
    opções: --ano-inicio 2000 --ano-fim 2024 --gas-codigo N  (força um código de gás)

Saídas (data/):
    emissoes_uf.csv         ano, sigla_uf, emissao_bruta_tco2e, emissao_bruta_sem_mut_tco2e,
                            emissao_mut_tco2e, remocoes_tco2e, emissao_liquida_tco2e,
                            emissao_nci_tco2e, remocoes_nci_tco2e, gas_codigo, gas_rotulo
    emissoes_uf_detalhe.csv ano, sigla_uf, setor, tipo, recorte (rótulos e códigos), emissao_tco2e
    seeg_dicionario_uf.csv  dicionário decodificado (gas, tipo, recorte, setor, bioma)
Obs.: valores em toneladas de CO2e. Emissões por habitante se calculam depois, no modelo de dados.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

from bq_utils import criar_cliente, executar
from common import ESTADOS_SIGLA, salvar_csv

COLUNAS_DICIONARIO = ("gas", "tipo", "recorte", "setor", "bioma")

# Referência publicada (SEEG 13, março/2026; Agência Brasil): 2023 bruto 2,576 Gt; 2024 bruto 2,145 Gt;
# 2024 líquido 1,489 Gt.
REF_BRUTA_T = {2023: 2.576e9, 2024: 2.145e9}
REF_LIQUIDA_T = {2024: 1.489e9}
REF_TOLERANCIA = 0.05

Q_DICIONARIO = """
SELECT coluna, chave, valor
FROM `basedosdados.br_seeg_emissoes.dicionario`
WHERE tabela = 'uf' AND coluna IN UNNEST(@colunas)
"""

Q_EMISSOES = """
SELECT ano, sigla_uf,
       CAST(setor AS STRING) AS setor,
       CAST(tipo AS STRING) AS tipo,
       CAST(recorte AS STRING) AS recorte,
       SUM(emissao) AS emissao
FROM `basedosdados.br_seeg_emissoes.uf`
WHERE ano BETWEEN @ano_inicio AND @ano_fim
  AND CAST(gas AS STRING) = @gas
GROUP BY ano, sigla_uf, setor, tipo, recorte
ORDER BY ano, sigla_uf
"""


def carregar_dicionario(client, max_gb: float) -> pd.DataFrame:
    params = [bigquery.ArrayQueryParameter("colunas", "STRING", list(COLUNAS_DICIONARIO))]
    dic = executar(client, Q_DICIONARIO, params, max_gb, "SEEG dicionário")
    dic["chave"] = dic["chave"].astype(str)
    dup = dic.groupby(["coluna", "chave"])["valor"].nunique()
    dup = dup[dup > 1]
    if not dup.empty:
        print(f"[AVISO] Chaves do dicionário com mais de um rótulo (uso o primeiro): {len(dup)}", file=sys.stderr)
    return dic.drop_duplicates(["coluna", "chave"]).sort_values(["coluna", "chave"]).reset_index(drop=True)


def rotulos(dic: pd.DataFrame, coluna: str) -> dict:
    d = dic[dic["coluna"] == coluna]
    return dict(zip(d["chave"], d["valor"]))


def candidatos_gas(dic: pd.DataFrame, forcado: str = None) -> dict:
    """Devolve {codigo: rotulo} dos gases a testar (CO2e GWP-AR5 e GWP-AR6, ou o código forçado)."""
    gases = rotulos(dic, "gas")
    print("\nGases no dicionário (código: rótulo):")
    for k in sorted(gases, key=lambda x: int(x) if x.isdigit() else 0):
        print(f"  {k}: {gases[k]}")
    if forcado:
        if str(forcado) not in gases:
            sys.exit(f"[ERRO] código de gás {forcado} não existe no dicionário")
        return {str(forcado): gases[str(forcado)]}
    cand = {k: v for k, v in gases.items() if re.search(r"co2\s*e.*gwp[-\s]?ar[56]", v, re.I)}
    if not cand:
        sys.exit("[ERRO] nenhum gás CO2e GWP-AR5/AR6 no dicionário; mande o log")
    return cand


def classificar_tipos(dic: pd.DataFrame) -> tuple:
    """Separa os códigos de 'tipo' em bruta, remoção, NCI (emissão e remoção) e ignorados.

    NCI = não considerado no inventário nacional (ex.: fogo, solos agrícolas): o SEEG publica o bruto
    e o líquido SEM eles, então ficam em colunas à parte e nunca entram nos totais."""
    tipos = rotulos(dic, "tipo")
    brutas, remocoes, nci_em, nci_rem = [], [], [], []
    for k, v in tipos.items():
        remocao = bool(re.search(r"remo[çc]", v, re.I))
        if re.search(r"\bNCI\b|n[ãa]o consider|n[ãa]o inventari", v, re.I):
            (nci_rem if remocao else nci_em).append(k)
        elif remocao:
            remocoes.append(k)
        elif re.search(r"l[ií]quid|bunker|internacion|biomassa|biog[eê]n|bioenerg|memo|n[ãa]o contabil", v, re.I):
            pass   # líquida duplicaria; bunker/internacional e biomassa ficam fora do bruto nacional
        elif re.search(r"emiss", v, re.I):
            brutas.append(k)
    print("\nTipos decodificados:")
    for k in sorted(tipos, key=lambda x: int(x) if x.isdigit() else 0):
        papel = ("BRUTA" if k in brutas else "REMOÇÃO" if k in remocoes else
                 "NCI emissão (à parte)" if k in nci_em else "NCI remoção (à parte)" if k in nci_rem
                 else "ignorado")
        print(f"  {k}: {tipos[k]}  -> {papel}")
    return brutas, remocoes, nci_em, nci_rem


def setores_mut(dic: pd.DataFrame) -> list:
    setores = rotulos(dic, "setor")
    mut = [k for k, v in setores.items() if re.search(r"uso da terra|\bMUT\b|floresta", v, re.I)]
    print("\nSetores decodificados:")
    for k in sorted(setores, key=lambda x: int(x) if x.isdigit() else 0):
        print(f"  {k}: {setores[k]}{'  -> MUT' if k in mut else ''}")
    return mut


def montar(df: pd.DataFrame, dic: pd.DataFrame, brutas: list, remocoes: list, mut: list,
           nci_em: list = (), nci_rem: list = ()):
    """df: ano, sigla_uf, setor, tipo, recorte (códigos), emissao. Devolve (detalhe, wide)."""
    det = df.copy()
    for col in ("setor", "tipo", "recorte"):
        det[f"{col}_cod"] = det[col].astype(str)
        det[col] = det[f"{col}_cod"].map(rotulos(dic, col)).fillna("(sem rótulo)")
    det = det.rename(columns={"emissao": "emissao_tco2e"})

    def papel(k):
        return ("bruta" if k in brutas else "remocao" if k in remocoes else
                "nci_em" if k in nci_em else "nci_rem" if k in nci_rem else "ignorado")
    det["_papel"] = det["tipo_cod"].map(papel)
    det["_mut"] = det["setor_cod"].isin(mut)

    chaves = ["ano", "sigla_uf"]
    bruta = det[det["_papel"] == "bruta"]
    soma = lambda d: d.groupby(chaves)["emissao_tco2e"].sum()
    wide = pd.DataFrame({
        "emissao_bruta_tco2e": soma(bruta),
        "emissao_bruta_sem_mut_tco2e": soma(bruta[~bruta["_mut"]]),
        "emissao_mut_tco2e": soma(bruta[bruta["_mut"]]),
        "remocoes_tco2e": soma(det[det["_papel"] == "remocao"]),
        "emissao_nci_tco2e": soma(det[det["_papel"] == "nci_em"]),
        "remocoes_nci_tco2e": soma(det[det["_papel"] == "nci_rem"]),
    }).fillna(0.0).reset_index()
    wide["emissao_liquida_tco2e"] = wide["emissao_bruta_tco2e"] + wide["remocoes_tco2e"]  # remoção é negativa
    return det.drop(columns=["_papel", "_mut"]), wide


def conferir(wide: pd.DataFrame, det: pd.DataFrame, gas_rot: str, verbose: bool = True) -> float:
    """Compara com o SEEG 13 publicado. Devolve a maior diferença relativa (nan se nada comparável)."""
    nac = wide.groupby("ano")[["emissao_bruta_tco2e", "emissao_bruta_sem_mut_tco2e", "emissao_mut_tco2e",
                               "remocoes_tco2e", "emissao_liquida_tco2e",
                               "emissao_nci_tco2e", "remocoes_nci_tco2e"]].sum()
    if verbose:
        print("\nTotais nacionais (soma das 27 UFs), em milhões de tCO2e:")
        print((nac / 1e6).round(0).astype(int).to_string())
        print(f"\nConferência com o SEEG 13 publicado ({gas_rot}):")
    difs = []
    for rotulo, serie, refs in (("bruta", "emissao_bruta_tco2e", REF_BRUTA_T),
                                ("líquida", "emissao_liquida_tco2e", REF_LIQUIDA_T)):
        for ano, ref in refs.items():
            if ano not in nac.index:
                if verbose:
                    print(f"  [AVISO] {ano} fora do intervalo pedido; conferência não feita.", file=sys.stderr)
                continue
            valor = nac.loc[ano, serie]
            dif = abs(valor / ref - 1)
            difs.append(dif)
            if verbose:
                extra = ""
                if rotulo == "bruta":
                    extra = f"; MUT {nac.loc[ano, 'emissao_mut_tco2e'] / valor:.0%} do bruto"
                print(f"  {ano} {rotulo}: {valor / 1e9:.3f} Gt (publicado {ref / 1e9:.3f}, "
                      f"diferença {valor / ref - 1:+.1%}) {'OK' if dif <= REF_TOLERANCIA else '[CONFERIR]'}{extra}")
    return max(difs) if difs else float("nan")


def avisos_gerais(wide: pd.DataFrame) -> None:
    n_ufs = wide.groupby("ano")["sigla_uf"].nunique()
    if (n_ufs != 27).any():
        print(f"[AVISO] anos com número de UFs diferente de 27: {n_ufs[n_ufs != 27].to_dict()}", file=sys.stderr)
    estranhas = wide[~wide["sigla_uf"].isin(set(ESTADOS_SIGLA.values()))]
    if not estranhas.empty:
        print(f"[AVISO] siglas fora das 27 UFs: {sorted(estranhas['sigla_uf'].unique())}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="ETL emissões de GEE por UF (SEEG via Base dos Dados)")
    parser.add_argument("--credenciais", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--ano-inicio", type=int, default=2000)
    parser.add_argument("--ano-fim", type=int, default=2024)
    parser.add_argument("--gas-codigo", default=None, help="força o código do gás (CO2e) a usar")
    parser.add_argument("--max-gb", type=float, default=10.0)
    args = parser.parse_args()

    client = criar_cliente(args.credenciais, args.project)
    dic = carregar_dicionario(client, args.max_gb)
    salvar_csv(dic, "seeg_dicionario_uf.csv")

    candidatos = candidatos_gas(dic, args.gas_codigo)
    tipos = classificar_tipos(dic)
    mut = setores_mut(dic)
    if not tipos[0]:
        sys.exit("[ERRO] nenhum tipo classificado como emissão bruta; mande o log")

    resultados = {}
    for gas_cod, gas_rot in candidatos.items():
        params = [
            bigquery.ScalarQueryParameter("ano_inicio", "INT64", args.ano_inicio),
            bigquery.ScalarQueryParameter("ano_fim", "INT64", args.ano_fim),
            bigquery.ScalarQueryParameter("gas", "STRING", gas_cod),
        ]
        df = executar(client, Q_EMISSOES, params, args.max_gb, f"SEEG emissões gás {gas_cod}")
        if df.empty:
            print(f"[AVISO] gás {gas_cod} sem linhas", file=sys.stderr)
            continue
        det, wide = montar(df, dic, tipos[0], tipos[1], mut, tipos[2], tipos[3])
        print(f"\n--- Teste do gás {gas_cod} = {gas_rot} ---")
        erro = conferir(wide, det, gas_rot, verbose=(len(candidatos) == 1))
        resultados[gas_cod] = (erro, gas_rot, det, wide)
    if not resultados:
        sys.exit("[ERRO] nenhuma linha retornada")

    melhor = min(resultados, key=lambda k: resultados[k][0] if resultados[k][0] == resultados[k][0] else 9e9)
    erro, gas_rot, det, wide = resultados[melhor]
    print(f"\n[INFO] Gás escolhido: {melhor} = {gas_rot} (maior diferença contra o publicado: {erro:.1%})")
    if erro != erro or erro > REF_TOLERANCIA:
        print(f"[CONFERIR] diferença acima de {REF_TOLERANCIA:.0%} contra o SEEG 13. "
              "Totais de 2023 por setor/tipo/recorte:", file=sys.stderr)
        d = det[det["ano"] == 2023]
        print((d.groupby(["setor", "tipo", "recorte"])["emissao_tco2e"].sum() / 1e6).round(1).to_string(),
              file=sys.stderr)
    conferir(wide, det, gas_rot, verbose=True)
    avisos_gerais(wide)
    wide["gas_codigo"] = melhor
    wide["gas_rotulo"] = gas_rot
    salvar_csv(wide, "emissoes_uf.csv")
    salvar_csv(det, "emissoes_uf_detalhe.csv")
    print(wide.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
