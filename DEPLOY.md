# Guia de deploy — GitHub + CI automático para Google Cloud Run

# Guia de deploy — GitHub + Google Cloud Run

Arquitetura (gratuita dentro da cota do free tier do Cloud Run):

```
  você ─git push─▶ GitHub (master) ─GitHub Actions─▶ build imagem ─▶ Artifact Registry
                                                                           │
                                                                     deploy ▼
                                                                     Cloud Run (escala a zero)
```

## Mapa rápido: o que fazer e onde

Faça os passos **uma vez só**, na ordem. A coluna "Onde" evita a confusão de
misturar comandos:

| Passo | O que é | Onde roda |
|-------|---------|-----------|
| 0 | Git LFS + hash do `.pkl` | Terminal **local** |
| 1 | Repositório no GitHub (`git push`) | Terminal **local** |
| 2 | APIs + Artifact Registry | **Cloud Shell** (ou gcloud local) |
| 3 | Workload Identity Federation | **Cloud Shell** (ou gcloud local) |
| 4 | Variáveis no GitHub | Interface do **GitHub** |
| Travas | Orçamento + kill switch | Console + **Cloud Shell** |
| Deploy | build + deploy | **Automático** (GitHub Actions, a cada push) |

> O **Cloud Shell** é o terminal embutido do Console GCP (ícone `>_` no topo de
> <https://console.cloud.google.com>): já vem com `gcloud` instalada e logada.
> O `git push` do seu código fica no terminal **local**, pois é lá que estão o
> repositório e o `.pkl`.

O Cloud Run foi escolhido porque permite **RAM configurável** (o grafo + índices
não cabem nos 512 MB da Render nem com folga no 1 GB da EC2 free), tem **HTTPS
automático**, deploy gerenciado (zero manutenção de servidor) e um **free tier
mensal generoso**. O Hugging Face Spaces deixou de ter Docker gratuito.

> **Exige cartão de crédito** na conta de faturamento, mas a POC fica dentro da
> cota gratuita. As três travas de custo da seção final reduzem a quase zero o
> risco de cobrança — e o kill switch garante custo zero no pior caso.

Pré-requisitos: `git` e `git-lfs` no terminal local. Para os comandos `gcloud`
(Passos 2 e 3), use o **Cloud Shell** do Console — nada a instalar. Se preferir
rodá-los no terminal local, instale a CLI
([guia](https://cloud.google.com/sdk/docs/install)) e rode `gcloud auth login`.
O `docker` é opcional (só para testar o build localmente).

> A conta Google Cloud, o projeto e o faturamento são criados pelo Console web
> (sem CLI). Se você já fez isso, comece direto no Passo 2 — ele assume o
> projeto já criado.

---

## Passo 0 — Git LFS e hash do `.pkl`

O `sao_paulo.pkl` (~104 MB) excede o limite de 100 MB do GitHub e precisa de LFS.
O LFS **não está instalado** nesta máquina:

```bash
sudo apt-get update && sudo apt-get install -y git-lfs
git lfs install
```

O rastreamento já está em `.gitattributes`. Adicione e commite o arquivo, e gere
o hash de integridade:

```bash
git add sao_paulo.pkl
git commit -m "data: adiciona malha viária sao_paulo.pkl via Git LFS"
git lfs ls-files            # confirme que o .pkl aparece
sha256sum sao_paulo.pkl     # anote o hash de 64 caracteres (CEMADEN_PKL_SHA256)
```

---

## Passo 1 — Repositório no GitHub

Crie um repositório em <https://github.com/new> (ex.: `roteamento-climatico-sp`)
e envie:

```bash
git remote add origin https://github.com/DanielGuine/roteamento-climatico-sp.git
git push -u origin master
```

> Ajuste o nome em `.github/workflows/deploy.yml` na linha
> `if: github.repository == 'DanielGuine/roteamento-climatico-sp'` para casar
> com o nome real do seu repositório.

---

## Passo 2 — APIs e Artifact Registry no Google Cloud

> **Onde rodar:** o jeito mais fácil é o **Cloud Shell** — o terminal embutido
> no Console (ícone `>_` no topo direito de <https://console.cloud.google.com>).
> Ele já vem com a `gcloud` instalada e autenticada, então você NÃO precisa
> instalar nada nem rodar `gcloud auth login`. Alternativamente, use a `gcloud`
> no seu terminal local (aí sim precisa instalar e autenticar).

### Já feito por você (pela interface) ✅

- Projeto criado.
- Conta de faturamento vinculada.

Você só precisa de duas informações do que já criou:
- **Project ID** — no seletor de projetos, no topo do Console.
- **Billing account ID** (formato `XXXXXX-XXXXXX-XXXXXX`) — em
  **Billing → Account management**. (Só é usado lá no kill switch, Trava 3.)

### Falta fazer (obrigatório)

Defina as variáveis de apoio com o **Project ID real** e selecione o projeto:

```bash
export PROJECT_ID="<SEU_PROJECT_ID>"  # exatamente como aparece no Console
export REGION="us-central1"           # região Tier 1 (menor custo)
export REPO="app-images"              # nome do Artifact Registry
export SERVICE="roteamento-climatico" # nome do serviço Cloud Run

gcloud config set project "$PROJECT_ID"
```

Habilite as APIs usadas pelo deploy e pelas travas de custo:

```bash
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  iamcredentials.googleapis.com \
  cloudbilling.googleapis.com \
  cloudfunctions.googleapis.com \
  pubsub.googleapis.com \
  cloudbuild.googleapis.com
```

Crie o repositório de imagens no Artifact Registry:

```bash
gcloud artifacts repositories create "$REPO" \
  --repository-format=docker --location="$REGION"
```

---

## Passo 3 — Workload Identity Federation (CI sem chave JSON)

Essa é a forma **segura** de o GitHub Actions autenticar no GCP: tokens OIDC de
curta duração, sem chave de service account armazenada em secret (essencial num
repo público).

```bash
export PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
export GH_REPO="DanielGuine/roteamento-climatico-sp"   # ajuste

# 1. Service account que o CI vai personificar
gcloud iam service-accounts create gh-deployer \
  --display-name="GitHub Actions deployer"
export SA_EMAIL="gh-deployer@${PROJECT_ID}.iam.gserviceaccount.com"

# 2. Permissões mínimas para build + deploy
for ROLE in roles/run.admin roles/artifactregistry.writer roles/iam.serviceAccountUser; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${SA_EMAIL}" --role="$ROLE"
done

# 3. Pool e provedor OIDC do GitHub
gcloud iam workload-identity-pools create github-pool \
  --location=global --display-name="GitHub pool"

gcloud iam workload-identity-pools providers create-oidc github-provider \
  --location=global --workload-identity-pool=github-pool \
  --display-name="GitHub provider" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition="assertion.repository=='${GH_REPO}'" \
  --issuer-uri="https://token.actions.githubusercontent.com"

# 4. Permite SOMENTE este repositório personificar a service account
export POOL_ID="$(gcloud iam workload-identity-pools describe github-pool \
  --location=global --format='value(name)')"
gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/${POOL_ID}/attribute.repository/${GH_REPO}"

# 5. Valor do WIF_PROVIDER (anote)
echo "WIF_PROVIDER=${POOL_ID}/providers/github-provider"
echo "WIF_SERVICE_ACCOUNT=${SA_EMAIL}"
```

> A `attribute-condition` trava o acesso ao seu repositório específico — nenhum
> outro repo (nem um fork) consegue usar essa federação.

---

## Passo 4 — Variáveis no GitHub

No repositório: **Settings → Secrets and variables → Actions → Variables** (aba
*Variables*, não *Secrets* — nenhum destes é segredo). Crie:

| Variável              | Valor                                                        |
|-----------------------|--------------------------------------------------------------|
| `GCP_PROJECT_ID`      | seu `PROJECT_ID` (ex.: `roteamento-climatico-sp`)            |
| `GCP_REGION`          | `us-central1` (ou outra região Tier 1)                        |
| `GAR_REPOSITORY`      | `app-images` (nome do Artifact Registry)                      |
| `CLOUD_RUN_SERVICE`   | `roteamento-climatico`                                        |
| `WIF_PROVIDER`        | o valor de `WIF_PROVIDER` impresso no Passo 3                 |
| `WIF_SERVICE_ACCOUNT` | o `SA_EMAIL` (`gh-deployer@...iam.gserviceaccount.com`)       |
| `CEMADEN_PKL_SHA256`  | o hash do `.pkl` (Passo 0)                                    |

---

## Passo 5 — Primeiro deploy

Faça um push na `master` (ex.: o commit do `.pkl`):

```bash
git push origin master
```

Acompanhe em **Actions** no GitHub. O workflow constrói a imagem, publica no
Artifact Registry e faz o deploy. A URL final aparece no passo "Mostrar URL do
serviço" e termina em `.run.app`.

> O primeiro build leva alguns minutos. O primeiro acesso após ociosidade tem
> **cold start** (o container sobe e carrega o grafo), que pode levar vários
> segundos — comportamento esperado na escala a zero.

### Fluxo do dia a dia

```bash
git add .
git commit -m "feat: minha alteração"
git push origin master      # o CI faz o build e o deploy sozinho
```

---

## Travas de custo (mantêm você no free tier)

O free tier mensal do Cloud Run cobre com folga uma POC: ~2 milhões de
requisições, 180.000 vCPU-s e 360.000 GiB-s. As travas abaixo garantem que você
não saia disso por acidente.

### Trava 1 — Limites no serviço (já aplicados no `deploy.yml`)

- `--max-instances=1`: teto rígido de instâncias — o maior freio de custo.
- `--min-instances=0`: escala a zero quando ocioso (sem instância = sem cobrança).
- `--concurrency=40`: uma instância atende várias requisições, evitando escalar.
- `--memory=1Gi`, `--cpu=1`: CPU alocada só durante a requisição (modo mais barato).

Combinadas com o rate limiting do próprio app, é matematicamente difícil sair da
cota numa POC.

### Trava 2 — Orçamento com Spend Cap + alerta

Crie um orçamento baixo (ex.: **US$1**) com alertas e, se sua conta suportar,
*Spend Cap* (que pausa o uso ao atingir o teto):

1. Console → **Billing → Budgets & alerts → Create budget**.
2. Escopo: o projeto `roteamento-climatico-sp`.
3. Valor: US$1 (ou o que preferir como teto).
4. Alertas em 50%, 90%, 100% para o seu e-mail.
5. Marque **Connect a Pub/Sub topic to this budget** e crie/selecione um tópico
   (ex.: `budget-alerts`) — isso é o que aciona o kill switch da Trava 3.

> Observação honesta: alertas de orçamento, sozinhos, apenas **avisam** — não
> param o gasto. É por isso que configuramos também o kill switch (Trava 3). Se
> a sua conta oferecer a opção de *Spend Cap*, ative-a para um bloqueio nativo
> adicional.

### Trava 3 — Kill switch (desliga o billing no pior caso)

A Cloud Function em `cost-guard/` é acionada pelo tópico Pub/Sub do orçamento e,
ao detectar que o custo atingiu o teto, **desvincula a conta de faturamento do
projeto** — zerando qualquer cobrança (e derrubando os serviços).

```bash
# Service account da função, com permissão para mexer no billing do projeto
gcloud iam service-accounts create cost-guard-sa \
  --display-name="Cost guard kill switch"
export GUARD_SA="cost-guard-sa@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${GUARD_SA}" --role="roles/billing.projectManager"

# Deploy da função (gatilho = tópico Pub/Sub do orçamento da Trava 2)
gcloud functions deploy cost-guard \
  --gen2 --runtime=python312 --region="$REGION" \
  --source=cost-guard --entry-point=stop_billing \
  --trigger-topic=budget-alerts \
  --set-env-vars=GCP_PROJECT_ID="$PROJECT_ID" \
  --service-account="$GUARD_SA"
```

Para **reativar** depois de disparado (o kill switch não se desfaz sozinho):

```bash
gcloud billing projects link "$PROJECT_ID" --billing-account=<SEU_BILLING_ACCOUNT_ID>
```

---

## Solução de problemas

- **Push ao GitHub rejeitado por tamanho**: LFS não estava ativo quando o `.pkl`
  foi commitado. `git lfs install`, `git rm --cached sao_paulo.pkl`,
  `git add sao_paulo.pkl` e recommite.
- **Deploy falha na autenticação (OIDC)**: confira as variáveis `WIF_PROVIDER` e
  `WIF_SERVICE_ACCOUNT` e se a `attribute-condition` tem o nome exato do repo.
- **Container falha no boot por memória (OOM)**: troque `--memory=1Gi` por
  `--memory=2Gi` no `deploy.yml`. Ainda cabe no free tier de uma POC.
- **Cold start muito lento / timeout**: aumente `--timeout` no `deploy.yml`. O
  carregamento do grafo é o gargalo do primeiro acesso.
- **App sobe mas recusa a malha ("SHA-256 não confere")**: o valor de
  `CEMADEN_PKL_SHA256` não corresponde ao `.pkl`. Rode `sha256sum sao_paulo.pkl`
  e atualize a variável. Refaça sempre que regenerar o `.pkl`.
- **Serviço sumiu / 403 após um tempo**: pode ser o kill switch da Trava 3 ter
  disparado. Cheque o billing do projeto e os logs da função `cost-guard`.

---

## Segurança — como as credenciais são protegidas

- **Sem chave JSON de longa duração.** O CI autentica por Workload Identity
  Federation (OIDC): tokens de curta duração, escopo travado ao seu repositório.
- **Nada de segredo no código.** Os identificadores do GCP ficam em *Variables*
  do GitHub; não há chave a vazar.
- **Menor privilégio.** A service account de deploy tem só `run.admin`,
  `artifactregistry.writer` e `serviceAccountUser`. A do kill switch tem só
  `billing.projectManager`.
- **CI à prova de fork.** O workflow dispara só em `push` na `master` (nunca em
  `pull_request`) e é restrito ao repositório original. Veja `SECURITY.md`.
- **Proteções do repositório público**: ative branch protection na `master`,
  "require approval for external contributors" em Actions, Dependabot e secret
  scanning/push protection (Settings → Code security).
