"""
Acesso a dados do modelo v2 (tabelas dim_dimensao, dim_indicador_v2, fato_indicador_v2, fato_score,
dim_pais, dim_indicador_internacional, fato_comparacao_internacional...).

Convive com db.py (modelo antigo) até o cutover 003. Reaproveita a conexão de db.get_engine().
Todas as consultas têm cache de 1 hora; os dados são pequenos (dezenas de milhares de linhas) e os filtros
são aplicados em memória.
"""
import pandas as pd
import streamlit as st

from db import get_engine


def _ler(sql: str, params: dict | None = None) -> pd.DataFrame:
    return pd.read_sql(sql, get_engine(), params=params)


@st.cache_data(ttl=3600)
def carregar_dimensoes() -> pd.DataFrame:
    return _ler("SELECT id_dimensao, nome, ordem, descricao FROM dim_dimensao ORDER BY ordem")


@st.cache_data(ttl=3600)
def carregar_indicadores() -> pd.DataFrame:
    return _ler("SELECT * FROM dim_indicador_v2 ORDER BY id_dimensao, papel, id_indicador")


@st.cache_data(ttl=3600)
def carregar_serie_brasil() -> pd.DataFrame:
    """Todas as séries do território 'BR' (país). Para indicadores por UF, o valor do Brasil é calculado no ETL."""
    return _ler(
        "SELECT id_indicador, ano, detalhe, valor, qualidade, nota_qualidade "
        "FROM fato_indicador_v2 WHERE cod_territorio = 'BR' ORDER BY id_indicador, detalhe, ano"
    )


@st.cache_data(ttl=3600)
def carregar_quebras() -> pd.DataFrame:
    return _ler("SELECT id_indicador, ano_inicio, tipo, descricao FROM dim_quebra_serie ORDER BY id_indicador, ano_inicio")


@st.cache_data(ttl=3600)
def carregar_indicadores_internacionais() -> pd.DataFrame:
    return _ler("SELECT * FROM dim_indicador_internacional ORDER BY id_dimensao, nome")


@st.cache_data(ttl=3600)
def carregar_paises() -> pd.DataFrame:
    return _ler("SELECT cod_pais, nome, tipo, grupo FROM dim_pais ORDER BY tipo, nome")


@st.cache_data(ttl=3600)
def carregar_valores_internacionais() -> pd.DataFrame:
    return _ler("SELECT id_ind_intl, cod_pais, ano, valor FROM fato_comparacao_internacional")
