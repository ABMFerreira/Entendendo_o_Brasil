"""
carregar_modelo_v2.py — carrega os CSVs de data/ nas tabelas do modelo v2 do Supabase

Substitui o consolidar_supabase.py (que apagava e recriava as tabelas com to_sql). Aqui:
  - o catálogo (dimensões, indicadores com papel/sentido/aviso, quebras de série) mora neste arquivo;
  - cada CSV vira linhas de fato_indicador_v2 com numerador e denominador quando a taxa é uma razão;
  - o território 'BR' é calculado a partir das 27 UFs (razão de somas ou soma), só quando as 27 UFs existem;
  - a carga é idempotente: dentro de UMA transação, apaga os fatos e as quebras dos indicadores carregados e
    reinsere; dimensões usam INSERT ... ON CONFLICT DO UPDATE. Se algo falhar, nada muda no banco;
  - não mexe nas tabelas antigas (fato_indicador, dim_indicador, dim_estado, dim_governador).

Pré-requisito: rodar sql/001_modelo_v2.sql no Supabase (já feito).
Requer: pip install pandas psycopg2-binary python-dotenv --user
Configuração: o mesmo .env do consolidar_supabase.py (SUPABASE_DB_URL=postgresql://...).

Uso (a partir da pasta etl):
    python carregar_modelo_v2.py --dry-run     # monta tudo, confere e escreve relatorio_carga_modelo_v2.txt; não toca no banco
    python carregar_modelo_v2.py               # carrega no Supabase
"""
import argparse
import os
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd

from common import DATA_DIR, ESTADOS, ESTADOS_SIGLA, REGIAO_POR_SIGLA

UFS = set(ESTADOS_SIGLA.values())
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
RELATORIO = Path(__file__).resolve().parent / "relatorio_carga_modelo_v2.txt"
LOG = []
AVISOS = []


def log(t=""):
    print(t)
    LOG.append(str(t))


def aviso(t):
    AVISOS.append(t)
    log(f"[AVISO] {t}")


# ---------------------------------------------------------------------------
# Dimensões
# ---------------------------------------------------------------------------
DIMENSOES = [
    ("economia", "Economia", 1, "Renda, desigualdade e emprego"),
    ("saude", "Saúde", 2, "Mortalidade, saúde materno-infantil e longevidade"),
    ("educacao", "Educação", 3, "Qualidade do ensino e alfabetização"),
    ("seguranca", "Segurança", 4, "Mortes violentas e no trânsito"),
    ("saneamento", "Saneamento e urbanismo", 5, "Água e esgoto"),
    ("sustentabilidade", "Sustentabilidade", 6, "Emissões e desmatamento"),
]


# ---------------------------------------------------------------------------
# Catálogo de indicadores
# papel: pontuacao | diagnostico | contexto ; sentido: 1 maior é melhor, -1 menor é melhor, None sem juízo
# agreg: soma | razao_somas | media_simples | nao_agregavel (como calcular o território BR a partir das UFs)
# ---------------------------------------------------------------------------
CATALOGO = {}


def I(id_, nome, dim, papel, sentido, unidade, casas, fonte, per, agreg="nao_agregavel", fator=None,
      aviso_=None, desc=None):
    assert fator is None or isinstance(fator, (int, float)), f"{id_}: fator_escala inválido ({fator!r})"
    CATALOGO[id_] = dict(id_indicador=id_, nome=nome, id_dimensao=dim, papel=papel, sentido=sentido,
                         unidade=unidade, casas_decimais=casas, fonte=fonte, periodicidade=per,
                         regra_agregacao=agreg, fator_escala=fator, descricao=desc, aviso=aviso_)


# Economia
I("pib_per_capita", "PIB per capita", "economia", "pontuacao", 1, "R$/habitante", 0,
  "IBGE/SIDRA (tabelas 5938 e população)", "anual", "razao_somas", 1,
  "Valores a preços correntes; para comparar anos distantes é preciso deflacionar (IPCA em preparação).")
I("gini", "Índice de Gini (rendimento domiciliar per capita)", "economia", "pontuacao", -1, "índice (0-1)", 3,
  "IBGE/SIDRA (tabela 7435, PNAD Contínua)", "anual", desc="Série a partir de 2012 (PNAD Contínua).")
I("desocupacao", "Taxa de desocupação", "economia", "pontuacao", -1, "%", 1,
  "IBGE/SIDRA (tabela 4099, média dos trimestres)", "anual", desc="Série a partir de 2012 (PNAD Contínua).")
I("emprego_formal", "Vínculos formais por mil habitantes", "economia", "pontuacao", 1, "vínculos/1.000 hab.", 1,
  "RAIS (Base dos Dados)", "anual", "razao_somas", 1000)
