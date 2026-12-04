---
name: sbpo-latex-formatter
description: Formats, structures, and converts research papers and mathematical models into standard LaTeX templates compliant with SBPO (Simpósio Brasileiro de Pesquisa Operacional) and SOBRAPO formatting guidelines.
---

# SBPO LaTeX Formatter

Esta skill orienta o agente na geração, conversão e estruturação de artigos científicos no formato padrão **LaTeX do SBPO** (SOBRAPO - Sociedade Brasileira de Pesquisa Operacional).

## Diretrizes de Formatação SBPO / SOBRAPO

Ao formatar textos, modelos matemáticos ou artigos completos para o SBPO, siga rigorosamente as seguintes normas:

### 1. Preâmbulo e Configuração de Página
```latex
\documentclass[12pt,a4paper]{article}
\usepackage[utf8]{inputenc}
\usepackage[brazil]{babel}
\usepackage{amsmath,amssymb,amsfonts}
\usepackage{graphicx}
\usepackage{booktabs}
\usepackage{geometry}
\geometry{top=3cm, bottom=2cm, left=3cm, right=2cm}
\usepackage{caption}
\usepackage{subcaption}
\usepackage{hyperref}
\usepackage{microtype}
```

### 2. Estrutura Padrão de Cabeçalho
- Título conciso em maiúsculas/minúsculas.
- Nomes dos autores centralizados, com filiação institucional e endereço de e-mail em notas de rodapé ou abaixo dos nomes.
- **Resumo e Palavras-Chave (Português):** Entre 100 e 200 palavras. De 3 a 5 palavras-chave separadas por ponto e vírgula.
- **Abstract and Keywords (Inglês):** Versão fiel em inglês técnico.

### 3. Modelos Matemáticos e Fórmulas
- Utilize ambientes numerados alinhados (`\begin{align} ... \end{align}`).
- Variáveis em itálico matemático ($x_i, d_{ri}$), constantes e funções padrão em romano ($\operatorname{atan2}, \min, \max$).
- Alinhe as restrições com a cláusula `\text{sujeito a:}` ou `\text{s.a.}`.

Exemplo padrão:
```latex
\begin{align}
\min \quad & Z = \sum_{i \in I} \big(1 - \varepsilon \cdot IS_i\big) x_i \label{eq:obj} \\
\text{s.a.} \quad & \sum_{i \in I} A_{ri} x_i \ge 1, \quad \forall r \in R \label{eq:cobertura} \\
& x_h = 1, \quad \forall h \in I_{\text{hotspot}} \label{eq:hotspot} \\
& x_i \in \{0, 1\}, \quad \forall i \in I \label{eq:binario}
\end{align}
```

### 4. Tabelas Científicas (Padrão Booktabs)
- **Regra obrigatória:** NUNCA utilize linhas verticais (`|`).
- Use `\toprule`, `\midrule` e `\bottomrule`.
- Centralize colunas numéricas ou alinhe pela vírgula.

### 5. Figuras e Painéis
- Sempre inclua legendas descritivas (`\caption{...}`) e rótulos (`\label{fig:...}`).
- Para painéis 2x2 com imagens locais (ex.: `painel_otimizacao_13_estacoes_cetesb.png`), use largura relativa `\textwidth`:
```latex
\begin{figure}[htbp]
\centering
\includegraphics[width=0.95\textwidth]{painel_otimizacao_13_estacoes_cetesb.png}
\caption{Painel Científico Comparativo da Otimização MILP nas 13 Estações da CETESB.}
\label{fig:painel_otimizacao}
\end{figure}
```

### 6. Citações e Referências BibTeX
- Formate a bibliografia no padrão ABNT/SOBRAPO, com referências completas (Autores, Título, Periódico/Evento, Volume, Páginas, Ano, DOI).
