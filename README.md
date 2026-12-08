# Roteamento Climático — São Paulo (POC)

Aplicação web de roteamento viário que desvia de alagamentos e considera a
intensidade de chuva, sobre a malha viária da capital de São Paulo. Replica e
estende o artigo "Rain and flood informed vehicle routing problem" (SBPO 2023).

> POC (prova de conceito) de um projeto maior. Hospedada no **Google Cloud Run**
> dentro da cota gratuita, com travas de custo para evitar cobrança.

## Colaboradores
- [Leonardo Macedo](https://github.com/LeonardoALMacedo)
- [Fausto Cavalleiro](https://github.com/faustocmb)
- [Nikolas Lukin](https://github.com/lukinusp)

## Como funciona

- O servidor Flask carrega a malha viária (grafo + índices espaciais) do cache
  binário `sao_paulo.pkl` na inicialização e **não acessa a rede** para rotear.
- Algoritmos: Dijkstra e A\* com pesos climáticos (penalidade por rua alagada e
  fator de chuva), além de roteamento de múltiplas paradas (TSP).
- O `sao_paulo.pkl` (~104 MB) é versionado via **Git LFS**.

## Arquitetura de dados

| Arquivo | Uso | Versionado? |
|---------|-----|-------------|
| `sao_paulo.pkl` | Carregado em runtime pelo app | ✅ Git LFS |
| `sao_paulo.graphml` | Insumo local para gerar o `.pkl` | ❌ (gitignored) |
| `sudeste-*.osm.pbf` | Insumo bruto do OpenStreetMap | ❌ (gitignored) |

Para regenerar a malha a partir do `.pbf`: `python baixar_mapa.py`.

## Rodar localmente

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                    # http://127.0.0.1:5050
```

Em produção o servidor é o Gunicorn (ver `Dockerfile`), escutando na porta
definida pela variável `PORT` (o Cloud Run injeta 8080 por padrão).

## Aplicação Web
https://roteamento-climatico-bdub6f4swa-uc.a.run.app

## Deploy

Push na branch `master` do GitHub → o workflow em `.github/workflows/deploy.yml`
constrói a imagem Docker, publica no Artifact Registry e faz deploy no Google
Cloud Run automaticamente. Veja `DEPLOY.md` para a configuração inicial (projeto
GCP, Workload Identity Federation e as travas de custo) e `SECURITY.md` para o
modelo de segurança.

## Testes

```bash
python -m unittest test_multistop test_app -v
```