I("idhm", "IDHM", "economia", "contexto", 1, "índice (0-1)", 3,
  "Atlas do Desenvolvimento Humano (Base dos Dados)", "decenal (1991, 2000, 2010)")
I("idhm_renda", "IDHM renda", "economia", "contexto", 1, "índice (0-1)", 3,
  "Atlas do Desenvolvimento Humano (Base dos Dados)", "decenal (1991, 2000, 2010)")
I("despesa_funcao", "Despesa estadual por função de governo", "economia", "contexto", None, "R$ (liquidado)", 0,
  "SICONFI (Base dos Dados)", "anual", "soma",
  aviso_="Valores nominais (R$ correntes). A versão em reais constantes e per capita depende do IPCA (em preparação). Fonte cobre 2013-2025.")

# Saúde
I("mortalidade_infantil", "Taxa de mortalidade infantil", "saude", "pontuacao", -1, "óbitos/1.000 nascidos vivos", 1,
  "IBGE/SIDRA (tabela 7362 original, série oficial corrigida)", "anual",
  aviso_="Série oficial do IBGE; usar só até 2023.")
I("rmm_3anos", "Razão de mortalidade materna (3 anos)", "saude", "pontuacao", -1, "óbitos/100.000 nascidos vivos", 1,
  "SIM e SINASC (Base dos Dados)", "anual",
  aviso_="Óbitos maternos e nascidos vivos somados em 3 anos para reduzir oscilação. Definição simplificada (CID O00-O99, exceto O96-O97). 2020-2021 refletem a covid-19.")
I("pct_maes_menores_20", "Nascidos vivos de mães com menos de 20 anos", "saude", "pontuacao", -1, "%", 1,
  "SINASC (Base dos Dados)", "anual", "razao_somas", 100)
I("pct_prenatal_7mais", "Nascidos vivos com 7 ou mais consultas de pré-natal", "saude", "pontuacao", 1, "%", 1,
  "SINASC (Base dos Dados)", "anual", "razao_somas", 100)
I("pct_cesareas", "Partos cesáreos", "saude", "diagnostico", None, "%", 1, "SINASC (Base dos Dados)",
  "anual", "razao_somas", 100)
I("pct_prematuros", "Nascidos vivos prematuros (menos de 37 semanas)", "saude", "diagnostico", -1, "%", 1,
  "SINASC (Base dos Dados)", "anual", "razao_somas", 100,
  "A semana de gestação foi preenchida em menos de 90% dos nascimentos até 2011; antes de 2012 o valor é pouco confiável.")
I("pct_baixo_peso", "Nascidos vivos com baixo peso (menos de 2.500 g)", "saude", "diagnostico", -1, "%", 1,
  "SINASC (Base dos Dados)", "anual", "razao_somas", 100)
I("esperanca_vida", "Esperança de vida ao nascer", "saude", "diagnostico", 1, "anos", 1,
  "IBGE, Projeção da População (revisão 2018, tabela 7362)", "anual",
  aviso_="Estimativa modelada do IBGE (Projeção da População, revisão 2018), não dado medido.")
I("idhm_longevidade", "IDHM longevidade", "saude", "contexto", 1, "índice (0-1)", 3,
  "Atlas do Desenvolvimento Humano (Base dos Dados)", "decenal (1991, 2000, 2010)")

# Educação
I("ideb", "IDEB (rede estadual)", "educacao", "pontuacao", 1, "índice (0-10)", 1,
  "INEP (Base dos Dados)", "bienal",
  desc="O detalhe indica a etapa (ex.: fundamental_anos_iniciais, ensino médio).")
I("analfabetismo", "Taxa de analfabetismo (15 anos ou mais)", "educacao", "pontuacao", -1, "%", 1,
  "IBGE/SIDRA (tabela 7113, PNAD Contínua anual)", "anual",
  aviso_="Série a partir de 2016; 2020 e 2021 não foram publicados.")
I("ideb_aprovacao", "Taxa de aprovação (base do IDEB)", "educacao", "diagnostico", 1, "%", 1,
  "INEP (Base dos Dados)", "bienal")
I("idhm_educacao", "IDHM educação", "educacao", "contexto", 1, "índice (0-1)", 3,
  "Atlas do Desenvolvimento Humano (Base dos Dados)", "decenal (1991, 2000, 2010)")

# Segurança
I("taxa_homicidios", "Taxa de homicídios", "seguranca", "pontuacao", -1, "óbitos/100.000 hab.", 1,
  "SIM (Base dos Dados), CID X85-Y09", "anual", "razao_somas", 100000,
  "Taxa oficial do SIM. De 2018 para 2019 o total de agressões cai cerca de 21% porque aumentou a classificação de mortes violentas como intenção indeterminada; compare anos antes e depois de 2019 com cautela.")
