# Guia de deploy — GitHub + CI automático para Hugging Face Spaces

Arquitetura escolhida (100% gratuita, sem cartão de crédito):

```
  você  ──git push──▶  GitHub (master)  ──GitHub Actions──▶  Hugging Face Space (Docker)
                                                                   │
                                                          rebuild do container
                                                          app no ar em ~2-4 min
```

O Hugging Face Spaces (Docker) foi escolhido em vez de Render/AWS free tier
porque oferece **16 GB de RAM gratuitos**, suficientes para carregar o grafo e
os índices espaciais em memória. A Render gratuita (512 MB) e a EC2 t2.micro
(1 GB) não dão conta com folga.

---

## Passo 0 — Pré-requisito obrigatório: instalar o Git LFS

O arquivo `sao_paulo.pkl` tem ~104 MB e **excede o limite de 100 MB do GitHub**.
Ele precisa ser versionado via Git LFS. O LFS ainda **não está instalado** nesta
máquina. Instale e inicialize:

```bash
sudo apt-get update && sudo apt-get install -y git-lfs
git lfs install
```

O rastreamento do `.pkl` já está configurado em `.gitattributes`
(`*.pkl filter=lfs ...`), então basta adicionar e commitar o arquivo:

```bash
git add sao_paulo.pkl
git commit -m "data: adiciona malha viária sao_paulo.pkl via Git LFS"
```

> O commit inicial do projeto foi feito **sem** o `.pkl` justamente para não
> gravar um blob de 104 MB no histórico comum do git (o que quebraria o push).
> Com o LFS ativo, o arquivo entra como ponteiro LFS.

Confirme que o LFS pegou o arquivo:

```bash
git lfs ls-files        # deve listar sao_paulo.pkl
```

---

## Passo 1 — Criar o repositório no GitHub

1. Crie um repositório novo (vazio, sem README) em <https://github.com/new>.
   Ex.: `roteamento-climatico-sp`.
2. Conecte e envie:

```bash
git remote add origin https://github.com/DanielGuine/roteamento-climatico-sp.git
git push -u origin master
```

No primeiro push, o GitHub envia os objetos LFS automaticamente. Se pedir
credenciais, use seu usuário e um **Personal Access Token** (Settings >
Developer settings > Tokens) como senha.

---

## Passo 2 — Criar o Hugging Face Space

1. Crie uma conta gratuita em <https://huggingface.co/join>.
2. Vá em <https://huggingface.co/new-space> e configure:
   - **Owner**: seu usuário.
   - **Space name**: ex. `roteamento-climatico-sp` (anote — é o `HF_SPACE`).
   - **SDK**: selecione **Docker** (não Streamlit/Gradio).
   - **Hardware**: **CPU basic — FREE**.
   - **Visibility**: **Public** (exigido no tier gratuito).
3. Clique em **Create Space**. Ele nasce vazio; o CI vai preenchê-lo.

---

## Passo 3 — Gerar o token de escrita do Hugging Face

1. Acesse <https://huggingface.co/settings/tokens>.
2. **New token** → tipo **Fine-grained** (ou **Write**) → copie o valor
   (começa com `hf_...`).
3. Se escolher *Fine-grained*, conceda apenas **Write access to this Space**
   (menor privilégio): o token passa a servir só para publicar neste Space, e
   não dá acesso ao resto da sua conta Hugging Face.

> Este token dá acesso **somente** ao seu Hugging Face — nunca às suas contas
> Google, AWS ou e-mail. Se por qualquer motivo ele vazar, revogue-o em um
> clique na mesma página de tokens e gere outro.

---

## Passo 4 — Cadastrar os secrets no GitHub

No repositório do GitHub: **Settings → Secrets and variables → Actions →
New repository secret**. Crie os três:

| Secret        | Valor                                             |
|---------------|---------------------------------------------------|
| `HF_TOKEN`    | o token `hf_...` do Passo 3                        |
| `HF_USERNAME` | seu usuário do Hugging Face (o *owner* do Space)   |
| `HF_SPACE`    | o nome do Space (ex.: `roteamento-climatico-sp`)   |

