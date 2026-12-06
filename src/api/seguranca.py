"""
Senhas, tokens de sessão e proteção contra tentativas em massa.

Só usa a biblioteca padrão (hashlib.scrypt, secrets, hmac) para não
adicionar dependências de criptografia ao projeto.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque

SENHA_MIN = 8
SENHA_MAX = 128

# Parâmetros do scrypt (custo de CPU/memória). 2**14 ≈ 16 MB por hash.
_N, _R, _P = 2**14, 8, 1

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def normalizar_email(email: str) -> str:
    return (email or "").strip().lower()


def email_valido(email: str) -> bool:
    email = normalizar_email(email)
    return len(email) <= 254 and bool(_EMAIL_RE.match(email))


def _b64(dados: bytes) -> str:
    return base64.b64encode(dados).decode("ascii")


def _derivar(senha: str, sal: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=n, r=r, p=p, dklen=32)


def hash_senha(senha: str) -> str:
    """Devolve 'scrypt$n$r$p$sal$hash' — guarda os parâmetros junto, para poder
    aumentar o custo no futuro sem invalidar as senhas já salvas."""
    sal = secrets.token_bytes(16)
    derivado = _derivar(senha, sal, _N, _R, _P)
    return f"scrypt${_N}${_R}${_P}${_b64(sal)}${_b64(derivado)}"


def verificar_senha(senha: str, armazenado: str) -> bool:
    try:
        esquema, n, r, p, sal_b64, hash_b64 = armazenado.split("$")
        if esquema != "scrypt":
            return False
        sal = base64.b64decode(sal_b64)
        esperado = base64.b64decode(hash_b64)
        obtido = _derivar(senha, sal, int(n), int(r), int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(obtido, esperado)


def novo_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """No banco fica só o hash: um vazamento do arquivo não entrega sessões válidas."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class LimitadorLogin:
    """
    Bloqueia temporariamente um e-mail depois de muitas falhas seguidas.
    Fica em memória (vale por processo) — suficiente para um servidor único;
    com vários processos/réplicas, mover para Redis ou para o banco.
    """

    def __init__(self, max_falhas: int = 5, janela_segundos: int = 15 * 60):
        self.max_falhas = max_falhas
        self.janela = janela_segundos
        self._falhas: dict[str, deque[float]] = defaultdict(deque)
        self._trava = threading.Lock()

    def _limpar(self, chave: str, agora: float) -> deque[float]:
        fila = self._falhas[chave]
        while fila and agora - fila[0] > self.janela:
            fila.popleft()
        return fila

    def bloqueado(self, chave: str) -> bool:
        with self._trava:
            return len(self._limpar(chave, time.monotonic())) >= self.max_falhas

    def registrar_falha(self, chave: str) -> None:
        with self._trava:
            agora = time.monotonic()
            self._limpar(chave, agora).append(agora)

    def zerar(self, chave: str) -> None:
        with self._trava:
            self._falhas.pop(chave, None)