I("mortes_transito", "Mortes no trânsito", "seguranca", "pontuacao", -1, "óbitos/100.000 hab.", 1,
  "SIM (Base dos Dados), CID V01-V89", "anual", "razao_somas", 100000)
I("mortes_mulheres_agressao", "Mortes de mulheres por agressão", "seguranca", "diagnostico", -1,
  "óbitos/100.000 hab.", 1, "SIM (Base dos Dados), CID X85-Y09, sexo feminino", "anual", "razao_somas", 100000,
  "Aproximação de feminicídio, não a tipificação legal. Denominador: população total. Em RJ e SP mais de 70% das mortes violentas de mulheres têm intenção indeterminada, então a taxa de agressão é subestimada nesses estados.")
I("pct_indeterminada_mulheres", "Mortes violentas de mulheres de intenção indeterminada", "seguranca", "contexto",
  -1, "%", 1, "SIM (Base dos Dados)", "anual",
  desc="Participação da intenção indeterminada (CID Y10-Y34) nas mortes violentas de mulheres.")

# Saneamento
I("saneamento_agua", "Atendimento de água", "saneamento", "pontuacao", 1, "%", 1,
  "SNIS (Base dos Dados), IN055", "anual", "razao_somas", 100,
  "Alguns anos passam de 100% (SE 2002, MS 2006) por inconsistência de declaração; o gráfico limita a 100%.")
I("saneamento_esgoto", "Atendimento de esgoto", "saneamento", "pontuacao", 1, "%", 1,
  "SNIS (Base dos Dados), IN056", "anual", "razao_somas", 100,
  "Município que informa água e deixa o esgoto em branco conta como zero (critério que reproduz a série nacional do SNIS); o valor é um piso.")

# Sustentabilidade
I("emissoes_per_capita_sem_mut", "Emissões brutas sem uso da terra por habitante", "sustentabilidade", "pontuacao", -1,
  "tCO2e/habitante", 2, "SEEG (Base dos Dados)", "anual", "razao_somas", 1,
  "Emissões brutas (tCO2e, GWP AR5) sem mudança de uso da terra, divididas pela população. O uso da terra fica fora da nota porque oscila muito entre anos; aparece como diagnóstico.")
I("emissoes_brutas", "Emissões brutas totais", "sustentabilidade", "contexto", None, "tCO2e", 0, "SEEG (Base dos Dados)",
  "anual", "soma")
I("emissoes_uso_da_terra", "Emissões por mudança de uso da terra", "sustentabilidade", "diagnostico", -1, "tCO2e", 0,
  "SEEG (Base dos Dados)", "anual", "soma")
I("desmatamento_amazonia", "Desmatamento (incremento anual, Amazônia Legal)", "sustentabilidade", "diagnostico", -1,
  "km²", 0, "INPE/PRODES (Base dos Dados)", "anual", "soma",
  aviso_="Só a Amazônia Legal tem série longa; o total do Brasil aqui é a soma das UFs amazônicas, não o desmatamento nacional.")


# ---------------------------------------------------------------------------
# Quebras de série: (indicador, ano em que começa o novo regime, tipo, descrição)
# ---------------------------------------------------------------------------
QUEBRAS = [
    ("taxa_homicidios", 2019, "metodologica",
     "Aumento das mortes violentas de intenção indeterminada: o total de agressões cai cerca de 21% de 2018 para 2019."),
    ("mortes_mulheres_agressao", 2019, "metodologica",
     "Mesmo efeito da intenção indeterminada observado nos homicídios."),
    ("pct_prematuros", 2012, "metodologica",
     "A semana de gestação passou a ser preenchida em mais de 90% dos nascimentos; antes disso o valor é pouco confiável."),
    ("rmm_3anos", 2020, "evento", "Pandemia de covid-19: excesso de mortes maternas em 2020 e 2021."),
    ("analfabetismo", 2022, "evento", "Sem dados publicados em 2020 e 2021 (pandemia); a série retoma em 2022."),
    ("gini", 2012, "metodologica", "A série começa em 2012 (PNAD Contínua); antes não é comparável."),
    ("desocupacao", 2012, "metodologica", "A série começa em 2012 (PNAD Contínua); antes não é comparável."),
    ("ideb", 2021, "evento", "Edição de 2021 afetada pela pandemia (ensino remoto e avaliação adaptada)."),
    ("pib_per_capita", 2010, "populacao",
     "A população por UF passa de projeção para o Censo 2010 e para a revisão posterior; saltos pequenos entre 2009 e 2011 podem vir daí."),
]


# ---------------------------------------------------------------------------
# Leitura dos CSVs
# ---------------------------------------------------------------------------
_cache = {}


