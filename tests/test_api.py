"""
Testes da API web com agente falso (sem rede, sem GOOGLE_API_KEY).
Requer o grupo dev (httpx):  uv sync && uv run pytest tests/test_api.py
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.banco import Banco
from api.main import app, obter_agente, obter_banco
from ingestion.file_loader import ExtensaoNaoSuportadaError
from schemas.avaliacao import AvaliacaoQuestao, ItemAvaliado


class AgenteFalso:
    settings = SimpleNamespace(tamanho_max_arquivo_bytes=1024 * 1024)

    def __init__(self):
        self.erro = None

    def avaliar(self, caminho_gabarito, caminho_prova_aluno):
        if self.erro:
            raise self.erro
        avaliacao = AvaliacaoQuestao(
            nota=70,
            resumo_geral="Bom desempenho.",
            itens=[
                ItemAvaliado(
                    questao="Questão 2",
                    status="parcialmente_correto",
                    resposta_aluno="x = 2",
                    resposta_esperada="x = 2 ou x = -2",
                    explicacao_erro="Faltou a raiz negativa.",
                )
            ],
            conteudos_para_rever=["Raízes de equações do 2º grau"],
        )
        return SimpleNamespace(avaliacao=avaliacao, avisos=["aviso de teste"])


@pytest.fixture
def agente():
    return AgenteFalso()


@pytest.fixture
def client(tmp_path, agente):
    banco = Banco(tmp_path / "api.db")
    app.dependency_overrides[obter_banco] = lambda: banco
    app.dependency_overrides[obter_agente] = lambda: agente
    yield TestClient(app)
    app.dependency_overrides.clear()


def _registrar(client, email="maria@escola.com"):
    r = client.post("/api/auth/registro", json={"nome": "Maria", "email": email, "senha": "senha-1234"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _arquivos():
    return {"gabarito": ("g.txt", b"gabarito", "text/plain"), "prova": ("aluno_joao.txt", b"prova", "text/plain")}


def test_registro_me_e_logout(client):
    h = _registrar(client)
    assert client.get("/api/auth/me", headers=h).json()["usuario"]["email"] == "maria@escola.com"
    assert client.post("/api/auth/logout", headers=h).status_code == 204
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_email_duplicado_e_login_errado(client):
    _registrar(client)
    r = client.post("/api/auth/registro", json={"nome": "X", "email": "MARIA@escola.com", "senha": "senha-1234"})
    assert r.status_code == 409
    r = client.post("/api/auth/login", json={"email": "maria@escola.com", "senha": "errada-123"})
    assert r.status_code == 401 and "incorretos" in r.json()["detail"]
    r = client.post("/api/auth/login", json={"email": "maria@escola.com", "senha": "senha-1234"})
    assert r.status_code == 200 and r.json()["token"]


def test_senha_curta_e_rejeitada_com_mensagem_em_portugues(client):
    r = client.post("/api/auth/registro", json={"nome": "M", "email": "m@escola.com", "senha": "123"})
    assert r.status_code == 422 and "senha" in r.json()["detail"]


def test_corrigir_anonimo_nao_salva(client):
    r = client.post("/api/corrigir", files=_arquivos())
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["id"] is None and corpo["titulo"] == "aluno_joao"
    assert corpo["avaliacao"]["nota"] == 70 and corpo["avisos"] == ["aviso de teste"]


def test_corrigir_logado_salva_no_historico(client):
    h = _registrar(client)
    r = client.post("/api/corrigir", files=_arquivos(), data={"titulo": "Marina - Mat"}, headers=h)
    assert r.status_code == 200 and r.json()["id"]
    lista = client.get("/api/historico", headers=h).json()
    assert [i["titulo"] for i in lista] == ["Marina - Mat"]
    item = client.get(f"/api/historico/{lista[0]['id']}", headers=h).json()
    assert item["avaliacao"]["itens"][0]["status"] == "parcialmente_correto"
    assert client.delete(f"/api/historico/{lista[0]['id']}", headers=h).status_code == 204
    assert client.get("/api/historico", headers=h).json() == []


def test_historico_exige_login_e_e_isolado_por_usuario(client):
    assert client.get("/api/historico").status_code == 401
    a = _registrar(client, "a@escola.com")
    b = _registrar(client, "b@escola.com")
    id_a = client.post("/api/corrigir", files=_arquivos(), headers=a).json()["id"]
    assert client.get(f"/api/historico/{id_a}", headers=b).status_code == 404
    assert client.delete(f"/api/historico/{id_a}", headers=b).status_code == 404
    assert client.get(f"/api/historico/{id_a}", headers=a).status_code == 200


def test_erro_de_arquivo_vira_415_com_mensagem_do_agente(client, agente):
    agente.erro = ExtensaoNaoSuportadaError("Extensão '.docx' não suportada.")
    r = client.post("/api/corrigir", files=_arquivos())
    assert r.status_code == 415 and ".docx" in r.json()["detail"]


def test_falha_inesperada_nao_vaza_detalhes(client, agente):
    agente.erro = RuntimeError("chave secreta abc123 inválida")
    r = client.post("/api/corrigir", files=_arquivos())
    assert r.status_code == 502 and "abc123" not in r.text


def test_salvar_correcao_feita_antes_do_login(client):
    h = _registrar(client)
    anonima = client.post("/api/corrigir", files=_arquivos()).json()
    r = client.post("/api/historico", headers=h, json={
        "titulo": anonima["titulo"], "arquivos": anonima["arquivos"],
        "avaliacao": anonima["avaliacao"], "avisos": anonima["avisos"],
    })
    assert r.status_code == 201 and r.json()["id"]
    r = client.post("/api/historico", headers=h, json={"titulo": "x", "avaliacao": {"nota": 999, "resumo_geral": "x"}})
    assert r.status_code == 422
