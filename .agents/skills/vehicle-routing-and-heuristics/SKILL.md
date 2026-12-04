---
name: vehicle-routing-and-heuristics
description: Solve Traveling Salesperson Problems (TSP), Vehicle Routing Problems (VRP, CVRP, VRPTW), network flow problems, and implement metaheuristics (Genetic Algorithms, Simulated Annealing, Tabu Search) in Python using Google OR-Tools and NetworkX.
---

# Vehicle Routing, Logistics & Metaheuristics (Pesquisa Operacional)

This skill provides implementations for logistics optimization, routing, network flows, and metaheuristic algorithms.

---

## 1. Capacitated Vehicle Routing Problem (CVRP) with OR-Tools

```python
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

def solve_cvrp(distance_matrix, demands, vehicle_capacities, num_vehicles, depot=0):
    manager = pywrapcp.RoutingIndexManager(
        len(distance_matrix), num_vehicles, depot
    )
    routing = pywrapcp.RoutingModel(manager)

    # 1. Distance Callback
    def distance_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return int(distance_matrix[from_node][to_node])

    transit_callback_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)

    # 2. Demand / Capacity Dimension
    def demand_callback(from_index):
        from_node = manager.IndexToNode(from_index)
        return demands[from_node]

    demand_callback_index = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_callback_index,
        0,  # null capacity slack
        vehicle_capacities,  # vehicle maximum capacities
        True,  # start cumul to zero
        "Capacity"
    )

    # 3. Search Parameters
    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    )
    search_parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    search_parameters.time_limit.seconds = 10

    # 4. Solve
    solution = routing.SolveWithParameters(search_parameters)

    # 5. Extract Routes
    routes = []
    if solution:
        for vehicle_id in range(num_vehicles):
            index = routing.Start(vehicle_id)
            route = []
            while not routing.IsEnd(index):
                node = manager.IndexToNode(index)
                route.append(node)
                index = solution.Value(routing.NextVar(index))
            route.append(manager.IndexToNode(index))
            routes.append(route)
    return routes
```

---

## 2. Network Flows & Shortest Paths with NetworkX

```python
import networkx as nx

# Min-Cost Flow
G = nx.DiGraph()
G.add_node("S1", demand=-20)  # Supply
G.add_node("S2", demand=-30)  # Supply
G.add_node("T1", demand=25)   # Demand
G.add_node("T2", demand=25)   # Demand

# Edges: (u, v, capacity, weight/cost)
G.add_edge("S1", "T1", weight=3, capacity=15)
G.add_edge("S1", "T2", weight=6, capacity=10)
G.add_edge("S2", "T1", weight=2, capacity=20)
G.add_edge("S2", "T2", weight=5, capacity=20)

flow_cost, flow_dict = nx.network_simplex(G)
print(f"Total Minimum Cost: {flow_cost}")
print(f"Flow Distribution: {flow_dict}")
```

---

## 3. Simulated Annealing Template for Combinatorial Optimization

```python
import math
import random

def simulated_annealing(cost_fn, initial_state, neighbor_fn, T_start=1000.0, alpha=0.99, max_iter=5000):
    current = initial_state
    current_cost = cost_fn(current)
    best = current
    best_cost = current_cost
    T = T_start

    for i in range(max_iter):
        candidate = neighbor_fn(current)
        candidate_cost = cost_fn(candidate)
        delta = candidate_cost - current_cost

        # Acceptance criterion (Metropolis)
        if delta < 0 or random.random() < math.exp(-delta / max(T, 1e-8)):
            current = candidate
            current_cost = candidate_cost
            if current_cost < best_cost:
                best = current
                best_cost = current_cost

        T *= alpha
        if T < 1e-4:
            break

    return best, best_cost
```
