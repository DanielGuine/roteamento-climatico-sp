# cost-guard — Kill switch de custo do Google Cloud

Cloud Function que **desativa o faturamento do projeto** quando um orçamento
(budget) do Cloud Billing é estourado. É a última linha de defesa contra
cobranças: ao desvincular a conta de faturamento, todo custo para — e os
serviços (incluindo o Cloud Run) são desligados.

> Trava agressiva, pensada para POC: prefere derrubar a aplicação a gerar conta.
> Para parar apenas alguns recursos (em vez de tudo), veja a documentação da
> Google sobre "control resource usage with notifications".

## Como funciona

```
Budget (Cloud Billing)  ──notifica──▶  Pub/Sub topic  ──aciona──▶  stop_billing()
                                                                        │
                                              custo >= orçamento?  ─────┤
                                                                        ▼
                                              remove o billing account do projeto
```

- `main.py` — função `stop_billing` (ponto de entrada, gatilho Pub/Sub).
- `requirements.txt` — dependência da Cloud Billing API.

## Deploy

O passo a passo completo (criar o tópico Pub/Sub, o orçamento que publica nele,
e conceder as permissões) está em `../DEPLOY.md`, seção "Trava 3 — Kill switch".

Resumo dos comandos (ajuste os valores entre `< >`):

```bash
gcloud functions deploy cost-guard \
  --gen2 \
  --runtime=python312 \
  --region=<REGIAO> \
  --source=cost-guard \
  --entry-point=stop_billing \
  --trigger-topic=<TOPICO_PUBSUB_DO_BUDGET> \
  --set-env-vars=GCP_PROJECT_ID=<SEU_PROJECT_ID> \
  --service-account=<SA_DA_FUNCAO>@<SEU_PROJECT_ID>.iam.gserviceaccount.com
```

## Reativar o billing depois de disparado

O kill switch não se "desfaz" sozinho. Para voltar ao ar, revincule a conta de
faturamento ao projeto em **Billing → Account management**, ou:

```bash
gcloud billing projects link <SEU_PROJECT_ID> --billing-account=<BILLING_ACCOUNT_ID>
```
