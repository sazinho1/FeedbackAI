"""Linha de comando do FeedbackAÍ."""

from __future__ import annotations

import argparse
import json
import logging
import sys

from feedbackai.config import ConfiguracaoInvalidaError, carregar_configuracoes


def _imprimir(resultado) -> None:
    avaliacao = resultado.avaliacao

    print(f"Nota: {avaliacao.nota}")
    print(f"Resumo: {avaliacao.resumo_geral}")

    for item in avaliacao.itens:
        print(f"\n{item.questao}: {item.status}")
        if item.explicacao_erro:
            print(f"  Erro: {item.explicacao_erro}")

    if avaliacao.conteudos_para_rever:
        print("\nConteúdos para rever:")
        for conteudo in avaliacao.conteudos_para_rever:
            print(f"- {conteudo}")

    if avaliacao.fontes_sugeridas:
        print("\nFontes sugeridas:")
        for fonte in avaliacao.fontes_sugeridas:
            print(f"- {fonte.topico}: {fonte.sugestao}")

    if resultado.avisos:
        print("\nAvisos de consistência:")
        for aviso in resultado.avisos:
            print(f"- {aviso}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="feedbackai", description="Agente corretor de provas")
    sub = parser.add_subparsers(dest="comando", required=True)

    corrigir = sub.add_parser("corrigir", help="Corrige uma prova pela linha de comando")
    corrigir.add_argument("gabarito", help="Caminho do gabarito (.pdf, .png ou .txt)")
    corrigir.add_argument("prova", help="Caminho da prova do aluno (.pdf, .png ou .txt)")
    corrigir.add_argument("--json", action="store_true", help="Imprime o resultado em JSON")

    servir = sub.add_parser("servir", help="Sobe o site e a API")
    servir.add_argument("--host", default="127.0.0.1")
    servir.add_argument("--porta", type=int, default=8000)
    servir.add_argument("--reload", action="store_true", help="Recarrega ao editar o código")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)

    if args.comando == "servir":
        import uvicorn

        uvicorn.run("api.main:app", host=args.host, port=args.porta, reload=args.reload)
        return

    # Imports pesados (langchain) só aqui, para `feedbackai servir --help` etc. ficarem rápidos.
    from core.agente_correcao import AgenteCorrecao
    from ingestion.file_loader import (
        ArquivoIlegivelError,
        ArquivoMuitoGrandeError,
        ArquivoNaoEncontradoError,
        ExtensaoNaoSuportadaError,
    )
    from utils.validacao import ArquivosInconsistentesError

    try:
        agente = AgenteCorrecao(carregar_configuracoes())
        resultado = agente.avaliar(args.gabarito, args.prova)
    except ConfiguracaoInvalidaError as exc:
        sys.exit(f"Erro de configuração: {exc}")
    except (
        ArquivoNaoEncontradoError,
        ExtensaoNaoSuportadaError,
        ArquivoMuitoGrandeError,
        ArquivoIlegivelError,
        ArquivosInconsistentesError,
    ) as exc:
        sys.exit(f"Erro nos arquivos de entrada: {exc}")

    if args.json:
        print(json.dumps(
            {"avaliacao": resultado.avaliacao.model_dump(mode="json"), "avisos": resultado.avisos},
            ensure_ascii=False, indent=2,
        ))
    else:
        _imprimir(resultado)
