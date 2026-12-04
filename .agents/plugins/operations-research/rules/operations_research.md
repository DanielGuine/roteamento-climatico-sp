# Operations Research Modeling Guidelines & Standards

When formulating or coding Operations Research (Pesquisa Operacional) solutions:

1. **Structured Mathematical Formulation**:
   Always present the algebraic model formulation prior to implementation:
   - **Sets / Indices**: (e.g., $i \in I$ facilities, $j \in J$ customers)
   - **Parameters**: (e.g., $c_{ij}$ cost matrix, $d_j$ demand, $K_i$ capacity)
   - **Decision Variables**: (e.g., $x_{ij} \ge 0$, $y_i \in \{0, 1\}$)
   - **Objective Function**: ($\min \sum c_{ij} x_{ij} + \sum f_i y_i$)
   - **Constraints**: With clear physical / operational meaning

2. **Solver & Framework Selection**:
   - Use **PuLP** for standard LP/MILP (simplex, duals, shadow prices).
   - Use **Google OR-Tools CP-SAT** for combinatorial optimization, timetabling, sequencing, and job shop scheduling.
   - Use **Google OR-Tools Routing** (`pywrapcp`) for TSP, CVRP, and VRPTW.
   - Use **Pyomo** when models require modular decomposition or nonlinear equations (MINLP).
   - Use **SciPy** (`scipy.optimize.milp` / `linprog`) for lightweight script-level optimization.

3. **Formulation Robustness**:
   - Never use arbitrary large $M$ constants ($10^6, 10^9$). Calculate the tightest possible analytical upper bound to preserve numeric stability.
   - Always verify and report model solver status (`LpStatus` in PuLP, `CpSolverStatus` in OR-Tools) before querying variable values.
   - For multi-criteria problems, explicitly discuss Pareto optimality or Weighted Sum / $\epsilon$-constraint methods.
