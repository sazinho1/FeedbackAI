# FeedbackAÍ

Agente de IA que ajuda **professores** a corrigir atividades (provas, listas de exercícios) e a dar
feedback individualizado a cada aluno.

O professor envia **dois arquivos** — o gabarito e a atividade respondida pelo aluno. O agente compara
os dois e devolve uma **nota de 0 a 100**, a análise de cada questão, os **conteúdos que o aluno deve
rever** e **sugestões de onde estudar**. O professor lê o resultado e decide o que encaminhar ao aluno.
---

## Sumário

1. [Por que existe](#por-que-existe)
2. [Como funciona](#como-funciona)
3. [Funcionalidades e como usá-las](#funcionalidades-e-como-usá-las)
4. [Formato do resultado](#formato-do-resultado)
5. [Estrutura do código](#estrutura-do-código)
6. [Regras de validação e erros](#regras-de-validação-e-erros)
7. [Configuração](#configuração)
8. [Instalação e execução](#instalação-e-execução)
9. [Deploy e persistência de dados](#deploy-e-persistência-de-dados)
10. [Testes](#testes)
11. [Limites e o que ainda não existe](#limites-e-o-que-ainda-não-existe)
12. [Autores](#autores)

---

## Por que existe

Em entrevista com um professor, apareceu uma necessidade clara: **mais tempo para corrigir de forma
individualizada**. O volume de atividades e de disciplinas dificulta não só a correção, mas sobretudo o
feedback detalhado — apontar o erro, indicar o que retomar e orientar o aluno. Muitas vezes isso consome muitas
horas fora da jornada de trabalho.

A proposta é um fluxo **Human-in-the-Middle**: a IA faz a etapa inicial (corrigir e redigir o feedback) e
o **professor mantém a supervisão e a decisão final** sobre o que chega ao aluno.

## Como funciona

```
 Professor ── gabarito + prova ──▶  Site (web/)  ──▶  POST /api/corrigir
                                                            │
                                                            ▼
                                                    AgenteCorrecao
                                (valida arquivos → monta prompt → chama o Gemini)
                                                            |
 Professor ◀── nota, itens, conteúdos, fontes, avisos ──────┘
```

Passo a passo dentro do agente (`src/core/agente_correcao.py`):

1. **Carrega e valida** os dois arquivos (existem? extensão aceita? tamanho dentro do limite?).
2. **Confere** se gabarito e prova não são o mesmo arquivo enviado duas vezes.
3. **Monta uma mensagem multimodal**: o *system prompt* + o gabarito (rotulado) + a prova (rotulada).
4. **Chama o modelo** (padrão `gemini-3.5-flash`) com saída estruturada: ele é obrigado a responder no
   formato de `AvaliacaoQuestao`.
5. **Verifica o resultado** contra regras de negócio e devolve a avaliação junto com uma lista de **avisos**
   caso o modelo tenha fugido de alguma regra.

## Funcionalidades e como usá-las

### 1. Corrigir uma prova (site)

1. Abra a página inicial (ou acesse <https://feedbackai-svue.onrender.com>).
2. Em **Gabarito do professor**, arraste o arquivo ou clique em *Selecionar arquivo*. Faça o mesmo em
   **Prova do aluno**. Aceita **PDF, TXT ou PNG**, até 20 MB cada.
3. Clique em **Iniciar correção** e aguarde (há um cronômetro e o botão *Cancelar*).
4. O site abre a tela de resultado.

> **Dica:** quanto mais explicado o gabarito (resolução passo a passo, pesos de cada questão, critérios de
> crédito parcial), melhor a correção. Se não houver pesos, as questões valem o mesmo.

### 2. Ler o resultado

| Elemento | O que mostra |
|---|---|
| **Nota (anel)** | Nota de 0 a 100 |
| **Barra e legenda** | Quantas questões ficaram corretas, parciais e incorretas |
| **Resumo geral** | Visão do desempenho em poucas frases (e alertas, se um arquivo não pôde ser lido) |
| **Questão por questão** | Resposta do aluno, resposta esperada, *o que ajustar* e *resolução passo a passo*. Dá para filtrar por status. As questões erradas já vêm abertas |
| **Conteúdos para rever** | Conceitos que o aluno precisa reforçar |
| **Fontes sugeridas** | Tipos de material de estudo (sem títulos ou links inventados) |
| **Avisos de consistência** | Alertas internos quando a resposta do modelo viola uma regra (ver [validação](#regras-de-validação-e-erros)) |

Botões: **Copiar feedback** (texto pronto para colar) e **Imprimir ou salvar em PDF**.

> O professor é quem valida. Leia o feedback antes de encaminhá-lo ao aluno.

### 3. Conta, configurações e histórico

- **Uso sem login:** Corrigir não exige login quando o servidor possui uma `GOOGLE_API_KEY` configurada no ambiente. Sem login, o resultado só existe na sessão atual do navegador.
- **Conta e chave própria:** Ao criar uma conta (**Entrar → Criar conta**), o professor passa a ter acesso à tela de **Configurações**, onde pode cadastrar e gerenciar sua própria chave da API do Gemini (armazenada de forma criptografada) e salvar suas correções automaticamente no **Histórico**.
- **Histórico:** Lista das suas correções (mais novas primeiro), com busca por título ou resumo. Abra uma para rever tudo ou exclua o que não precisa mais. Se você corrigiu antes de entrar, a tela de resultado oferece **Salvar no histórico**.
- **Isolamento:** Cada professor só enxerga as próprias correções e a própria chave.
- **Página de Ajuda:** O site conta com uma seção dedicada de **Ajuda**, explicando passo a passo como preparar arquivos, obter a chave do Gemini e interpretar os resultados.

### 4. Linha de comando

```bash
uv run feedbackai corrigir data/examples/matematica_gabarito.txt data/examples/matematica_prova_aluno.txt           
# corrige 'matematica_prova_aluno.txt' com base em 'matematica_gabarito.txt' 

uv run feedbackai corrigir GABARITO PROVA --json   
# saída em JSON

uv run feedbackai servir --reload                  
# sobe o site e a API
```

### 5. API

Rotas em `/api` (documentação interativa em `/api/docs`):

| Rota | Função |
|---|---|
| `POST /api/corrigir` | `multipart` com `gabarito` e `prova` (e `titulo`, opcional). Com `Authorization: Bearer <token>`, salva no histórico |
| `POST /api/auth/registro` · `POST /api/auth/login` | Criam a conta / entram. Devolvem o `token` |
| `GET /api/auth/me` · `POST /api/auth/logout` | Quem sou eu / sair |
| `GET /api/configuracoes` · `PUT /api/configuracoes` · `DELETE /api/configuracoes/chave-api` | Consulta, salva ou remove a chave de API individual do professor |
| `GET /api/historico` | Lista as correções do usuário |
| `GET /api/historico/{id}` · `DELETE /api/historico/{id}` | Abre / exclui uma correção |
| `POST /api/historico` | Salva uma correção feita antes do login |
| `GET /api/saude` | Verificação de saúde (para o deploy) |

```bash
curl -X POST http://localhost:8000/api/corrigir \
  -F "gabarito=@data/examples/matematica_gabarito.txt" \
  -F "prova=@data/examples/matematica_prova_aluno.txt"
```

## Formato do resultado

A resposta do agente segue o schema `AvaliacaoQuestao` (`src/schemas/avaliacao.py`):

```json
{
  "nota": 70,
  "resumo_geral": "Resumo do desempenho em até 3 frases.",
  "itens": [
    {
      "questao": "Questão 2",
      "status": "correto | parcialmente_correto | incorreto",
      "resposta_aluno": "Resumo do que o aluno respondeu",
      "resposta_esperada": "Resumo do que o professor esperava",
      "explicacao_erro": "O que está errado ou incompleto (null se correto)",
      "correcao_detalhada": "Resolução correta passo a passo (null se correto)"
    }
  ],
  "conteudos_para_rever": ["Conceito que o aluno precisa reforçar"],
  "fontes_sugeridas": [
    { "topico": "Conceito relacionado", "sugestao": "Tipo de material recomendado" }
  ]
}
```

Regras de saída (definidas no prompt e conferidas em código):

- **Nota 100:** só `nota` e `resumo_geral` (uma mensagem de parabéns). `itens`, `conteudos_para_rever` e
  `fontes_sugeridas` ficam vazios.
- **Nota diferente de 100:** `itens` detalha cada questão; `conteudos_para_rever` e `fontes_sugeridas` são preenchidos.
- **Arquivos ilegíveis ou de provas diferentes:** o problema aparece no `resumo_geral`; no segundo caso a nota é 0.
- A IA **não inventa** critérios (se o gabarito é ambíguo, sinaliza em `explicacao_erro`), **não penaliza**
  métodos alternativos corretos e **não inventa** títulos ou links de fontes.

## Estrutura do código

```
.
├── src/
│   ├── core/            agente_correcao.py   → AgenteCorrecao: orquestra todo o caso de uso
│   ├── llm/             client.py            → cria o cliente Gemini com saída estruturada
│   ├── ingestion/       file_loader.py       → lê, valida e converte arquivos em base64
│   ├── prompts/         systemprompt.py      → o prompt do agente (PROMPT_CORRECAO)
│   ├── schemas/         avaliacao.py         → o formato de saída (Pydantic)
│   ├── utils/           validacao.py         → regras de negócio em código
│   ├── feedbackai/      config.py, cli.py    → configurações (.env) e linha de comando
│   └── api/             main.py              → rotas FastAPI e entrega do site
│                        banco.py             → SQLite: contas, sessões, chaves e histórico
│                        seguranca.py         → senhas, tokens, criptografia, limite de tentativas
│                        ajustes.py           → ajustes do servidor (banco, CORS, sessão)
├── web/                 index.html · resultado.html · historico.html · login.html
│                        configuracoes.html · ajuda.html · style.css · script.js
├── data/                examples/ (provas de exemplo) · uploads/ (temporário) · feedbackai.db
└── tests/
```

| Módulo | Responsabilidade | Observação |
|---|---|---|
| `AgenteCorrecao` | Sequência completa: carregar → validar → montar mensagens → chamar o LLM → verificar | Único ponto que conhece o fluxo. CLI, API e testes dependem só dele |
| `ResultadoAvaliacao` | Envelope com `avaliacao` e `avisos` | Separa o que vai ao professor dos alertas de quem opera o sistema |
| `file_loader` | Existência, extensão e tamanho; gera o bloco multimodal | Falha cedo, antes de gastar uma chamada de API |
| `llm/client` | `ChatGoogleGenerativeAI.with_structured_output(AvaliacaoQuestao)` | Trocar de modelo ou provedor mexe só aqui |
| `systemprompt` | Papel, processo de correção, pontuação, regras de saída e tom | Edite aqui para mudar o comportamento do agente |
| `schemas/avaliacao` | `ItemAvaliado`, `FonteSugerida`, `AvaliacaoQuestao` | É o schema — e não o texto do prompt — que obriga o formato |
| `utils/validacao` | Arquivos idênticos, nota fora de 0–100, coerência da saída | Regras do prompt também são checadas em código |
| `feedbackai/config` | Lê o `.env` e valida na inicialização | Evita valores soltos pelo código |
| `api/main` | Camada HTTP: recebe os arquivos, chama o agente, traduz erros em respostas | Não tem regra de correção |
| `api/banco` | Toda consulta de histórico e configurações filtra por usuário | Um professor nunca acessa dados de outro |
| `api/seguranca` | Hash de senhas, tokens de sessão e criptografia das chaves de API | Protege credenciais armazenadas no SQLite |
| `web/script.js` | Upload, chamada à API, resultado, login, configurações, ajuda e histórico | Um único arquivo; cada página declara `data-page` |

Decisões de projeto:

- **Injeção do cliente LLM:** `AgenteCorrecao(settings, llm_estruturado=None)` aceita um cliente falso, então
  os testes rodam sem rede nem chave de API.
- **Falhar cedo:** entradas inválidas são recusadas antes de qualquer chamada ao modelo.
- **Avisos em vez de erros:** quando o modelo foge de uma regra "leve", a correção é entregue com avisos.
  Só inconsistências graves (nota fora do intervalo) interrompem o fluxo.
- **Arquivos do aluno não ficam no servidor:** cada requisição usa uma pasta temporária que é apagada ao final.

## Regras de validação e erros

| Situação | Resposta da API |
|---|---|
| Extensão fora de `.pdf`, `.png`, `.txt` | 415 |
| Arquivo maior que o limite (20 MB) | 413 |
| Arquivo não encontrado | 400 |
| Arquivo ilegível, ou gabarito e prova idênticos | 422 |
| Falha ou resposta inválida do modelo | 502 (detalhes só no log do servidor) |
| Chave do modelo não configurada (nem no `.env` nem na conta) | 503 |
| Histórico/conta/configurações sem login ou sessão vencida | 401 |
| Muitas tentativas de login erradas | 429 |

**Avisos de consistência** (não interrompem a correção):

- Nota 100, mas `itens`, `conteudos_para_rever` ou `fontes_sugeridas` não estão vazios.
- Nota diferente de 100, mas sem `itens` ou sem `conteudos_para_rever`.
- Itens incorretos ou parciais sem `explicacao_erro`.

## Configuração

Copie `.env.example` para `.env`:

| Variável | Para quê | Padrão |
|---|---|---|
| `GOOGLE_API_KEY` | Chave padrão da API do Gemini no servidor (opcional se os usuários cadastrarem chaves próprias) | — |
| `FEEDBACKAI_MODEL` | Modelo usado | `gemini-3.5-flash` |
| `FEEDBACKAI_TEMPERATURE` | Temperatura do modelo | `0.0` |
| `FEEDBACKAI_DB_PATH` | Arquivo do banco SQLite | `data/feedbackai.db` |
| `FEEDBACKAI_SESSAO_DIAS` | Validade do token de login no banco | `30` |
| `FEEDBACKAI_CHAVE_MESTRA` | Segredo usado para criptografar as chaves de API salvas pelos professores | derivada automaticamente se omitida |
| `FEEDBACKAI_CORS_ORIGINS` | Só se o site ficar em outro endereço que a API | vazio |

Limites do agente (timeout de 60 s, 2 tentativas, 20 MB por arquivo) ficam em `src/feedbackai/config.py`.

## Instalação e execução

Requisitos: Python 3.13+ e [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env     
# preencha GOOGLE_API_KEY, no .env, com sua respectiva chave (pode ser adquirida em "https://aistudio.google.com -> Get API Key")
uv run uvicorn api.main:app --reload --app-dir src
```

Abra <http://localhost:8000>. O mesmo processo serve o site e a API.

## Deploy e persistência de dados

A aplicação atualmente (07/12/2026) está hospedada no **Render** (<https://feedbackai-svue.onrender.com>) utilizando um *Web Service* gratuito:

- **Hibernação (*spin-down*) após 15 minutos:** No plano gratuito do Render, serviços web entram em modo de espera após **15 minutos sem tráfego**. A primeira requisição após a hibernação leva cerca de 1 minuto para reativar o servidor.
- **Disco efêmero (perda do SQLite):** O sistema de arquivos de instâncias gratuitas no Render é **efêmero**. Sempre que o serviço hiberna (após 15 minutos de inatividade), reinicia ou passa por um novo *deploy*, o arquivo local `data/feedbackai.db` é descartado. Consequentemente, **contas criadas, sessões ativas, chaves salvas e o histórico de correções são apagados** a cada ciclo de hibernação ou reinicialização.
- **Validade da sessão:** Em ambiente local ou com disco persistente, o login permanece válido por **30 dias** (`FEEDBACKAI_SESSAO_DIAS=30`). No deploy gratuito atual, a sessão expira na prática sempre que o servidor hiberna por inatividade.
- **Chave da API no Render:** A variável de ambiente `GOOGLE_API_KEY` pode ser configurada diretamente no painel *Environment* do Render como chave padrão do serviço, enquanto professores logados também podem inserir sua própria chave na tela de **Configurações**.

## Testes

```bash
uv run pytest
```

| Arquivo | Cobre |
|---|---|
| `test_schemas.py` | Formato de saída e limites da nota |
| `test_file_loader.py` | Leitura e validação dos arquivos |
| `test_validacao.py` | Regras de negócio e avisos |
| `test_seguranca.py`, `test_banco.py` | Senhas, sessões, criptografia de chaves e isolamento do histórico |
| `test_api.py` | Rotas da API com agente falso |

`tests/test_agente_correcao.py` é um script manual que chama o modelo de verdade
(`python tests/test_agente_correcao.py`, exige `GOOGLE_API_KEY`).

## Limites e o que ainda não existe

- **Não substitui o professor.** O resultado é uma proposta de correção a ser revisada.
- **Uma prova por vez.** Não há correção em lote.
- **Sem conversa de acompanhamento.** A proposta prevê que, depois da primeira correção, o professor possa
  enviar mensagens livres para pedir ajustes ou entender o raciocínio da IA. Isso **ainda não foi
  implementado**.
- **Sem aprovar, editar ou enviar ao aluno.** A validação é feita pelo professor lendo o resultado; o
  sistema não tem fluxo de aprovação nem entrega ao aluno.
- **Persistência no ambiente de demonstração:** No deploy gratuito atual, os dados no SQLite são perdidos após 15 minutos de inatividade.
- **Formatos:** apenas PDF, TXT e PNG.

Mais detalhes na documentação completa do projeto (`FeedbackAI_Documentacao_V2.docx`).

## Autores

- Gabriel Sá Nogueira Silva 
- Eduardo Silva de Oliveira

Feito com o auxílio de IA