# Política de Segurança

Este é um projeto de prova de conceito (POC) acadêmica de roteamento viário.
Mesmo sendo uma POC, o repositório é público e a aplicação é exposta na web,
então algumas proteções foram aplicadas.

## Como reportar uma vulnerabilidade

Se encontrar um problema de segurança, **não abra uma issue pública**. Use a aba
*Security → Report a vulnerability* do GitHub (Private Vulnerability Reporting)
ou entre em contato com o mantenedor em particular. Descreva o passo a passo para
reproduzir e o impacto esperado.

## Proteções implementadas

### Credenciais
- Nenhum segredo fica no código-fonte. O token de deploy do Hugging Face vive
  apenas como *GitHub Actions Secret* (criptografado) e é injetado em tempo de
  execução. Veja `DEPLOY.md` para o modelo de credenciais do CI.

### CI/CD (GitHub Actions)
- O workflow de deploy dispara apenas em `push` na `master` — **nunca** em
  `pull_request`/`pull_request_target`. PRs de forks não executam o workflow e
  não têm acesso aos secrets.
- O job é restrito ao repositório original (`if: github.repository == ...`).
- `permissions: contents: read` e `persist-credentials: false` (menor
  privilégio). O token do HF é injetado por cabeçalho HTTP efêmero, não pela URL.

### Aplicação (Flask)
- **Rate limiting** (Flask-Limiter) em todos os endpoints de API, com limites
  mais apertados nos que consultam o Nominatim (`/api/search`, `/api/geocode`),
  para impedir que o servidor seja usado como proxy aberto de geocoding.
- **Validação geográfica**: origem, destino e paradas precisam estar dentro da
  bounding box de São Paulo; coordenadas e raios são convertidos para `float`.
- **Mensagens de erro sanitizadas**: exceções internas viram respostas genéricas
  em JSON; o detalhe (traceback) fica apenas nos logs do servidor.
- **Integridade do cache**: o `sao_paulo.pkl` é desserializado com `pickle`, que
  executa código embutido. Quando a variável `CEMADEN_PKL_SHA256` está definida,
  o app só carrega o `.pkl` se o hash SHA-256 conferir; caso contrário, recusa o
  arquivo. Veja `DEPLOY.md` (seção de integridade do pickle).
- `debug=False` em produção; o servidor roda sob Gunicorn (ver `Dockerfile`).

## Limitações conhecidas (aceitáveis para uma POC)

- O rate limit usa armazenamento em memória (`memory://`), adequado para 1
  worker. Em múltiplos workers/instâncias, use um backend compartilhado.
- Não há autenticação de usuários — a aplicação é uma demo pública de leitura.
- As dependências são fixadas por versão; rode auditorias periódicas
  (ex.: `pip-audit`) e atualize quando houver correções de segurança.