---

## Passo 5 — Disparar o primeiro deploy

O workflow `.github/workflows/deploy.yml` roda a cada push na `master`. Para
disparar agora, faça qualquer push (ex.: o commit do `.pkl` do Passo 0):

```bash
git push origin master
```

Acompanhe em **Actions** no GitHub. Ao terminar, o Space reconstrói o container
e publica em:

```
https://huggingface.co/spaces/<HF_USERNAME>/<HF_SPACE>
```

A URL pública da app fica em `https://<HF_USERNAME>-<HF_SPACE>.hf.space`.

> O primeiro build leva alguns minutos (instala osmnx, scikit-learn etc.). A
> primeira inicialização também constrói/valida os índices a partir do `.pkl`.

---

## Fluxo do dia a dia

A partir daqui, para refletir qualquer mudança em produção:

```bash
git add .
git commit -m "feat: minha alteração"
git push origin master      # o CI faz o deploy sozinho
```

---

## Solução de problemas

- **Push ao GitHub rejeitado por tamanho de arquivo**: o LFS não estava ativo
  quando o `.pkl` foi commitado. Rode `git lfs install`, depois
  `git rm --cached sao_paulo.pkl`, `git add sao_paulo.pkl` e recommite.
- **Build do Space falha por memória no boot**: confirme que está no hardware
  *CPU basic* (16 GB). Em último caso, reduza os índices espaciais.
- **Actions falha em "Push para o Hugging Face Space"**: cheque se os três
  secrets existem e se o `HF_TOKEN` tem permissão de **escrita** no Space.
- **App sobe mas retorna erro de malha não encontrada**: confirme que o
  `sao_paulo.pkl` foi realmente enviado via LFS (`git lfs ls-files`) e que
  chegou ao Space (aba *Files* do Space deve mostrá-lo como arquivo LFS).

---

## Segurança — como as credenciais são protegidas

Nenhuma credencial fica no código. Resumo de como o segredo é tratado:

- **O token nunca é commitado.** Ele vive apenas como *GitHub Actions Secret*
  (criptografado em repouso pelo GitHub) e é injetado no workflow em tempo de
  execução via `${{ secrets.HF_TOKEN }}`.
- **Mascaramento automático nos logs.** O GitHub substitui qualquer aparição do
  valor do secret na saída do workflow por `***`.
- **Token fora da URL do git.** O workflow injeta o token como um cabeçalho HTTP
  efêmero (`http.extraHeader`) só durante o push, em vez de embuti-lo na URL do
  remote. Assim o segredo não fica gravado no `.git/config` do runner.
- **Menor privilégio.** O `GITHUB_TOKEN` do job é somente-leitura
  (`permissions: contents: read`) e `persist-credentials: false` evita que ele
  seja guardado no runner. O token do HF, sendo *fine-grained*, só pode escrever
  no Space.
- **Escopo isolado.** O `HF_TOKEN` dá acesso apenas ao Hugging Face. Ele não
  toca nas suas contas Google, AWS, GitHub ou e-mail.

### Checklist que depende de você (não dá para garantir via código)

- [ ] Nunca cole o token `hf_...` em código, commit, issue ou chat. Só no campo
      de *secret* do GitHub.
- [ ] Prefira token **fine-grained** com permissão restrita a este Space.
- [ ] Decida a **visibilidade do repositório**. Em repo público, o `deploy.yml`
      fica visível (os *secrets* continuam ocultos), mas PRs de terceiros não
      recebem seus secrets — comportamento padrão seguro do GitHub.
- [ ] Se o token vazar, **revogue imediatamente** em
      <https://huggingface.co/settings/tokens> e gere outro.
- [ ] Rotacione o token periodicamente (ex.: a cada poucos meses).

### Se algum dia um segredo for commitado por engano

Trocar o valor não basta — ele fica no histórico do git. O procedimento é:
1. **Revogar/rotacionar** a credencial exposta na origem (HF, GCP, etc.).
2. Remover do histórico (ex.: `git filter-repo`) e forçar o push.
3. Trocar o valor no *secret* do GitHub.
