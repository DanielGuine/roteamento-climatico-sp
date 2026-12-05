"""
Kill switch de custo para o Google Cloud.

Esta Cloud Function é acionada por mensagens Pub/Sub publicadas por um orçamento
(budget) do Cloud Billing. Quando o custo acumulado atinge/ultrapassa o valor do
orçamento, ela DESVINCULA a conta de faturamento do projeto — o que interrompe
toda a cobrança (e derruba os serviços, incluindo o Cloud Run).

É a trava mais agressiva possível: garante custo zero ao preço de tirar a
aplicação do ar. Adequado para uma POC, onde "ficar fora do ar" é preferível a
"gerar fatura".

Fluxo:
    Budget  --(notificação)-->  Pub/Sub topic  --(gatilho)-->  esta função
    -> se custo >= orçamento, remove o billing account do projeto.

Variáveis de ambiente esperadas:
    GCP_PROJECT_ID  -> id do projeto cujo billing será desligado (ex.: meu-projeto-123)

Permissões necessárias (na conta de serviço da função):
    roles/billing.projectManager  no projeto
    (e a função precisa conseguir chamar a Cloud Billing API)

Baseado no padrão oficial documentado pela Google em
"Disable billing usage with notifications".
"""

import base64
import json
import os

from googleapiclient import discovery

# Projeto cujo billing será desativado quando o orçamento estourar.
PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "")
PROJECT_NAME = f"projects/{PROJECT_ID}"

# Cliente da Cloud Billing API (montado uma vez por instância da função).
_billing = discovery.build("cloudbilling", "v1", cache_discovery=False)


def stop_billing(event, context):
    """
    Ponto de entrada da Cloud Function (gatilho Pub/Sub).

    `event["data"]` é o payload base64 da notificação de orçamento, com os
    campos `costAmount` e `budgetAmount`.
    """
    if not PROJECT_ID:
        print("ERRO: variável GCP_PROJECT_ID não configurada; nada a fazer.")
        return

    pubsub_data = event.get("data")
    if not pubsub_data:
        print("Mensagem Pub/Sub sem 'data'; ignorando.")
        return

    try:
        payload = json.loads(base64.b64decode(pubsub_data).decode("utf-8"))
    except (ValueError, TypeError) as exc:
        print(f"Não foi possível decodificar a notificação de orçamento: {exc}")
        return

    cost = float(payload.get("costAmount", 0.0))
    budget = float(payload.get("budgetAmount", 0.0))
    print(f"Notificação de orçamento: custo={cost} orçamento={budget}")

    # Ainda dentro do orçamento: não faz nada.
    if cost < budget:
        print("Custo abaixo do orçamento; billing mantido ativo.")
        return

    # Estourou: desabilita o billing do projeto.
    if _is_billing_enabled(PROJECT_NAME):
        print(f"ORÇAMENTO ESTOURADO. Desativando o billing de {PROJECT_NAME}...")
        _disable_billing(PROJECT_NAME)
    else:
        print("Billing já está desativado neste projeto; nada a fazer.")


def _is_billing_enabled(project_name):
    """Verifica se o projeto tem uma conta de faturamento ativa."""
    try:
        res = _billing.projects().getBillingInfo(name=project_name).execute()
        return bool(res.get("billingEnabled", False))
    except Exception as exc:  # noqa: BLE001
        # Em caso de erro ao consultar, assume habilitado para forçar a tentativa
        # de desligar (fail-safe em direção a NÃO gastar).
        print(f"Aviso: falha ao checar status do billing ({exc}); assumindo ativo.")
        return True


def _disable_billing(project_name):
    """Remove a conta de faturamento do projeto (billingAccountName vazio)."""
    body = {"billingAccountName": ""}  # string vazia = desvincular billing
    try:
        res = (
            _billing.projects()
            .updateBillingInfo(name=project_name, body=body)
            .execute()
        )
        print(f"Billing desativado com sucesso: {json.dumps(res)}")
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO ao desativar o billing: {exc}")
        raise
