---
name: milp-optimization-auditor
description: Audits, verifies, and optimizes Mixed-Integer Linear Programming (MILP) formulations and Gurobi/Python solver models. Checks for constraint redundancy, variable bounds, symmetry breaking, epsilon perturbation, and numerical stability.
---

# MILP Optimization Auditor (Operations Research & Solver Tuning)

Esta skill orienta o agente na auditoria técnica, diagnóstico de desempenho e refinamento de modelos de **Programação Linear Inteira Mista (MILP)** implementados em Python (via `gurobipy`, `PuLP`, `Pyomo` ou `MIP`).

## Checklist de Auditoria e Boas Práticas MILP

Sempre que analisar, implementar ou depurar um código de otimização matemática, aplique as seguintes verificações:

### 1. Quebra de Simetria e Desempate Lexicográfico
- **Problema:** Em problemas de Cobertura de Conjuntos (*Set Covering*), soluções simétricas (estações intercambiáveis de mesmo custo) criam nós degenerados na árvore de Branch-and-Bound, aumentando o esforço de busca.
- **Auditoria:** Verifique se a perturbação $\varepsilon$ satisfaz:
  $$\varepsilon \cdot \max(IS_i) < 1.0$$
  Para $\varepsilon = 10^{-3}$ e $IS \in [0, 1]$, o valor máximo do termo é $0{,}001 < 1{,}0$, garantindo que a hierarquia não seja violada.

### 2. Estabilidade Numérica e Escala dos Coeficientes
- **Tolerâncias de Solver:** Evite misturar coeficientes na matriz de restrições ou na função objetivo com ordens de grandeza desproporcionais (ex.: coeficientes de $10^6$ misturados com $10^{-6}$).
- Mantenha coeficientes da matriz de cobertura $A_{ri} \in \{0, 1\}$ e custos normalizados em $[0, 1]$.

### 3. Configuração de Parâmetros de Solver (Gurobi)
Para artigos científicos e experimentos reprodutíveis, configure o ambiente do solver com as seguintes diretrizes:
- `MIPGap`: defina explicitamente como `0.0` para provar otimalidade estrita em pequenas/médias instâncias.
- `OutputFlag`: `0` para testes silenciosos automatizados (`unittest`), ou `1` quando for gerar o log detalhado de iterações do Simplex/Branch-and-Bound para o anexo do artigo.
- `TimeLimit`: defina um teto (ex: 300 segundos) quando testar instâncias escaladas.

### 4. Verificação de Infactibilidade (IIS - Irreducible Inconsistent Subsystem)
Caso o solver retorne status `INFEASIBLE`:
- Em `gurobipy`: invoque `model.computeIIS()` e exporte `model.write("infeasible.ilp")` para identificar quais restrições ou bounds conflitam diretamente.

### 5. Fallback Nativo Robusto
- Sempre mantenha um motor de resolução exato independente (como a enumeração implícita ordenada por subconjuntos $k = 1 \dots N$ com poda no primeiro nível factível) para permitir a execução e teste contínuo em ambientes onde o solver comercial não estiver licenciado ou instalado.