def ler(nome):
    if nome in _cache:
        return _cache[nome]
    caminho = DATA_DIR / nome
    if not caminho.exists():
        aviso(f"{caminho} não encontrado — indicadores dependentes serão pulados.")
        _cache[nome] = None
    else:
        _cache[nome] = pd.read_csv(caminho)
    return _cache[nome]


def sigla(df):
    if "sigla_uf" in df.columns:
        return df["sigla_uf"].astype(str)
    if "cod_uf" in df.columns:
        return df["cod_uf"].astype(str).str.replace(r"\.0$", "", regex=True).map(ESTADOS_SIGLA)
    if "uf" in df.columns:
        return df["uf"].astype(str)
    raise ValueError("CSV sem sigla_uf, cod_uf nem uf")


def populacao_uf():
    df = ler("pib_per_capita_uf.csv")
    if df is None:
        return None
    p = df[["ano", "cod_uf", "populacao"]].drop_duplicates().copy()
    p["sigla_uf"] = sigla(p)
    return p[["ano", "sigla_uf", "populacao"]]


# ---------------------------------------------------------------------------
# Qualidade por linha
# ---------------------------------------------------------------------------
def qualidade(df, regras):
    q = pd.Series("ok", index=df.index, dtype=object)
    n = pd.Series([None] * len(df), index=df.index, dtype=object)
    for mask, nivel, nota in regras:
        q = q.mask(mask, nivel)
        n = n.mask(mask, nota)
    return q, n


def q_pib(df):
    if "populacao_fonte" not in df.columns:
        return qualidade(df, [])
    m = df["populacao_fonte"].astype(str).str.contains("interpol", case=False, regex=True)
    return qualidade(df, [(m, "estimado", "População do ano estimada por interpolação.")])


def q_prematuros(df):
    return qualidade(df, [(df["ano"] < 2012, "aviso", "Semana de gestação informada em menos de 90% dos nascimentos.")])


def q_mulheres(df):
    if "pct_indeterminada_mulheres" not in df.columns:
        return qualidade(df, [])
    m = df["pct_indeterminada_mulheres"] > 20
    return qualidade(df, [(m, "aviso", "Mais de 20% das mortes violentas de mulheres com intenção indeterminada; taxa de agressão subestimada.")])


def q_agua(df):
    return qualidade(df, [(df["taxa_atendimento_agua"] > 100, "aviso", "Atendimento acima de 100% por inconsistência de declaração.")])


def q_mi(df):
    return qualidade(df, [(df["ano"] > 2023, "aviso", "Série oficial do IBGE: usar só até 2023.")])


def q_estimado(nota):
    return lambda df: qualidade(df, [(pd.Series(True, index=df.index), "estimado", nota)])


def filtro_despesa(df):
    if "estagio" in df.columns and df["estagio"].nunique() > 1:
        liq = [e for e in df["estagio"].dropna().unique() if "liquid" in str(e).lower()]
        escolha = liq[0] if liq else df["estagio"].mode().iloc[0]
        log(f"  despesa_funcao: estágios {sorted(map(str, df['estagio'].dropna().unique()))}; usando '{escolha}'")
        df = df[df["estagio"] == escolha]
    return df


# ---------------------------------------------------------------------------
# Especificações: de onde sai cada indicador
# valor: coluna com o valor (ou None = num/den*fator); num/den: colunas; num_mult: escala do numerador
# pop: True = o denominador vem da população do PIB (merge); detalhe: constante ou função(df)
# ---------------------------------------------------------------------------
def esp(ind, csv, valor=None, num=None, den=None, num_mult=1, pop=False, detalhe="", qual=None, filtro=None,
        pct01=False):
    return dict(ind=ind, csv=csv, valor=valor, num=num, den=den, num_mult=num_mult, pop=pop, detalhe=detalhe,
                qual=qual, filtro=filtro, pct01=pct01)


MI = "saude_materno_infantil_uf.csv"
SEG = "seguranca_extras_uf.csv"

