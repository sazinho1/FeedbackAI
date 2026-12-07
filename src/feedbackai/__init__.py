from feedbackai.config import (
    MIME_TYPES_SUPORTADOS,
    ConfiguracaoInvalidaError,
    Settings,
    carregar_configuracoes,
)


def main() -> None:
    """Entrada do comando `feedbackai` (ver [project.scripts] no pyproject.toml).

    Import preguiçoso: o CLI puxa langchain, e quem só quer importar
    feedbackai.config não deveria pagar esse custo.
    """
    from feedbackai.cli import main as _main

    _main()


__all__ = [
    "MIME_TYPES_SUPORTADOS",
    "ConfiguracaoInvalidaError",
    "Settings",
    "carregar_configuracoes",
    "main",
]
