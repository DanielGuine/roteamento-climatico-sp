---
name: discrete-event-simulation
description: Model and simulate dynamic stochastic systems, queueing processes (M/M/1, M/M/c), inventory policies, and discrete-event workflows in Python using SimPy. Use when the user asks for simulation, queue analysis, SimPy modeling, bottleneck diagnosis, or Monte Carlo simulation.
---

# Discrete-Event Simulation & Queuing (Pesquisa Operacional)

This skill provides templates and analysis methodologies for discrete-event systems and queuing models using `simpy`.

---

## 1. M/M/c Queuing System Simulation with SimPy

```python
import simpy
import random
import numpy as np

def customer(env, name, server, arrival_time, wait_times, service_times, mu):
    # Customer arrival
    yield env.timeout(arrival_time)
    arrive = env.now

    with server.request() as req:
        yield req
        wait = env.now - arrive
        wait_times.append(wait)

        # Service duration (Exponential distribution)
        service_dur = random.expovariate(mu)
        service_times.append(service_dur)
        yield env.timeout(service_dur)

def run_simulation(c=2, lam=4.0, mu=3.0, sim_time=1000):
    """
    c: Number of parallel servers
    lam: Arrival rate (customers per time unit)
    mu: Service rate per server
    """
    env = simpy.Environment()
    server = simpy.Resource(env, capacity=c)
    wait_times = []
    service_times = []

    def customer_generator(env):
        i = 0
        while True:
            inter_arrival = random.expovariate(lam)
            env.process(customer(env, f"Cust_{i}", server, inter_arrival, wait_times, service_times, mu))
            yield env.timeout(inter_arrival)
            i += 1

    env.process(customer_generator(env))
    env.run(until=sim_time)

    avg_wait = np.mean(wait_times)
    p95_wait = np.percentile(wait_times, 95)
    utilization = (lam / (c * mu))

    print(f"Simulation Finished:")
    print(f"- Total Customers Served: {len(wait_times)}")
    print(f"- Theoretical Utilization (rho): {utilization:.2%}")
    print(f"- Average Waiting Time: {avg_wait:.3f}")
    print(f"- 95th Percentile Waiting Time: {p95_wait:.3f}")

    return wait_times
```

---

## 2. Inventory Policy Simulation (s, S)

```python
import simpy
import random

def inventory_simulation(env, s, S, lead_time=2, review_period=1):
    inventory = S
    backlog = 0
    total_cost = 0

    while True:
        yield env.timeout(review_period)
        # Daily demand (Poisson)
        demand = random.poisson(10)
        if inventory >= demand:
            inventory -= demand
        else:
            backlog += (demand - inventory)
            inventory = 0

        # Review & Order
        if inventory + backlog <= s:
            order_qty = S - (inventory + backlog)
            # Delivery after lead time
            env.process(delivery(env, order_qty, lead_time, inventory))
```