ESPECS = [
    esp("pib_per_capita", "pib_per_capita_uf.csv", "pib_per_capita_reais", "pib_mil_reais", "populacao", 1000, qual=q_pib),
    esp("gini", "gini_uf.csv", "indice_gini"),
    esp("desocupacao", "taxa_desocupacao_uf.csv", "taxa_desocupacao_media_anual"),
    esp("emprego_formal", "emprego_formal_uf.csv", "vinculos_por_mil_habitantes", "vinculos_ativos", "populacao"),
    esp("idhm", "idhm_uf.csv", "idhm"),
    esp("idhm_renda", "idhm_uf.csv", "idhm_renda"),
    esp("idhm_educacao", "idhm_uf.csv", "idhm_educacao"),
    esp("idhm_longevidade", "idhm_uf.csv", "idhm_longevidade"),
    esp("despesa_funcao", "despesas_funcao_uf.csv", "valor_reais", detalhe=lambda d: d["funcao"].astype(str),
        filtro=filtro_despesa),
    esp("mortalidade_infantil", "mortalidade_infantil_uf_oficial.csv", "taxa_mortalidade_infantil_oficial", qual=q_mi),
    esp("rmm_3anos", MI, "razao_mortalidade_materna_3anos"),
    esp("pct_maes_menores_20", MI, "pct_maes_menores_20", "nascidos_mae_menor_20", "nascidos_idade_mae_informada"),
    esp("pct_prenatal_7mais", MI, "pct_prenatal_7mais", "prenatal_7mais", "prenatal_informado"),
    esp("pct_cesareas", MI, "pct_cesareas", "partos_cesareos", "partos_tipo_informado"),
    esp("pct_prematuros", MI, "pct_prematuros", "nascidos_prematuros", "nascidos_gestacao_informada", qual=q_prematuros),
    esp("pct_baixo_peso", MI, "pct_baixo_peso", "nascidos_baixo_peso", "nascidos_peso_informado"),
    esp("esperanca_vida", "esperanca_vida_uf.csv", "esperanca_vida",
        qual=q_estimado("Estimativa modelada (Projeção da População, revisão 2018).")),
    esp("ideb", "ideb_uf.csv", "ideb", detalhe=lambda d: d["ensino"].astype(str) + "_" + d["anos_escolares"].astype(str)),
    esp("ideb_aprovacao", "ideb_uf.csv", "taxa_aprovacao", pct01=True,
        detalhe=lambda d: d["ensino"].astype(str) + "_" + d["anos_escolares"].astype(str)),
    esp("analfabetismo", "analfabetismo_uf.csv", "taxa_analfabetismo_15mais"),
    esp("taxa_homicidios", "taxa_homicidios_uf.csv", "taxa_homicidios_100mil", "obitos_homicidio", "populacao"),
    esp("mortes_transito", SEG, "taxa_transito_100mil", "obitos_transito", "populacao"),
    esp("mortes_mulheres_agressao", SEG, "taxa_mulheres_agressao_100mil", "obitos_mulheres_agressao", "populacao",
        qual=q_mulheres),
    esp("pct_indeterminada_mulheres", SEG, "pct_indeterminada_mulheres"),
    esp("saneamento_agua", "saneamento_uf.csv", "taxa_atendimento_agua", "pop_atendida_agua", "pop_g12a_agua",
        qual=q_agua),
    # no esgoto principal (piso) o conjunto de municípios é o mesmo da água, então o denominador é pop_g12a_agua
    esp("saneamento_esgoto", "saneamento_uf.csv", "taxa_atendimento_esgoto", "pop_atendida_esgoto_piso", "pop_g12a_agua"),
    esp("emissoes_per_capita_sem_mut", "emissoes_uf.csv", None, "emissao_bruta_sem_mut_tco2e", "populacao", pop=True),
    esp("emissoes_brutas", "emissoes_uf.csv", "emissao_bruta_tco2e"),
    esp("emissoes_uso_da_terra", "emissoes_uf.csv", "emissao_mut_tco2e"),
    esp("desmatamento_amazonia", "desmatamento_uf_bioma.csv", "area_desmatada_incremento_km2",
        filtro=lambda d: d[d["bioma"].astype(str).str.contains("amaz", case=False)]),
]

COLS_FATO = ["id_indicador", "cod_territorio", "ano", "detalhe", "valor", "numerador", "denominador",
             "qualidade", "nota_qualidade"]
COD_POR_SIGLA = {v: k for k, v in ESTADOS_SIGLA.items()}


