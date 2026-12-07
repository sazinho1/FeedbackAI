"""
Persistência em SQLite (biblioteca padrão): contas, sessões e histórico.

Regra de ouro deste módulo: toda consulta de histórico filtra por user_id.
Assim, mesmo que alguém adivinhe o id de uma correção, só enxerga as suas.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from api.seguranca import hash_token, novo_token


class EmailJaCadastradoError(Exception):
    """Já existe uma conta com este e-mail."""


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    nome                     TEXT NOT NULL,
    email                    TEXT NOT NULL UNIQUE,
    senha_hash               TEXT NOT NULL,
    gemini_api_key_enc       TEXT DEFAULT NULL,
    gemini_key_atualizada_em TEXT DEFAULT NULL,
    criado_em                TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessoes (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    criado_em   TEXT NOT NULL,
    expira_em   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS correcoes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    titulo          TEXT NOT NULL,
    arquivo_prova   TEXT NOT NULL DEFAULT '',
    arquivo_gabarito TEXT NOT NULL DEFAULT '',
    nota            INTEGER NOT NULL,
    resumo          TEXT NOT NULL DEFAULT '',
    avaliacao_json  TEXT NOT NULL,
    avisos_json     TEXT NOT NULL DEFAULT '[]',
    criado_em       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_correcoes_user ON correcoes(user_id, criado_em DESC);
"""


class Banco:
    def __init__(self, caminho: str | Path):
        self.caminho = str(caminho)
        if self.caminho != ":memory:":
            Path(self.caminho).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.executescript(_SCHEMA)
            self._migrar_colunas(con)

    @staticmethod
    def _migrar_colunas(con: sqlite3.Connection) -> None:
        """Garante compatibilidade com bancos SQLite criados antes da feature BYOK."""
        colunas = {row["name"] for row in con.execute("PRAGMA table_info(usuarios)").fetchall()}
        if "gemini_api_key_enc" not in colunas:
            con.execute("ALTER TABLE usuarios ADD COLUMN gemini_api_key_enc TEXT DEFAULT NULL")
        if "gemini_key_atualizada_em" not in colunas:
            con.execute("ALTER TABLE usuarios ADD COLUMN gemini_key_atualizada_em TEXT DEFAULT NULL")

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        # Uma conexão por operação: simples e seguro com as threads do FastAPI.
        con = sqlite3.connect(self.caminho, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    # ---------------------------------------------------------------- contas

    def criar_usuario(self, nome: str, email: str, senha_hash: str) -> dict[str, Any]:
        try:
            with self._conn() as con:
                cur = con.execute(
                    "INSERT INTO usuarios (nome, email, senha_hash, criado_em) VALUES (?, ?, ?, ?)",
                    (nome.strip(), email, senha_hash, _iso(_agora())),
                )
                return {"id": cur.lastrowid, "nome": nome.strip(), "email": email}
        except sqlite3.IntegrityError as exc:
            raise EmailJaCadastradoError(email) from exc

    def usuario_por_email(self, email: str) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute("SELECT * FROM usuarios WHERE email = ?", (email,)).fetchone()
        return dict(row) if row else None

    # --------------------------------------------------- chaves de API (BYOK)

    def salvar_chave_api(self, user_id: int, chave_criptografada: str) -> str:
        atualizada_em = _iso(_agora())
        with self._conn() as con:
            con.execute(
                "UPDATE usuarios SET gemini_api_key_enc = ?, gemini_key_atualizada_em = ? WHERE id = ?",
                (chave_criptografada, atualizada_em, user_id),
            )
        return atualizada_em

    def obter_chave_api(self, user_id: int) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute(
                "SELECT gemini_api_key_enc, gemini_key_atualizada_em FROM usuarios WHERE id = ?",
                (user_id,),
            ).fetchone()
        if not row or not row["gemini_api_key_enc"]:
            return None
        return {
            "chave_enc": row["gemini_api_key_enc"],
            "atualizada_em": row["gemini_key_atualizada_em"],
        }

    def remover_chave_api(self, user_id: int) -> bool:
        with self._conn() as con:
            cur = con.execute(
                "UPDATE usuarios SET gemini_api_key_enc = NULL, gemini_key_atualizada_em = NULL WHERE id = ?",
                (user_id,),
            )
            return cur.rowcount > 0

    # --------------------------------------------------------------- sessões

    def criar_sessao(self, user_id: int, dias: int = 30) -> str:
        token = novo_token()
        agora = _agora()
        with self._conn() as con:
            con.execute("DELETE FROM sessoes WHERE expira_em < ?", (_iso(agora),))
            con.execute(
                "INSERT INTO sessoes (token_hash, user_id, criado_em, expira_em) VALUES (?, ?, ?, ?)",
                (hash_token(token), user_id, _iso(agora), _iso(agora + timedelta(days=dias))),
            )
        return token

    def usuario_por_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self._conn() as con:
            row = con.execute(
                "SELECT u.id, u.nome, u.email FROM sessoes s JOIN usuarios u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expira_em >= ?",
                (hash_token(token), _iso(_agora())),
            ).fetchone()
        return dict(row) if row else None

    def encerrar_sessao(self, token: str) -> None:
        with self._conn() as con:
            con.execute("DELETE FROM sessoes WHERE token_hash = ?", (hash_token(token),))

    # ------------------------------------------------------------- histórico

    def salvar_correcao(
        self,
        user_id: int,
        titulo: str,
        arquivos: dict[str, str],
        avaliacao: dict[str, Any],
        avisos: list[str],
    ) -> dict[str, Any]:
        criado_em = _iso(_agora())
        with self._conn() as con:
            cur = con.execute(
                "INSERT INTO correcoes (user_id, titulo, arquivo_prova, arquivo_gabarito, nota, resumo, "
                "avaliacao_json, avisos_json, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    titulo.strip(),
                    arquivos.get("prova", ""),
                    arquivos.get("gabarito", ""),
                    int(avaliacao["nota"]),
                    str(avaliacao.get("resumo_geral", "")),
                    json.dumps(avaliacao, ensure_ascii=False),
                    json.dumps(avisos, ensure_ascii=False),
                    criado_em,
                ),
            )
            return {"id": cur.lastrowid, "criado_em": criado_em}

    def listar_correcoes(self, user_id: int) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT id, titulo, nota, resumo, criado_em FROM correcoes "
                "WHERE user_id = ? ORDER BY criado_em DESC, id DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def obter_correcao(self, user_id: int, correcao_id: int) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute(
                "SELECT * FROM correcoes WHERE id = ? AND user_id = ?", (correcao_id, user_id)
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "titulo": row["titulo"],
            "criado_em": row["criado_em"],
            "arquivos": {"prova": row["arquivo_prova"], "gabarito": row["arquivo_gabarito"]},
            "avaliacao": json.loads(row["avaliacao_json"]),
            "avisos": json.loads(row["avisos_json"]),
        }

    def remover_correcao(self, user_id: int, correcao_id: int) -> bool:
        with self._conn() as con:
            cur = con.execute(
                "DELETE FROM correcoes WHERE id = ? AND user_id = ?", (correcao_id, user_id)
            )
            return cur.rowcount > 0