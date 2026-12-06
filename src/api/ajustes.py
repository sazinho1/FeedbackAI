"""
Ajustes específicos da API web (banco, CORS, sessão).

Ficam separados de feedbackai.config.Settings de propósito: o Settings exige
GOOGLE_API_KEY e descreve o agente; aqui estão só coisas do servidor, que
precisam existir mesmo quando a chave do modelo ainda não foi configurada
(ex.: para subir o servidor e mostrar um erro claro na hora de corrigir).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

RAIZ_PROJETO = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class AjustesApi:
    caminho_banco: Path
    pasta_web: Path
    pasta_temporaria: Path
    origens_cors: tuple[str, ...]
    sessao_dias: int


def _int_positivo(nome: str, padrao: int) -> int:
    bruto = (os.getenv(nome) or "").strip()
    if not bruto:
        return padrao
    try:
        valor = int(bruto)
    except ValueError:
        return padrao
    return valor if valor > 0 else padrao


def carregar_ajustes() -> AjustesApi:
    banco = (os.getenv("FEEDBACKAI_DB_PATH") or "").strip() or "data/feedbackai.db"
    caminho_banco = Path(banco)
    if not caminho_banco.is_absolute():
        caminho_banco = RAIZ_PROJETO / caminho_banco

    origens = tuple(
        o.strip().rstrip("/")
        for o in (os.getenv("FEEDBACKAI_CORS_ORIGINS") or "").split(",")
        if o.strip()
    )
    return AjustesApi(
        caminho_banco=caminho_banco,
        pasta_web=RAIZ_PROJETO / "web",
        pasta_temporaria=RAIZ_PROJETO / "data" / "uploads",
        origens_cors=origens,
        sessao_dias=_int_positivo("FEEDBACKAI_SESSAO_DIAS", 30),
    )