def extrair(e):
    cat = CATALOGO[e["ind"]]
    df = ler(e["csv"])
    if df is None:
        return None
    df = df.copy()
    df["sigla_uf"] = sigla(df)
    df = df[df["sigla_uf"].isin(UFS)]
    if e["pop"]:
        p = populacao_uf()
        if p is None:
            return None
        df = df.merge(p, on=["ano", "sigla_uf"], how="left")
    if e["filtro"]:
        df = e["filtro"](df)
        if df.empty:
            aviso(f"{e['ind']}: o filtro deixou o CSV vazio ({e['csv']}).")
            return None
    if e["ind"] == "saneamento_esgoto" and "pop_atendida_esgoto_piso" not in df.columns \
            and {"taxa_atendimento_esgoto", "pop_g12a_agua"} <= set(df.columns):
        # CSV gerado antes da coluna existir: taxa = pop_atendida_esgoto_piso / pop_g12a_agua (mesmo conjunto de municípios da água)
        log("  saneamento_esgoto: coluna pop_atendida_esgoto_piso ausente; numerador derivado de taxa × pop_g12a_agua / 100.")
        df["pop_atendida_esgoto_piso"] = df["taxa_atendimento_esgoto"] * df["pop_g12a_agua"] / 100
    faltam = [c for c in (e["valor"], e["num"], e["den"]) if c and c not in df.columns]
    if faltam:
        aviso(f"{e['ind']}: colunas {faltam} ausentes em {e['csv']} — indicador pulado.")
        return None
    df = df.reset_index(drop=True)
    num = pd.to_numeric(df[e["num"]], errors="coerce") * e["num_mult"] if e["num"] else None
    den = pd.to_numeric(df[e["den"]], errors="coerce") if e["den"] else None
    fator = cat["fator_escala"] or 1
    if e["valor"]:
        valor = pd.to_numeric(df[e["valor"]], errors="coerce")
    else:
        valor = num / den.where(den > 0) * fator
    if e["pct01"] and valor.max() <= 1.0:
        log(f"  {e['ind']}: valores entre 0 e 1; multiplicados por 100.")
        valor = valor * 100
    if e["valor"] and num is not None and den is not None:
        rec = num / den.where(den > 0) * fator
        dif = ((rec - valor).abs() / valor.abs().where(valor.abs() > 0)).dropna()
        if len(dif) and (dif > 0.01).mean() > 0.02:
            aviso(f"{e['ind']}: valor ≠ numerador/denominador×fator em {(dif > 0.01).mean():.1%} das linhas "
                  f"(mediana da diferença {dif.median():.2%}); agregação do Brasil pode divergir.")
    det = e["detalhe"](df) if callable(e["detalhe"]) else pd.Series(e["detalhe"], index=df.index)
    q, nota = e["qual"](df) if e["qual"] else qualidade(df, [])
    out = pd.DataFrame({
        "id_indicador": e["ind"], "cod_territorio": df["sigla_uf"].map(COD_POR_SIGLA), "ano": df["ano"].astype(int),
        "detalhe": det.astype(str), "valor": valor, "numerador": num, "denominador": den,
        "qualidade": q, "nota_qualidade": nota,
    })
    out = out.replace([np.inf, -np.inf], np.nan).dropna(subset=["valor", "cod_territorio"])
    dup = out.duplicated(["id_indicador", "cod_territorio", "ano", "detalhe"], keep="last")
    if dup.any():
        aviso(f"{e['ind']}: {int(dup.sum())} linhas duplicadas na chave (território, ano, detalhe); mantida a última.")
        out = out[~dup]
    return out


def agregar_brasil(fato):
    """Território 'BR' = razão de somas (taxas) ou soma (contagens), só com as 27 UFs presentes."""
    partes = []
    for id_, cat in CATALOGO.items():
        regra = cat["regra_agregacao"]
        if regra not in ("soma", "razao_somas"):
            continue
        f = fato[fato["id_indicador"] == id_]
        if f.empty:
            continue
        chaves = ["ano", "detalhe"]
        g = f.groupby(chaves)
        n = g["cod_territorio"].nunique()
        parcial_ok = id_ == "desmatamento_amazonia"
        if regra == "soma":
            v = g["valor"].sum()
        else:
            s = g[["numerador", "denominador"]].sum(min_count=1)
            v = s["numerador"] / s["denominador"] * (cat["fator_escala"] or 1)
        res = pd.DataFrame({"valor": v, "n": n}).reset_index()
        ok = res["n"] >= 27 if not parcial_ok else res["n"] >= 1
        pulados = res[~ok]
        if len(pulados):
            log(f"  Brasil/{id_}: {len(pulados)} ano(s)/detalhe(s) sem as 27 UFs; sem valor do Brasil "
                f"(ex.: {sorted(pulados['ano'].unique().tolist())[:6]}).")
        res = res[ok]
        if res.empty:
            continue
        res.insert(0, "id_indicador", id_)
        res["cod_territorio"] = "BR"
        if regra == "razao_somas":
            s2 = g[["numerador", "denominador"]].sum(min_count=1).reset_index()
            res = res.merge(s2, on=chaves, how="left")
        else:
            res["numerador"] = np.nan
            res["denominador"] = np.nan
        res["qualidade"] = "ok"
        res["nota_qualidade"] = None
        if parcial_ok:
            res["qualidade"] = "aviso"
            res["nota_qualidade"] = "Soma das UFs da Amazônia Legal, não o desmatamento nacional."
        # propaga o pior nível de qualidade das UFs
        pior = f.assign(r=f["qualidade"].map({"ok": 0, "estimado": 1, "aviso": 2})).groupby(chaves)["r"].max()
        pior = pior.map({0: "ok", 1: "estimado", 2: "aviso"}).rename("q_uf").reset_index()
        res = res.merge(pior, on=chaves, how="left")
        marca = (res["q_uf"] != "ok") if not parcial_ok else pd.Series(False, index=res.index)
        res.loc[marca, "qualidade"] = res.loc[marca, "q_uf"]
        res.loc[marca, "nota_qualidade"] = "Alguma UF do cálculo tem ressalva de qualidade nesse ano."
        partes.append(res[COLS_FATO])
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame(columns=COLS_FATO)


