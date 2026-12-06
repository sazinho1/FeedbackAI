"""Testes de senhas, tokens e limitador de login (sem rede, sem API key)."""

from api import seguranca


def test_hash_de_senha_nao_guarda_a_senha_e_valida():
    h = seguranca.hash_senha("senha-segura-123")
    assert "senha-segura-123" not in h
    assert seguranca.verificar_senha("senha-segura-123", h)
    assert not seguranca.verificar_senha("outra-senha", h)


def test_mesma_senha_gera_hashes_diferentes():
    assert seguranca.hash_senha("abcdefgh") != seguranca.hash_senha("abcdefgh")


def test_hash_malformado_nao_quebra():
    assert not seguranca.verificar_senha("x", "lixo")
    assert not seguranca.verificar_senha("x", "md5$1$2$3$a$b")


def test_email():
    assert seguranca.normalizar_email("  Maria@Escola.COM ") == "maria@escola.com"
    assert seguranca.email_valido("maria@escola.com")
    assert not seguranca.email_valido("maria@escola")
    assert not seguranca.email_valido("sem arroba.com")


def test_token_e_hash():
    t1, t2 = seguranca.novo_token(), seguranca.novo_token()
    assert t1 != t2 and len(t1) >= 40
    assert seguranca.hash_token(t1) != t1
    assert seguranca.hash_token(t1) == seguranca.hash_token(t1)


def test_limitador_bloqueia_depois_de_n_falhas_e_zera():
    lim = seguranca.LimitadorLogin(max_falhas=3, janela_segundos=60)
    for _ in range(2):
        lim.registrar_falha("a@a.com")
    assert not lim.bloqueado("a@a.com")
    lim.registrar_falha("a@a.com")
    assert lim.bloqueado("a@a.com")
    assert not lim.bloqueado("b@b.com")
    lim.zerar("a@a.com")
    assert not lim.bloqueado("a@a.com")
