"""Testes da camada SQLite: contas, sessões e isolamento do histórico por usuário."""

import pytest

from api.banco import Banco, EmailJaCadastradoError

AVALIACAO = {
    "nota": 70,
    "resumo_geral": "Bom desempenho, faltou considerar a raiz negativa.",
    "itens": [{"questao": "Questão 2", "status": "parcialmente_correto"}],
    "conteudos_para_rever": ["Raízes de equações do 2º grau"],
    "fontes_sugeridas": [],
}


@pytest.fixture
def banco(tmp_path) -> Banco:
    return Banco(tmp_path / "teste.db")


def _usuario(banco, email="maria@escola.com"):
    return banco.criar_usuario("Maria", email, "hash-qualquer")


def test_criar_usuario_e_email_duplicado(banco):
    u = _usuario(banco)
    assert u["id"] and u["email"] == "maria@escola.com"
    with pytest.raises(EmailJaCadastradoError):
        _usuario(banco)


def test_sessao_valida_expirada_e_encerrada(banco):
    u = _usuario(banco)
    token = banco.criar_sessao(u["id"], dias=30)
    assert banco.usuario_por_token(token)["email"] == "maria@escola.com"
    assert banco.usuario_por_token("token-falso") is None
    assert banco.usuario_por_token("") is None

    expirada = banco.criar_sessao(u["id"], dias=-1)
    assert banco.usuario_por_token(expirada) is None

    banco.encerrar_sessao(token)
    assert banco.usuario_por_token(token) is None


def test_token_nao_fica_em_texto_puro_no_banco(banco):
    u = _usuario(banco)
    token = banco.criar_sessao(u["id"])
    with banco._conn() as con:
        guardado = [r[0] for r in con.execute("SELECT token_hash FROM sessoes")]
    assert token not in guardado


def test_historico_salvar_listar_obter_remover(banco):
    u = _usuario(banco)
    salvo = banco.salvar_correcao(u["id"], "Marina Costa", {"prova": "p.pdf", "gabarito": "g.pdf"}, AVALIACAO, ["aviso"])
    assert salvo["id"]

    lista = banco.listar_correcoes(u["id"])
    assert [i["titulo"] for i in lista] == ["Marina Costa"]
    assert lista[0]["nota"] == 70 and "raiz negativa" in lista[0]["resumo"]
    assert "avaliacao" not in lista[0]  # a lista é leve

    item = banco.obter_correcao(u["id"], salvo["id"])
    assert item["avaliacao"]["itens"][0]["status"] == "parcialmente_correto"
    assert item["arquivos"] == {"prova": "p.pdf", "gabarito": "g.pdf"}
    assert item["avisos"] == ["aviso"]

    assert banco.remover_correcao(u["id"], salvo["id"]) is True
    assert banco.remover_correcao(u["id"], salvo["id"]) is False
    assert banco.listar_correcoes(u["id"]) == []


def test_usuario_nao_enxerga_nem_apaga_correcao_de_outro(banco):
    a = _usuario(banco, "a@escola.com")
    b = _usuario(banco, "b@escola.com")
    salvo = banco.salvar_correcao(a["id"], "Só da A", {}, AVALIACAO, [])

    assert banco.obter_correcao(b["id"], salvo["id"]) is None
    assert banco.listar_correcoes(b["id"]) == []
    assert banco.remover_correcao(b["id"], salvo["id"]) is False
    assert banco.obter_correcao(a["id"], salvo["id"]) is not None


def test_historico_vem_do_mais_novo_para_o_mais_antigo(banco):
    u = _usuario(banco)
    primeiro = banco.salvar_correcao(u["id"], "Primeira", {}, AVALIACAO, [])
    segundo = banco.salvar_correcao(u["id"], "Segunda", {}, AVALIACAO, [])
    assert [i["id"] for i in banco.listar_correcoes(u["id"])] == [segundo["id"], primeiro["id"]]
