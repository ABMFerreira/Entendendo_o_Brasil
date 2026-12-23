"""
Página — Brasil

Panorama do país nas 6 dimensões (economia, saúde, educação, segurança, saneamento e sustentabilidade).
Em cada dimensão:
  1. Indicadores-chave: último valor, variação desde ~5 anos antes (verde = melhorou, vermelho = piorou).
  2. Evolução de qualquer indicador da dimensão, com rupturas de série e eventos (ex.: pandemia) marcados.
  3. Diagnóstico nacional: indicadores que só existem para o país (juros, dívida, gasto por função...).
  4. Brasil no mundo: comparação com OCDE, União Europeia, América Latina, BRICS, Mundo e países de referência.

Tudo é lido do modelo v2 (db_v2.py); nenhuma série é calculada aqui além da variação dos cartões.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from assets import AZUL, CSS_GLOBAL, VERDE
from db_v2 import (
    carregar_dimensoes,
    carregar_indicadores,
    carregar_indicadores_internacionais,
    carregar_paises,
    carregar_quebras,
    carregar_serie_brasil,
    carregar_valores_internacionais,
)

ICONES = {"economia": "💰", "saude": "🩺", "educacao": "📚", "seguranca": "🛡️", "saneamento": "🚰", "sustentabilidade": "🌳"}
COMPARADORES_PADRAO = ["OED", "LCN", "BRICS", "WLD"]
COR_COMPARADORES = ["#1f77b4", "#ff7f0e", "#9467bd", "#7f7f7f", "#8c564b", "#17becf", "#e377c2", "#bcbd22"]


def fmt(v, casas=1) -> str:
    """Número no padrão brasileiro: 1.234,5"""
    if v is None or pd.isna(v):
        return "—"
    return f"{v:,.{int(casas)}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tem_nivel(niveis, nivel: str) -> bool:
    if isinstance(niveis, str):
        return nivel in niveis
    return nivel in list(niveis or [])


def so_pais(niveis) -> bool:
    return tem_nivel(niveis, "pais") and not tem_nivel(niveis, "uf")


st.markdown(CSS_GLOBAL, unsafe_allow_html=True)
st.title("🇧🇷 Brasil em números")
st.caption(
    "Panorama do país em seis dimensões, com a evolução dos indicadores e a comparação com outros países. "
    "Para ver estados, use a página **Meu Estado**."
)

dimensoes = carregar_dimensoes()
indicadores = carregar_indicadores()
serie_br = carregar_serie_brasil()
quebras = carregar_quebras()
intl_ind = carregar_indicadores_internacionais()
intl_val = carregar_valores_internacionais()
paises = carregar_paises()
nome_pais = dict(zip(paises["cod_pais"], paises["nome"]))

if indicadores.empty or serie_br.empty:
    st.warning("Ainda não há dados do modelo v2 carregados para o Brasil.")
    st.stop()

abas = st.tabs([f"{ICONES.get(d.id_dimensao, '•')} {d.nome}" for d in dimensoes.itertuples()])


def linhas_da_serie(id_indicador: str) -> pd.DataFrame:
    return serie_br[serie_br["id_indicador"] == id_indicador].sort_values(["detalhe", "ano"])


def cartao(col, ind):
    s = linhas_da_serie(ind.id_indicador)
    ultima = s.iloc[-1]
    ref_ano = ultima["ano"] - 5
    anteriores = s[s["ano"] <= ref_ano]
    ref = anteriores.iloc[-1] if len(anteriores) else s.iloc[0]
    delta = None
    cor = "off"
    if ref["ano"] < ultima["ano"]:
        d = ultima["valor"] - ref["valor"]
        delta = f"{'+' if d > 0 else ''}{fmt(d, ind.casas_decimais)} desde {int(ref['ano'])}"
        if ind.sentido == 1:
            cor = "normal"
        elif ind.sentido == -1:
            cor = "inverse"
    valor = f"{fmt(ultima['valor'], ind.casas_decimais)} {ind.unidade}"
    col.metric(ind.nome, valor, delta, delta_color=cor, help=ind.aviso or ind.descricao)
    extra = f"{int(ultima['ano'])} · {ind.fonte}"
    if ultima["qualidade"] != "ok":
        extra += f" · ⚠️ {ultima['qualidade']}"
    col.caption(extra)


def desenhar_series(ids, chave: str, altura: int = 380):
    """Linhas de um ou mais indicadores (mesma unidade); uma linha por indicador e, se houver, por detalhe."""
    fig = go.Figure()
    unidades = set()
    for id_ in ids:
        ind = indicadores[indicadores["id_indicador"] == id_].iloc[0]
        s = linhas_da_serie(id_)
        unidades.add(ind.unidade)
        for det, g in s.groupby("detalhe"):
            nome = ind.nome if det == "" else (f"{ind.nome} — {det}" if len(ids) > 1 else str(det))
            fig.add_trace(go.Scatter(x=g["ano"], y=g["valor"], mode="lines+markers", name=nome,
                                     hovertemplate="%{x}: %{y:,.2f}<extra>" + nome + "</extra>"))
        q = quebras[quebras["id_indicador"] == id_]
        for r in q.itertuples():
            fig.add_vline(x=r.ano_inicio - 0.5, line_dash="dot", line_color="rgba(120,120,120,0.8)",
                          annotation_text=r.tipo, annotation_position="top", annotation_font_size=10)
    fig.update_layout(height=altura, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h", y=-0.2),
                      yaxis_title=" / ".join(sorted(unidades)), xaxis_title=None, hovermode="x unified")
    st.plotly_chart(fig, key=chave)
    notas = quebras[quebras["id_indicador"].isin(ids)]
    if len(notas):
        with st.expander("Rupturas e eventos nesta série"):
            for r in notas.itertuples():
                st.markdown(f"- **{r.ano_inicio}** ({r.tipo}): {r.descricao}")
    return unidades


def secao_mundo(dim_id: str):
    ii = intl_ind[intl_ind["id_dimensao"] == dim_id]
    if ii.empty:
        st.info("Ainda não há séries internacionais para esta dimensão.")
        return
    escolha = st.selectbox("Indicador", ii["id_ind_intl"], format_func=lambda i: ii.set_index("id_ind_intl").loc[i, "nome"],
                           key=f"intl_ind_{dim_id}")
    linha = ii.set_index("id_ind_intl").loc[escolha]
    v = intl_val[intl_val["id_ind_intl"] == escolha]
    disponiveis = [p for p in v["cod_pais"].unique() if p != "BRA"]
    padrao = [p for p in COMPARADORES_PADRAO if p in disponiveis]
    comp = st.multiselect("Comparar com", sorted(disponiveis, key=lambda p: nome_pais.get(p, p)), default=padrao,
                          format_func=lambda p: nome_pais.get(p, p), key=f"intl_comp_{dim_id}")
    fig = go.Figure()
    for i, cod in enumerate(comp):
        g = v[v["cod_pais"] == cod].sort_values("ano")
        fig.add_trace(go.Scatter(x=g["ano"], y=g["valor"], mode="lines", name=nome_pais.get(cod, cod),
                                 line=dict(width=2, color=COR_COMPARADORES[i % len(COR_COMPARADORES)])))
    br = v[v["cod_pais"] == "BRA"].sort_values("ano")
    fig.add_trace(go.Scatter(x=br["ano"], y=br["valor"], mode="lines+markers", name="Brasil", line=dict(width=5, color=VERDE)))
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h", y=-0.2),
                      yaxis_title=linha["unidade"], hovermode="x unified")
    st.plotly_chart(fig, key=f"intl_fig_{dim_id}")

    # último ano de cada comparador: os anos podem ser diferentes e isso precisa estar visível
    ult = v[v["cod_pais"].isin(["BRA"] + comp)].sort_values("ano").groupby("cod_pais").tail(1)
    ult = ult.assign(Território=ult["cod_pais"].map(lambda c: nome_pais.get(c, c)))
    ult = ult.sort_values("valor", ascending=linha["sentido"] == 1 if pd.notna(linha["sentido"]) else False)
    st.dataframe(ult[["Território", "ano", "valor"]].rename(columns={"ano": "Último ano", "valor": f"Valor ({linha['unidade']})"}),
                 hide_index=True)
    st.caption(f"Fonte: {linha['fonte']} · código {linha['codigo_fonte']}")
    if isinstance(linha["nota_comparabilidade"], str) and linha["nota_comparabilidade"]:
        st.caption(f"ℹ️ {linha['nota_comparabilidade']}")


for aba, dim in zip(abas, dimensoes.itertuples()):
    with aba:
        st.subheader(dim.nome)
        if dim.descricao:
            st.caption(dim.descricao)
        ind_dim = indicadores[indicadores["id_dimensao"] == dim.id_dimensao]
        com_dados = set(serie_br["id_indicador"].unique())
        ind_dim = ind_dim[ind_dim["id_indicador"].isin(com_dados)]

        # 1. indicadores-chave
        chave = ind_dim[ind_dim["niveis"].apply(lambda n: tem_nivel(n, "uf")) & ind_dim["papel"].isin(["pontuacao", "diagnostico"])]
        cartoes = [i for i in chave.itertuples() if linhas_da_serie(i.id_indicador)["detalhe"].nunique() == 1]
        if cartoes:
            st.markdown("#### Indicadores-chave")
            for k in range(0, len(cartoes), 3):
                cols = st.columns(3)
                for col, ind in zip(cols, cartoes[k:k + 3]):
                    cartao(col, ind)
            st.caption("Variação desde cerca de 5 anos antes do último dado. Verde: melhorou; vermelho: piorou.")

        # 2. evolução
        evoluveis = ind_dim[ind_dim["niveis"].apply(lambda n: tem_nivel(n, "uf"))]
        if len(evoluveis):
            st.markdown("#### Evolução")
            ev = evoluveis.set_index("id_indicador")
            id_ev = st.selectbox("Indicador", list(ev.index), format_func=lambda i: ev.loc[i, "nome"], key=f"ev_{dim.id_dimensao}")
            desenhar_series([id_ev], f"ev_fig_{dim.id_dimensao}")
            if isinstance(ev.loc[id_ev, "aviso"], str) and ev.loc[id_ev, "aviso"]:
                st.warning(ev.loc[id_ev, "aviso"])

        # 3. diagnóstico nacional
        nacionais = ind_dim[ind_dim["niveis"].apply(so_pais)]
        if len(nacionais):
            st.markdown("#### Diagnóstico nacional")
            st.caption("Indicadores que existem apenas para o país como um todo.")
            nac = nacionais.set_index("id_indicador")
            escolhidos = st.multiselect("Indicadores (use a mesma unidade para comparar)", list(nac.index),
                                        default=list(nac.index[:1]), format_func=lambda i: f"{nac.loc[i, 'nome']} ({nac.loc[i, 'unidade']})",
                                        key=f"nac_{dim.id_dimensao}")
            if escolhidos:
                if nac.loc[escolhidos, "unidade"].nunique() > 1:
                    st.info("Os indicadores escolhidos têm unidades diferentes. Selecione indicadores com a mesma unidade para ler o gráfico.")
                else:
                    desenhar_series(escolhidos, f"nac_fig_{dim.id_dimensao}")
                    for i in escolhidos:
                        if isinstance(nac.loc[i, "aviso"], str) and nac.loc[i, "aviso"]:
                            st.caption(f"ℹ️ **{nac.loc[i, 'nome']}**: {nac.loc[i, 'aviso']}")

        # 4. Brasil no mundo
        st.markdown("#### Brasil no mundo")
        secao_mundo(dim.id_dimensao)

with st.expander("Sobre os dados desta página"):
    st.markdown(
        "- Os valores do Brasil por indicador estadual são calculados a partir das 27 UFs (razão de somas quando o indicador é uma taxa).\n"
        "- A comparação internacional usa definições harmonizadas (Banco Mundial, FMI), que podem diferir dos números oficiais nacionais. "
        "Cada série traz uma nota quando há diferença relevante.\n"
        "- Linhas pontilhadas verticais indicam rupturas metodológicas, mudanças de população e eventos (como a pandemia)."
    )
