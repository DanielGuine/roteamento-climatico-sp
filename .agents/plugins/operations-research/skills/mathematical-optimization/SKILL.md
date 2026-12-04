---
name: mathematical-optimization
description: Formulate and solve Linear Programming (LP), Mixed-Integer Linear Programming (MILP), and Nonlinear Programming (NLP) problems in Python using PuLP, Pyomo, Google OR-Tools, and SciPy. Use when the user asks to solve mathematical optimization problems, linear programming, simplex, duality, branch-and-bound, supply chain distribution, production planning, or integer programming.
---

# Mathematical Optimization & Linear Programming (Pesquisa Operacional)

This skill provides expert modeling patterns and workflows for formulating and solving mathematical optimization problems using the best Python tools.

---

## 1. Tool Selection Guide

| Problem Type | Recommended Library | Solver Engine | Key Strengths |
| :--- | :--- | :--- | :--- |
| **Standard LP / MILP** | `pulp` | CBC, HiGHS, GLPK | Pythonic, intuitive, minimal overhead, built-in CBC |
| **Complex Algebraic Modeling** | `pyomo` | HiGHS, CBC, IPOPT, SCIP | Full algebraic modeling, nonlinear (MINLP), modular |
| **Combinatorial & Scheduling** | `ortools.sat.python.cp_model` | CP-SAT (SAT solver) | Extremely fast for integer constraints, job-shop, timetabling |
| **Classic Math / Matrix LP** | `scipy.optimize` | HiGHS (`milp`, `linprog`) | No external dependencies, matrix-friendly |

---

## 2. PuLP Workflow (LP / MILP)

### Canonical Example: Blending & Production Allocation
```python
import pulp

# 1. Initialize Model
model = pulp.LpProblem("Production_Optimization", pulp.LpMaximize)

# 2. Decision Variables
x1 = pulp.LpVariable("Product_A", lowBound=0, cat=pulp.LpContinuous)
x2 = pulp.LpVariable("Product_B", lowBound=0, cat=pulp.LpContinuous)
y = pulp.LpVariable("Produce_B_Binary", cat=pulp.LpBinary)

# 3. Objective Function (Profit maximization)
model += 50 * x1 + 80 * x2, "Total_Profit"

# 4. Constraints
model += 2 * x1 + 4 * x2 <= 100, "Raw_Material_Limit"
model += 3 * x1 + 2 * x2 <= 90,  "Labor_Hours_Limit"
# Linking constraint (Big-M)
model += x2 <= 25 * y, "Product_B_Fixed_Charge_Link"

# 5. Solve
solver = pulp.PULP_CBC_CMD(msg=False)
status = model.solve(solver)

# 6. Report Results
print(f"Status: {pulp.LpStatus[status]}")
print(f"Objective Value: {pulp.value(model.objective):.2f}")
for var in model.variables():
    print(f"{var.name} = {var.varValue}")

# Sensitivity / Dual values (for continuous LP only)
for name, c in model.constraints.items():
    print(f"Constraint {name}: Slack = {c.slack}, Shadow Price (Dual) = {c.pi}")
```

---

## 3. Google OR-Tools CP-SAT (Combinatorial & Scheduling)

Ideal for Job Shop Scheduling, Nurse Scheduling, and Bin Packing.

```python
from ortools.sat.python import cp_model

model = cp_model.CpModel()

# Variables (Integer domain)
num_workers = 3
num_shifts = 3
shifts = {}
for w in range(num_workers):
    for s in range(num_shifts):
        shifts[(w, s)] = model.NewBoolVar(f"shift_w{w}_s{s}")

# Each shift must have exactly 1 worker
for s in range(num_shifts):
    model.AddExactlyOne(shifts[(w, s)] for w in range(num_workers))

# Each worker works at most 2 shifts
for w in range(num_workers):
    model.Add(sum(shifts[(w, s)] for s in range(num_shifts)) <= 2)

# Solve
solver = cp_model.CpSolver()
solver.parameters.max_time_in_seconds = 30.0
status = solver.Solve(model)

if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    print(f"Solution found with status: {solver.StatusName(status)}")
    for (w, s), var in shifts.items():
        if solver.Value(var) == 1:
            print(f"Worker {w} assigned to shift {s}")
```

---

## 4. Pyomo Workflow (Algebraic Modeling)

```python
import pyomo.environ as pyo

model = pyo.ConcreteModel()

# Sets & Parameters
model.I = pyo.Set(initialize=['A', 'B'])
cost = {'A': 40, 'B': 60}
capacity = {'A': 50, 'B': 40}

# Variables
model.x = pyo.Var(model.I, domain=pyo.NonNegativeReals)

# Objective
model.cost = pyo.Objective(
    expr=sum(cost[i] * model.x[i] for i in model.I),
    sense=pyo.minimize
)

# Constraints
model.demand = pyo.Constraint(expr=sum(model.x[i] for i in model.I) >= 60)
def cap_rule(m, i):
    return m.x[i] <= capacity[i]
model.cap = pyo.Constraint(model.I, rule=cap_rule)

# Solve with HiGHS or CBC
solver = pyo.SolverFactory('appsi_highs')
if not solver.available():
    solver = pyo.SolverFactory('glpk')
results = solver.solve(model, tee=False)

model.x.display()
```

---

## 5. Best Modeling Practices
1. **Always declare clear indexing sets**: Define sets $I$ (sources) and $J$ (destinations) instead of hardcoding loops.
2. **Tighten Big-M**: Never use arbitrary huge values like $M = 10^9$; compute the exact mathematical upper bound of the constraint to avoid numerical instability and weak LP relaxations.
3. **Check Solution Status**: Always check for `OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, or `UNBOUNDED` before accessing variable values.
