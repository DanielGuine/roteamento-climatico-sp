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
2. **New token** → tipo **Write** → copie o valor (começa com `hf_...`).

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
  secrets existem e se o `HF_TOKEN` é do tipo **Write**.
- **App sobe mas retorna erro de malha não encontrada**: confirme que o
  `sao_paulo.pkl` foi realmente enviado via LFS (`git lfs ls-files`) e que
  chegou ao Space (aba *Files* do Space deve mostrá-lo como arquivo LFS).