def montar_fato():
    partes = []
    for e in ESPECS:
        r = extrair(e)
        if r is None or r.empty:
            aviso(f"{e['ind']}: nenhuma linha gerada.")
            continue
        partes.append(r)
    if not partes:
        raise RuntimeError("Nenhum CSV encontrado em data/ — rode os ETLs primeiro.")
    fato = pd.concat(partes, ignore_index=True)
    br = agregar_brasil(fato)
    fato = pd.concat([fato, br], ignore_index=True)
    return fato[COLS_FATO]


def montar_territorios():
    linhas = [("BR", "pais", "Brasil", None, None, None)]
    for cod, nome in ESTADOS.items():
        s = ESTADOS_SIGLA[str(cod)] if str(cod) in ESTADOS_SIGLA else ESTADOS_SIGLA[cod]
        linhas.append((str(cod), "uf", nome, s, REGIAO_POR_SIGLA[s], "BR"))
    return pd.DataFrame(linhas, columns=["cod_territorio", "nivel", "nome", "sigla_uf", "regiao", "cod_pai"])


def montar_indicadores(fato):
    cat = pd.DataFrame(CATALOGO.values())
    cat = cat[cat["id_indicador"].isin(fato["id_indicador"].unique())].copy()
    anos = fato.groupby("id_indicador")["ano"].agg(ano_inicio="min", ano_fim="max").reset_index()
    cat = cat.merge(anos, on="id_indicador")
    cat["niveis"] = [["pais", "uf"] if r in ("soma", "razao_somas") else ["uf"] for r in cat["regra_agregacao"]]
    cat["comparavel_internacional"] = cat["id_indicador"].isin(
        ["pib_per_capita", "gini", "desocupacao", "mortalidade_infantil", "esperanca_vida", "taxa_homicidios",
         "saneamento_agua", "saneamento_esgoto", "emissoes_per_capita_sem_mut"])
    cat = cat.astype(object).where(cat.notna(), None)
    return cat


def montar_quebras(ids):
    q = pd.DataFrame(QUEBRAS, columns=["id_indicador", "ano_inicio", "tipo", "descricao"])
    return q[q["id_indicador"].isin(ids)]


def montar_exercicios():
    caminho = Path(__file__).resolve().parent / "governadores_ajustes_manuais.csv"
    if not caminho.exists():
        caminho = DATA_DIR / "governadores_ajustes_manuais.csv"
    if not caminho.exists():
        aviso("governadores_ajustes_manuais.csv não encontrado — dim_exercicio_governador não será carregada.")
        return None
    df = pd.read_csv(caminho, encoding="utf-8-sig")
    sem_acento = lambda s: unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()
    df["confianca"] = df["confianca"].map(sem_acento)
    ruins = df[~df["confianca"].isin(["alta", "media", "baixa"])]
    if len(ruins):
        aviso(f"{len(ruins)} linhas de exercício com 'confianca' fora de alta/media/baixa; descartadas.")
        df = df[df["confianca"].isin(["alta", "media", "baixa"])]
    for c in ("inicio_real", "fim_real"):
        df[c] = pd.to_datetime(df[c]).dt.date
    return df[["ano_eleicao", "sigla_uf", "nome", "tipo_exercicio", "inicio_real", "fim_real", "confianca",
               "observacao", "fonte"]].drop_duplicates(["ano_eleicao", "sigla_uf", "inicio_real"])


