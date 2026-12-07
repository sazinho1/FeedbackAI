"""
Factory de criação do cliente LLM.

Centraliza a montagem do ChatGoogleGenerativeAI + with_structured_output
num único lugar. Isso pra evitar repetir e divergir essa configuração em
outros pontos de entrada do projeto (CLI, API web, testes) e facilita
trocar modelo/provedor sem tocar na lógica de negócio em core/.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from langchain_google_genai import ChatGoogleGenerativeAI

from feedbackai.config import Settings
from schemas.avaliacao import AvaliacaoQuestao

logger = logging.getLogger(__name__)


def criar_llm(settings: Settings, api_key: str | None = None) -> ChatGoogleGenerativeAI:
    """Cria o cliente base do Gemini, sem saída estruturada."""
    return ChatGoogleGenerativeAI(
        model=settings.model_name,
        google_api_key=api_key or settings.google_api_key,
        temperature=settings.temperature,
        max_retries=settings.max_retries,
        timeout=settings.timeout_segundos,
    )


def criar_llm_estruturado(settings: Settings, api_key: str | None = None):
    """
    Cria o cliente já configurado para forçar a saída no formato
    AvaliacaoQuestao (ver schemas/avaliacao.py).

    Retorna um Runnable cujo .invoke(...) devolve diretamente uma
    instância de AvaliacaoQuestao, não texto solto.
    """
    llm = criar_llm(settings, api_key=api_key)
    return llm.with_structured_output(AvaliacaoQuestao)


def validar_chave_gemini(api_key: str, model_name: str = "gemini-2.5-flash") -> tuple[bool, str]:
    """Faz uma chamada mínima ao Gemini para confirmar se a chave é válida e possui cota ativa."""
    chave = (api_key or "").strip()
    modelos_teste = list(dict.fromkeys([model_name, "gemini-2.5-flash"]))
    ultimo_erro: Exception | None = None

    for modelo in modelos_teste:
        try:
            llm = ChatGoogleGenerativeAI(
                model=modelo,
                google_api_key=chave,
                temperature=0,
                max_retries=0,
                timeout=15,
            )
            llm.invoke("Responda apenas: ok")
            return True, "Chave validada com sucesso na API do Gemini."
        except Exception as exc:
            ultimo_erro = exc
            msg = str(exc).lower()
            if any(k in msg for k in ("404", "not found", "is not supported")):
                continue
            break

    logger.warning("Falha na validação da chave Gemini: %s", ultimo_erro)
    msg = str(ultimo_erro or "").lower()

    if any(k in msg for k in ("api_key_invalid", "api key not valid", "invalid api key", "401", "403", "permission_denied")):
        return False, "A chave informada foi recusada pelo Google Gemini. Confira se ela foi copiada por completo, sem espaços."
    if any(k in msg for k in ("429", "quota", "resource_exhausted")):
        return False, "A chave foi reconhecida, mas a cota desta conta no Google está esgotada ou sem limite ativo no momento."
    if any(k in msg for k in ("404", "not found")):
        return False, f"Chave válida, mas o modelo '{model_name}' não está disponível para esta conta."
    if "timeout" in msg or "timed out" in msg:
        return False, "O Google Gemini demorou para responder ao teste. Tente novamente em instantes."
    return False, f"Não foi possível validar a chave no Google Gemini ({type(ultimo_erro).__name__})."


@lru_cache(maxsize=1)
def obter_llm_estruturado_padrao():
    """
    Versão com cache para uso simples (CLI/scripts): monta as
    configurações a partir do ambiente uma única vez por processo,
    em vez de recriar o cliente a cada chamada.

    Evitar em testes automatizados (o cache esconde a injeção de
    configurações diferentes) — lá, prefira chamar criar_llm_estruturado()
    diretamente com um Settings de teste.
    """
    from feedbackai.config import carregar_configuracoes

    settings = carregar_configuracoes()
    return criar_llm_estruturado(settings)