"""
Servidor web do FeedbackAÍ.

Rodar (a partir da raiz do projeto):
    uv run uvicorn api.main:app --reload --app-dir src

O mesmo processo serve a API (/api/...) e o front-end (pasta web/), então em
desenvolvimento e no deploy simples não há CORS para configurar.

Esta camada é só "cola" HTTP: a regra de negócio continua no AgenteCorrecao
(core/), exatamente como o docstring dele recomenda.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api import seguranca
from api.ajustes import AjustesApi, carregar_ajustes
from api.banco import Banco, EmailJaCadastradoError
from feedbackai.config import ConfiguracaoInvalidaError
from ingestion.file_loader import (
    ArquivoIlegivelError,
    ArquivoMuitoGrandeError,
    ArquivoNaoEncontradoError,
    ExtensaoNaoSuportadaError,
)
from llm.client import validar_chave_gemini
from schemas.avaliacao import AvaliacaoQuestao
from utils.validacao import ArquivosInconsistentesError, ResultadoInconsistenteError

logger = logging.getLogger("feedbackai.api")

# Erros de entrada (culpa do arquivo enviado, não do servidor) → código HTTP.
_ERROS_DE_ENTRADA: dict[type[Exception], int] = {
    ExtensaoNaoSuportadaError: 415,
    ArquivoMuitoGrandeError: 413,
    ArquivoNaoEncontradoError: 400,
    ArquivoIlegivelError: 422,
    ArquivosInconsistentesError: 422,
}

_CHAVE_PLACEHOLDER = "BYOK_SEM_CHAVE_GLOBAL"


# ---------------------------------------------------------------- dependências
# Singletons preguiçosos + funções "obter_*" para que os testes possam
# trocá-los via app.dependency_overrides (mesma ideia do llm_estruturado
# injetável no AgenteCorrecao).

_trava = threading.Lock()
_ajustes: AjustesApi | None = None
_banco: Banco | None = None
_agente = None
_agente_sem_chave_padrao = False
_limitador = seguranca.LimitadorLogin()


def obter_ajustes() -> AjustesApi:
    global _ajustes
    with _trava:
        if _ajustes is None:
            _ajustes = carregar_ajustes()
        return _ajustes


def obter_banco() -> Banco:
    global _banco
    with _trava:
        if _banco is None:
            _banco = Banco(carregar_ajustes().caminho_banco)
        return _banco


def obter_agente():
    """Cria o AgenteCorrecao na primeira correção (permite subir sem GOOGLE_API_KEY global no modo BYOK)."""
    global _agente, _agente_sem_chave_padrao
    with _trava:
        if _agente is None:
            from core.agente_correcao import AgenteCorrecao
            from feedbackai.config import carregar_configuracoes

            try:
                settings = carregar_configuracoes()
            except ConfiguracaoInvalidaError:
                # Servidor operando exclusivamente com chaves individuais dos professores
                os.environ.setdefault("GOOGLE_API_KEY", _CHAVE_PLACEHOLDER)
                try:
                    settings = carregar_configuracoes()
                    _agente_sem_chave_padrao = True
                except ConfiguracaoInvalidaError as exc:
                    logger.error("Configuração inválida do agente: %s", exc)
                    raise HTTPException(
                        503, "O serviço de correção não está configurado no servidor. Avise o administrador."
                    ) from exc

            if getattr(settings, "google_api_key", None) == _CHAVE_PLACEHOLDER:
                _agente_sem_chave_padrao = True
            _agente = AgenteCorrecao(settings)
        return _agente


def _token_do_cabecalho(authorization: str | None = Header(default=None)) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


def usuario_opcional(
    token: str | None = Depends(_token_do_cabecalho), banco: Banco = Depends(obter_banco)
) -> dict[str, Any] | None:
    return banco.usuario_por_token(token) if token else None


def usuario_logado(usuario: dict[str, Any] | None = Depends(usuario_opcional)) -> dict[str, Any]:
    if not usuario:
        raise HTTPException(401, "Sua sessão expirou ou você não entrou. Faça login para continuar.")
    return usuario


# --------------------------------------------------------------------- modelos


class RegistroIn(BaseModel):
    nome: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=254)
    senha: str = Field(min_length=seguranca.SENHA_MIN, max_length=seguranca.SENHA_MAX)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    senha: str = Field(min_length=1, max_length=seguranca.SENHA_MAX)


class ChaveApiIn(BaseModel):
    api_key: str = Field(min_length=10, max_length=256)
    testar_antes: bool = True


class TestarChaveApiIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=256)


class ArquivosIn(BaseModel):
    prova: str = Field(default="", max_length=255)
    gabarito: str = Field(default="", max_length=255)


class CorrecaoIn(BaseModel):
    titulo: str = Field(min_length=1, max_length=120)
    arquivos: ArquivosIn = Field(default_factory=ArquivosIn)
    avaliacao: AvaliacaoQuestao
    avisos: list[str] = Field(default_factory=list, max_length=50)


# ------------------------------------------------------------------------- app

app = FastAPI(title="FeedbackAÍ", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")

_origens = carregar_ajustes().origens_cors
if _origens:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(_origens),
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )


@app.exception_handler(RequestValidationError)
async def _erro_de_validacao(_: Request, exc: RequestValidationError) -> JSONResponse:
    campos = sorted({str(e["loc"][-1]) for e in exc.errors() if e.get("loc")})
    detalhe = "Confira os dados enviados" + (f" (campos: {', '.join(campos)})." if campos else ".")
    return JSONResponse(status_code=422, content={"detail": detalhe})


@app.get("/api/saude")
def saude() -> dict[str, str]:
    return {"status": "ok"}


# ----------------------------------------------------------------------- contas


def _resposta_de_sessao(banco: Banco, usuario: dict[str, Any], dias: int) -> dict[str, Any]:
    token = banco.criar_sessao(usuario["id"], dias)
    return {"token": token, "usuario": {"nome": usuario["nome"], "email": usuario["email"]}}


@app.post("/api/auth/registro", status_code=201)
def registrar(
    dados: RegistroIn,
    banco: Banco = Depends(obter_banco),
    ajustes: AjustesApi = Depends(obter_ajustes),
) -> dict[str, Any]:
    email = seguranca.normalizar_email(dados.email)
    if not seguranca.email_valido(email):
        raise HTTPException(422, "Digite um e-mail válido, como nome@escola.com.")
    try:
        usuario = banco.criar_usuario(dados.nome, email, seguranca.hash_senha(dados.senha))
    except EmailJaCadastradoError:
        raise HTTPException(409, "Já existe uma conta com este e-mail. Use a aba Entrar.")
    return _resposta_de_sessao(banco, usuario, ajustes.sessao_dias)


@app.post("/api/auth/login")
def entrar(
    dados: LoginIn,
    banco: Banco = Depends(obter_banco),
    ajustes: AjustesApi = Depends(obter_ajustes),
) -> dict[str, Any]:
    email = seguranca.normalizar_email(dados.email)
    if _limitador.bloqueado(email):
        raise HTTPException(429, "Muitas tentativas seguidas. Aguarde alguns minutos e tente de novo.")
    usuario = banco.usuario_por_email(email)
    # Mesma mensagem para "e-mail inexistente" e "senha errada": não revela quem tem conta.
    if not usuario or not seguranca.verificar_senha(dados.senha, usuario["senha_hash"]):
        _limitador.registrar_falha(email)
        raise HTTPException(401, "E-mail ou senha incorretos.")
    _limitador.zerar(email)
    return _resposta_de_sessao(banco, usuario, ajustes.sessao_dias)


@app.get("/api/auth/me")
def quem_sou_eu(
    usuario: dict[str, Any] = Depends(usuario_logado),
    banco: Banco = Depends(obter_banco),
) -> dict[str, Any]:
    tem_chave = banco.obter_chave_api(usuario["id"]) is not None
    return {
        "usuario": {
            "nome": usuario["nome"],
            "email": usuario["email"],
            "tem_chave_api": tem_chave,
        }
    }


@app.post("/api/auth/logout", status_code=204)
def sair(token: str | None = Depends(_token_do_cabecalho), banco: Banco = Depends(obter_banco)) -> Response:
    if token:
        banco.encerrar_sessao(token)
    return Response(status_code=204)


# --------------------------------------------------------- configurações (BYOK)


@app.get("/api/configuracoes/chave")
def status_chave_api(
    usuario: dict[str, Any] = Depends(usuario_logado),
    banco: Banco = Depends(obter_banco),
) -> dict[str, Any]:
    registro = banco.obter_chave_api(usuario["id"])
    if not registro:
        return {"configurada": False, "chave_mascarada": None, "atualizada_em": None, "aviso": None}

    try:
        chave_plana = seguranca.descriptografar_chave(registro["chave_enc"])
    except ValueError:
        return {
            "configurada": False,
            "chave_mascarada": None,
            "atualizada_em": registro["atualizada_em"],
            "aviso": "A chave salva anteriormente não pôde ser lida após uma atualização do servidor. Cadastre-a novamente.",
        }

    return {
        "configurada": True,
        "chave_mascarada": seguranca.mascarar_chave(chave_plana),
        "atualizada_em": registro["atualizada_em"],
        "aviso": None,
    }


@app.post("/api/configuracoes/chave")
def salvar_chave_api(
    dados: ChaveApiIn,
    usuario: dict[str, Any] = Depends(usuario_logado),
    banco: Banco = Depends(obter_banco),
    agente=Depends(obter_agente),
) -> dict[str, Any]:
    chave = dados.api_key.strip()
    if not seguranca.formato_chave_gemini_valido(chave):
        raise HTTPException(
            422,
            "Formato de chave inválido. As chaves do Google Gemini começam com 'AIza' e não contêm espaços.",
        )

    if dados.testar_antes:
        ok, mensagem = validar_chave_gemini(chave, model_name=agente.settings.model_name)
        if not ok:
            raise HTTPException(422, mensagem)

    cifrada = seguranca.criptografar_chave(chave)
    atualizada_em = banco.salvar_chave_api(usuario["id"], cifrada)
    return {
        "configurada": True,
        "chave_mascarada": seguranca.mascarar_chave(chave),
        "atualizada_em": atualizada_em,
        "aviso": None,
    }


@app.post("/api/configuracoes/chave/testar")
def testar_chave_api(
    dados: TestarChaveApiIn,
    usuario: dict[str, Any] = Depends(usuario_logado),
    banco: Banco = Depends(obter_banco),
    agente=Depends(obter_agente),
) -> dict[str, Any]:
    chave = (dados.api_key or "").strip()
    if chave:
        if not seguranca.formato_chave_gemini_valido(chave):
            raise HTTPException(422, "Formato de chave inválido. As chaves do Google Gemini começam com 'AIza'.")
    else:
        registro = banco.obter_chave_api(usuario["id"])
        if not registro:
            raise HTTPException(404, "Nenhuma chave cadastrada para testar. Cole sua chave primeiro.")
        try:
            chave = seguranca.descriptografar_chave(registro["chave_enc"])
        except ValueError as exc:
            raise HTTPException(422, "Não foi possível decifrar a chave salva. Cadastre-a novamente.") from exc

    ok, mensagem = validar_chave_gemini(chave, model_name=agente.settings.model_name)
    if not ok:
        raise HTTPException(422, mensagem)
    return {"valida": True, "mensagem": mensagem}


@app.delete("/api/configuracoes/chave", status_code=204)
def remover_chave_api(
    usuario: dict[str, Any] = Depends(usuario_logado),
    banco: Banco = Depends(obter_banco),
) -> Response:
    banco.remover_chave_api(usuario["id"])
    return Response(status_code=204)


# --------------------------------------------------------------------- correção


def _gravar_upload(upload: UploadFile, destino: Path, limite_bytes: int) -> None:
    """Copia o upload em blocos, abortando se passar do limite (não enche o disco)."""
    total = 0
    with destino.open("wb") as saida:
        while bloco := upload.file.read(1024 * 1024):
            total += len(bloco)
            if total > limite_bytes:
                raise HTTPException(
                    413, f"'{upload.filename}' passa do limite de {limite_bytes // (1024 * 1024)} MB."
                )
            saida.write(bloco)


def _resolver_chave_correcao(usuario: dict[str, Any] | None, banco: Banco, agente) -> str | None:
    """Obtém a chave descriptografada do professor ou valida se há chave padrão no servidor."""
    if usuario:
        registro = banco.obter_chave_api(usuario["id"])
        if registro:
            try:
                return seguranca.descriptografar_chave(registro["chave_enc"])
            except ValueError as exc:
                raise HTTPException(
                    422,
                    "Sua chave salva precisa ser cadastrada novamente em Configurações.",
                ) from exc

    # Permite execuções com mock em testes ou fallback quando o administrador configurou chave global
    if getattr(agente, "_llm_injetado", None) is not None:
        return None
    if not _agente_sem_chave_padrao and getattr(agente.settings, "google_api_key", None) not in (None, "", _CHAVE_PLACEHOLDER):
        return None

    if not usuario:
        raise HTTPException(
            401,
            "Entre na sua conta e configure sua chave da API do Gemini em Configurações para corrigir provas.",
        )
    raise HTTPException(
        403,
        "Você ainda não configurou sua chave da API do Gemini. Acesse Configurações para colar sua chave antes de corrigir.",
    )


@app.post("/api/corrigir")
def corrigir(
    gabarito: UploadFile = File(...),
    prova: UploadFile = File(...),
    titulo: str | None = Form(default=None),
    usuario: dict[str, Any] | None = Depends(usuario_opcional),
    banco: Banco = Depends(obter_banco),
    ajustes: AjustesApi = Depends(obter_ajustes),
    agente=Depends(obter_agente),
) -> dict[str, Any]:
    # `def` (não async): a chamada ao modelo bloqueia, então o FastAPI a roda numa thread.
    chave_professor = _resolver_chave_correcao(usuario, banco, agente)

    ajustes.pasta_temporaria.mkdir(parents=True, exist_ok=True)
    nome_gabarito = Path(gabarito.filename or "").name
    nome_prova = Path(prova.filename or "").name

    # Pasta temporária por requisição: os arquivos do aluno não ficam no servidor.
    with tempfile.TemporaryDirectory(dir=ajustes.pasta_temporaria) as pasta:
        caminho_gabarito = Path(pasta) / f"gabarito{Path(nome_gabarito).suffix.lower()}"
        caminho_prova = Path(pasta) / f"prova{Path(nome_prova).suffix.lower()}"
        limite = agente.settings.tamanho_max_arquivo_bytes
        _gravar_upload(gabarito, caminho_gabarito, limite)
        _gravar_upload(prova, caminho_prova, limite)

        try:
            if chave_professor:
                resultado = agente.avaliar(caminho_gabarito, caminho_prova, api_key=chave_professor)
            else:
                resultado = agente.avaliar(caminho_gabarito, caminho_prova)
        except tuple(_ERROS_DE_ENTRADA) as exc:
            raise HTTPException(_ERROS_DE_ENTRADA[type(exc)], str(exc)) from exc
        except ConfiguracaoInvalidaError as exc:
            logger.error("Configuração inválida: %s", exc)
            raise HTTPException(503, "O serviço de correção não está configurado no servidor.") from exc
        except ResultadoInconsistenteError as exc:
            logger.error("Resposta inconsistente do modelo: %s", exc)
            raise HTTPException(502, "O modelo devolveu uma correção inválida. Tente novamente.") from exc
        except Exception as exc:  # falha de rede/cota/modelo — detalhes só no log
            logger.exception("Falha ao corrigir a prova")
            msg = str(exc).lower()
            if any(k in msg for k in ("api_key_invalid", "api key not valid", "invalid api key", "401", "403")):
                raise HTTPException(
                    422,
                    "Sua chave da API do Gemini foi recusada pelo Google. Atualize-a em Configurações.",
                ) from exc
            if any(k in msg for k in ("429", "quota", "resource_exhausted")):
                raise HTTPException(
                    429,
                    "A cota da sua chave do Gemini foi atingida temporariamente. Aguarde alguns instantes e tente de novo.",
                ) from exc
            raise HTTPException(502, "Não foi possível concluir a correção agora. Tente novamente em instantes.") from exc

    avaliacao = resultado.avaliacao.model_dump(mode="json")
    titulo_final = (titulo or "").strip()[:120] or Path(nome_prova).stem[:120] or "Correção sem título"
    arquivos = {"prova": nome_prova, "gabarito": nome_gabarito}

    correcao_id, criado_em = None, None
    if usuario:
        salvo = banco.salvar_correcao(usuario["id"], titulo_final, arquivos, avaliacao, resultado.avisos)
        correcao_id, criado_em = salvo["id"], salvo["criado_em"]

    return {
        "id": correcao_id,
        "titulo": titulo_final,
        "criado_em": criado_em,
        "arquivos": arquivos,
        "avaliacao": avaliacao,
        "avisos": resultado.avisos,
    }


# -------------------------------------------------------------------- histórico


@app.get("/api/historico")
def listar_historico(
    usuario: dict[str, Any] = Depends(usuario_logado), banco: Banco = Depends(obter_banco)
) -> list[dict[str, Any]]:
    return banco.listar_correcoes(usuario["id"])


@app.post("/api/historico", status_code=201)
def salvar_no_historico(
    dados: CorrecaoIn, usuario: dict[str, Any] = Depends(usuario_logado), banco: Banco = Depends(obter_banco)
) -> dict[str, Any]:
    """Salva uma correção feita antes do login (o schema valida o conteúdo)."""
    return banco.salvar_correcao(
        usuario["id"],
        dados.titulo,
        dados.arquivos.model_dump(),
        dados.avaliacao.model_dump(mode="json"),
        dados.avisos,
    )


@app.get("/api/historico/{correcao_id}")
def obter_do_historico(
    correcao_id: int, usuario: dict[str, Any] = Depends(usuario_logado), banco: Banco = Depends(obter_banco)
) -> dict[str, Any]:
    item = banco.obter_correcao(usuario["id"], correcao_id)
    if not item:
        raise HTTPException(404, "Não encontrei esta correção no seu histórico.")
    return item


@app.delete("/api/historico/{correcao_id}", status_code=204)
def apagar_do_historico(
    correcao_id: int, usuario: dict[str, Any] = Depends(usuario_logado), banco: Banco = Depends(obter_banco)
) -> Response:
    if not banco.remover_correcao(usuario["id"], correcao_id):
        raise HTTPException(404, "Não encontrei esta correção no seu histórico.")
    return Response(status_code=204)


# ------------------------------------------------------------------- front-end
# Montado por último para não engolir as rotas /api. Serve SÓ a pasta web/
# (nunca a raiz do projeto, que tem .env e o código-fonte).

_pasta_web = carregar_ajustes().pasta_web
if _pasta_web.is_dir():
    app.mount("/", StaticFiles(directory=_pasta_web, html=True), name="web")