# ---------------------------------------------------------------------------
# Relatório
# ---------------------------------------------------------------------------
def relatorio(fato, cat, quebras, terr, exerc):
    log(f"\ndim_dimensao: {len(DIMENSOES)} linhas | dim_territorio: {len(terr)} | dim_indicador_v2: {len(cat)} | "
        f"fato_indicador_v2: {len(fato)} | dim_quebra_serie: {len(quebras)} | "
        f"dim_exercicio_governador: {0 if exerc is None else len(exerc)}")
    nao = sorted(set(CATALOGO) - set(fato["id_indicador"]))
    if nao:
        aviso(f"Indicadores do catálogo SEM dados: {nao}")
    log("\nPor indicador: linhas | anos | UFs (por ano, mín-máx) | detalhes | linhas com qualidade ≠ ok | Brasil")
    for id_, c in CATALOGO.items():
        f = fato[fato["id_indicador"] == id_]
        if f.empty:
            continue
        uf = f[f["cod_territorio"] != "BR"]
        porano = uf.groupby("ano")["cod_territorio"].nunique()
        nbr = (f["cod_territorio"] == "BR").sum()
        incompletos = porano[porano < 27]
        marca = f"  ← {len(incompletos)} ano(s) com menos de 27 UFs" if len(incompletos) else ""
        log(f"  {id_:<30} {len(f):>6} | {f['ano'].min()}-{f['ano'].max()} ({f['ano'].nunique()} anos) | "
            f"{porano.min()}-{porano.max()} | {f['detalhe'].nunique()} | {(f['qualidade'] != 'ok').sum()} | "
            f"BR {nbr}{marca}")
    log("\nValores do Brasil em 2019 e 2023 (conferência com números publicados):")
    for id_ in ("pib_per_capita", "taxa_homicidios", "mortes_transito", "saneamento_agua", "saneamento_esgoto",
                "emissoes_per_capita_sem_mut", "pct_cesareas", "pct_prenatal_7mais", "pct_maes_menores_20",
                "emprego_formal"):
        f = fato[(fato["id_indicador"] == id_) & (fato["cod_territorio"] == "BR") & fato["ano"].isin([2019, 2023])]
        if len(f):
            log("  " + id_.ljust(30) + "  ".join(f"{int(r.ano)}: {r.valor:,.2f}" for r in f.itertuples()))
    log(f"\nAvisos: {len(AVISOS)}")
    RELATORIO.write_text("\n".join(LOG), encoding="utf-8")
    print(f"\n[OK] Relatório gravado em {RELATORIO}")


# ---------------------------------------------------------------------------
# Escrita no banco
# ---------------------------------------------------------------------------
def _registros(df):
    d = df.copy().astype(object)
    d = d.where(d.notna(), None)
    return [tuple(r) for r in d.itertuples(index=False, name=None)]


def upsert(cur, tabela, df, chaves):
    from psycopg2.extras import execute_values
    cols = list(df.columns)
    upd = [c for c in cols if c not in chaves]
    acao = "update set " + ", ".join(f"{c} = excluded.{c}" for c in upd) if upd else "nothing"
    sql = f"insert into {tabela} ({', '.join(cols)}) values %s on conflict ({', '.join(chaves)}) do {acao}"
    execute_values(cur, sql, _registros(df), page_size=2000)


def gravar(dim, terr, cat, fato, quebras, exerc):
    import psycopg2
    from dotenv import load_dotenv
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    url = os.getenv("SUPABASE_DB_URL")
    if not url or "SUA_SENHA" in url:
        print(f"[ERRO] SUPABASE_DB_URL não configurada (arquivo esperado: {ENV_PATH}).", file=sys.stderr)
        sys.exit(1)
    ids = sorted(cat["id_indicador"].tolist())
    conn = psycopg2.connect(url)
    try:
        with conn:
            with conn.cursor() as cur:
                upsert(cur, "dim_dimensao", dim, ["id_dimensao"])
                upsert(cur, "dim_territorio", terr, ["cod_territorio"])
                upsert(cur, "dim_indicador_v2", cat, ["id_indicador"])
                cur.execute("delete from dim_quebra_serie where id_indicador = any(%s)", (ids,))
                cur.execute("delete from fato_indicador_v2 where id_indicador = any(%s)", (ids,))
                upsert(cur, "fato_indicador_v2", fato, ["id_indicador", "cod_territorio", "ano", "detalhe"])
                if len(quebras):
                    upsert(cur, "dim_quebra_serie", quebras, ["id_indicador", "ano_inicio", "tipo"])
                if exerc is not None and len(exerc):
                    upsert(cur, "dim_exercicio_governador", exerc, ["ano_eleicao", "sigla_uf", "inicio_real"])
        log("[OK] Carga concluída (uma transação).")
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Carrega os CSVs no modelo v2 do Supabase")
    p.add_argument("--dry-run", action="store_true", help="Monta, confere e grava o relatório; não escreve no banco")
    args = p.parse_args()

    fato = montar_fato()
    cat = montar_indicadores(fato)
    quebras = montar_quebras(set(cat["id_indicador"]))
    terr = montar_territorios()
    exerc = montar_exercicios()
    dim = pd.DataFrame(DIMENSOES, columns=["id_dimensao", "nome", "ordem", "descricao"])
    relatorio(fato, cat, quebras, terr, exerc)

    if args.dry_run:
        log("\n[DRY RUN] Nada foi escrito no Supabase.")
        return
    gravar(dim, terr, cat, fato, quebras, exerc)


if __name__ == "__main__":
    main()
