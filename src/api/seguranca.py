"""
Senhas, tokens de sessão, criptografia de chaves de API e proteção contra
tentativas em massa.

Só usa a biblioteca padrão (hashlib, secrets, hmac) para não adicionar
dependências de criptografia ao projeto.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

logger = logging.getLogger("feedbackai.seguranca")

SENHA_MIN = 8
SENHA_MAX = 128

# Parâmetros do scrypt (custo de CPU/memória). 2**14 ≈ 16 MB por hash.
_N, _R, _P = 2**14, 8, 1

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

_segredo_fallback: bytes | None = None
_trava_segredo = threading.Lock()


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


# ------------------------------------------- criptografia de chaves de terceiros


def formato_chave_gemini_valido(chave: str) -> bool:
    limpa = (chave or "").strip()
    return 10 <= len(limpa) <= 512 and not any(c.isspace() for c in limpa)


def mascarar_chave(chave: str) -> str:
    limpa = (chave or "").strip()
    if len(limpa) <= 8:
        return "••••••••"
    return f"{limpa[:4]}••••{limpa[-4:]}"


def _obter_segredo_mestre(segredo_mestre: str | None = None) -> bytes:
    bruto = (
        segredo_mestre
        or os.getenv("FEEDBACKAI_CHAVE_MESTRA")
        or os.getenv("SECRET_KEY")
    )
    if bruto:
        return bruto.encode("utf-8")

    global _segredo_fallback
    with _trava_segredo:
        if _segredo_fallback is None:
            caminho = Path("data/.chave_mestra")
            try:
                if caminho.is_file():
                    _segredo_fallback = caminho.read_bytes().strip()
                else:
                    caminho.parent.mkdir(parents=True, exist_ok=True)
                    gerado = secrets.token_urlsafe(48).encode("ascii")
                    caminho.write_bytes(gerado)
                    try:
                        os.chmod(caminho, 0o600)
                    except OSError:
                        pass
                    _segredo_fallback = gerado
            except OSError:
                _segredo_fallback = secrets.token_bytes(32)
            logger.warning(
                "FEEDBACKAI_CHAVE_MESTRA não definida; usando segredo local em %s. "
                "Em produção, defina FEEDBACKAI_CHAVE_MESTRA nas variáveis de ambiente.",
                caminho,
            )
        return _segredo_fallback


def _chaves_derivadas(segredo_mestre: str | None = None) -> tuple[bytes, bytes]:
    mestre = _obter_segredo_mestre(segredo_mestre)
    enc_key = hmac.new(mestre, b"feedbackai:gemini-key:enc:v1", hashlib.sha256).digest()
    mac_key = hmac.new(mestre, b"feedbackai:gemini-key:mac:v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _fluxo_ctr(enc_key: bytes, nonce: bytes, tamanho: int) -> bytes:
    blocos = bytearray()
    contador = 0
    while len(blocos) < tamanho:
        bloco = hmac.new(
            enc_key, nonce + contador.to_bytes(4, "big"), hashlib.sha256
        ).digest()
        blocos.extend(bloco)
        contador += 1
    return bytes(blocos[:tamanho])


def criptografar_chave(chave_plana: str, segredo_mestre: str | None = None) -> str:
    """Cifra a chave de API usando PRF-CTR + Encrypt-then-MAC (HMAC-SHA256)."""
    dados = chave_plana.strip().encode("utf-8")
    enc_key, mac_key = _chaves_derivadas(segredo_mestre)
    nonce = secrets.token_bytes(16)
    fluxo = _fluxo_ctr(enc_key, nonce, len(dados))
    cifrado = bytes(a ^ b for a, b in zip(dados, fluxo))
    tag = hmac.new(mac_key, b"v1" + nonce + cifrado, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(nonce + tag + cifrado).decode("ascii")
    return f"v1${token}"


def descriptografar_chave(armazenado: str, segredo_mestre: str | None = None) -> str:
    """Valida a integridade (HMAC) e decifra a chave armazenada no banco."""
    try:
        versao, payload_b64 = armazenado.split("$", 1)
        if versao != "v1":
            raise ValueError("Versão de criptografia desconhecida.")
        bruto = base64.urlsafe_b64decode(payload_b64)
        if len(bruto) < 48:
            raise ValueError("Payload cifrado incompleto.")
        nonce, tag, cifrado = bruto[:16], bruto[16:48], bruto[48:]
    except (ValueError, TypeError) as exc:
        raise ValueError("Formato de chave criptografada inválido.") from exc

    enc_key, mac_key = _chaves_derivadas(segredo_mestre)
    esperado = hmac.new(mac_key, b"v1" + nonce + cifrado, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, esperado):
        raise ValueError("Falha na verificação de integridade da chave criptografada.")

    fluxo = _fluxo_ctr(enc_key, nonce, len(cifrado))
    plano = bytes(a ^ b for a, b in zip(cifrado, fluxo))
    return plano.decode("utf-8")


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