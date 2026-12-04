"""Testes do roteamento de múltiplas paradas (grafo sintético, sem OSM).

Execute com:  python -m unittest test_multistop -v
"""

import itertools
import math
import unittest

import networkx as nx

import multistop as ms

STEP_M = 100.0
FLOOD_PENALTY = 1000


def make_grid(n=4, flooded_nodes=()):
    """Grade n×n bidirecional; ruas tocando ``flooded_nodes`` ficam alagadas."""
    g = nx.MultiDiGraph()
    for r in range(n):
        for c in range(n):
            # ~100 m por célula (1e-3 grau de latitude ≈ 111 m).
            g.add_node((r, c), y=-23.5 + r * 0.0009, x=-46.6 + c * 0.0009)
    for r in range(n):
        for c in range(n):
            for dr, dc in ((0, 1), (1, 0)):
                u, v = (r, c), (r + dr, c + dc)
                if v[0] < n and v[1] < n:
                    flooded = u in flooded_nodes or v in flooded_nodes
                    w = STEP_M * (FLOOD_PENALTY if flooded else 1)
                    for a, b in ((u, v), (v, u)):
                        g.add_edge(a, b, length=STEP_M, flooded=flooded, climate_weight=w)
    return g


class CostMatrixTests(unittest.TestCase):
    def test_costs_paths_and_cache(self):
        g = make_grid()
        pts = {"origem": (0, 0), "destino": (3, 3), "w1": (0, 3)}
        costs, paths = ms.build_cost_matrix(g, pts, "length")
        self.assertEqual(costs["origem"]["destino"], 600)
        self.assertEqual(costs["origem"]["w1"], 300)
        self.assertEqual(paths[("origem", "w1")][0], (0, 0))
        self.assertEqual(paths[("origem", "w1")][-1], (0, 3))

    def test_flooded_node_is_avoided(self):
        g = make_grid(flooded_nodes={(1, 1)})
        costs, paths = ms.build_cost_matrix(
            g, {"a": (0, 0), "b": (2, 2)}, "climate_weight"
        )
        self.assertNotIn((1, 1), paths[("a", "b")])
        self.assertEqual(costs["a"]["b"], 400)  # 4 trechos livres


class SolverTests(unittest.TestCase):
    def test_exact_matches_brute_force(self):
        g = make_grid()
        wps = [(0, 3), (3, 0), (2, 1), (1, 2)]
        res = ms.solve_multi_stop_route(
            g, (0, 0), (3, 3), wps, weight_attr="length"
        )
        pts = {"origem": (0, 0), "destino": (3, 3), **{f"w{i+1}": n for i, n in enumerate(wps)}}
        costs, _ = ms.build_cost_matrix(g, pts, "length")
        best = min(
            ms._order_cost(costs, "origem", "destino", p)
            for p in itertools.permutations([f"w{i+1}" for i in range(4)])
        )
        self.assertAlmostEqual(res.total_cost, best)
        self.assertEqual(res.method, "exact")
        self.assertEqual(res.node_path[0], (0, 0))
        self.assertEqual(res.node_path[-1], (3, 3))

    def test_path_is_continuous_and_visits_all(self):
        g = make_grid()
        wps = [(0, 3), (3, 0), (2, 1)]
        res = ms.solve_multi_stop_route(g, (0, 0), (3, 3), wps, weight_attr="length")
        for u, v in zip(res.node_path, res.node_path[1:]):
            self.assertTrue(g.has_edge(u, v))
        for w in wps:
            self.assertIn(w, res.node_path)
        self.assertEqual(len(res.visit_order), 3)

    def test_heuristic_fallback(self):
        g = make_grid(5)
        wps = [(0, 4), (4, 0), (2, 2), (1, 3), (3, 1), (0, 2), (2, 0), (4, 2), (2, 4), (1, 1), (3, 3)]
        res = ms.solve_multi_stop_route(g, (0, 0), (4, 4), wps, weight_attr="length")
        self.assertEqual(res.method, "heuristic")
        self.assertEqual(sorted(res.visit_order), sorted(f"w{i+1}" for i in range(11)))
        for w in wps:
            self.assertIn(w, res.node_path)

    def test_no_waypoints(self):
        g = make_grid()
        res = ms.solve_multi_stop_route(g, (0, 0), (3, 3), [], weight_attr="length")
        self.assertEqual(res.total_distance_m, 600)
        self.assertAlmostEqual(res.total_time_s, 600 / (30 / 3.6))

    def test_flood_metadata_and_avoided(self):
        # (1,1) alagado: o caminho curto por ele atravessaria vias alagadas.
        g = make_grid(flooded_nodes={(1, 1)})
        res = ms.solve_multi_stop_route(
            g, (0, 0), (2, 2), [], weight_attr="climate_weight", compute_avoided=True
        )
        self.assertEqual(res.flooded_crossed, 0)
        self.assertGreaterEqual(res.flooded_avoided, 0)
        self.assertEqual(res.total_distance_m, 400)

    def test_unreachable_waypoint_reports_label(self):
        g = make_grid()
        g.add_edge("ilha", "ilha2", length=10, flooded=False, climate_weight=10)
        g.add_edge("ilha2", "ilha", length=10, flooded=False, climate_weight=10)
        g.add_node("ilha", y=-23.4, x=-46.5)
        g.add_node("ilha2", y=-23.4, x=-46.5)
        with self.assertRaises(ms.StopOutsideNetworkError) as ctx:
            ms.solve_multi_stop_route(
                g, (0, 0), (3, 3), [(0, 3), "ilha"],
                weight_attr="length", waypoint_labels=["Padaria", "Ilha"],
            )
        self.assertEqual(ctx.exception.labels, ["Ilha"])

        res = ms.solve_multi_stop_route(
            g, (0, 0), (3, 3), [(0, 3), "ilha"],
            weight_attr="length", waypoint_labels=["Padaria", "Ilha"],
            skip_unreachable=True,
        )
        self.assertEqual(res.skipped_stops, ["Ilha"])
        self.assertEqual(res.visit_order, ["Padaria"])
        self.assertTrue(res.warnings)

    def test_one_way_dead_end_is_unreachable(self):
        g = make_grid()
        # Remove todas as saídas de um nó: dá para entrar, mas não sair.
        for v in list(g.successors((3, 0))):
            g.remove_edge((3, 0), v)
        scc = ms.largest_scc_nodes(g)
        self.assertNotIn((3, 0), scc)
        with self.assertRaises(ms.StopOutsideNetworkError):
            ms.solve_multi_stop_route(g, (0, 0), (3, 3), [(3, 0)], weight_attr="length")

    def test_infinite_weight_is_unreachable(self):
        g = make_grid()
        for u, v, d in g.edges((0, 3), data=True):
            d["climate_weight"] = math.inf
        for u, v, d in g.in_edges((0, 3), data=True):
            d["climate_weight"] = math.inf
        with self.assertRaises(ms.UnreachableStopError) as ctx:
            ms.solve_multi_stop_route(
                g, (0, 0), (3, 3), [(0, 3)], weight_attr="climate_weight"
            )
        self.assertEqual(ctx.exception.labels, ["w1"])

    def test_invalid_labels(self):
        g = make_grid()
        with self.assertRaises(ValueError):
            ms.solve_multi_stop_route(
                g, (0, 0), (3, 3), [(0, 3)], waypoint_labels=["origem"]
            )

    def test_callable_weight_and_flooded_edges_set_without_graph_mutation(self):
        # Grafo limpo sem atributo 'flooded' marcado nas arestas
        g = make_grid(flooded_nodes=())
        flooded_edges = {((0, 1), (1, 1)), ((1, 1), (0, 1)), ((1, 0), (1, 1)), ((1, 1), (1, 0))}

        def dynamic_weight(u, v, d):
            base = float(d.get("length", 100.0))
            return base * FLOOD_PENALTY if (u, v) in flooded_edges else base

        res = ms.solve_multi_stop_route(
            g,
            (0, 0),
            (2, 2),
            [],
            weight_attr=dynamic_weight,
            flooded_edges=flooded_edges,
            compute_avoided=True,
        )
        self.assertNotIn((1, 1), res.node_path)
        self.assertEqual(res.flooded_crossed, 0)
        self.assertEqual(res.total_distance_m, 400)

    def test_road_speed_estimation_and_rain_degradation(self):
        # Via com maxspeed explícito
        s_max = ms.estimate_edge_speed_kmh({"maxspeed": "60"}, default_speed_kmh=30.0)
        self.assertGreater(s_max, 30.0)
        # Via com highway tag
        s_hw = ms.estimate_edge_speed_kmh({"highway": "motorway"}, default_speed_kmh=30.0)
        self.assertGreater(s_hw, 50.0)
        # Chuva forte reduz a velocidade
        s_rain = ms.estimate_edge_speed_kmh(
            {"highway": "motorway"}, default_speed_kmh=30.0, rain_mmh=50.0
        )
        self.assertLess(s_rain, s_hw)

    def test_cheapest_insertion_produces_valid_tour(self):
        g = make_grid(5)
        pts = {
            "origem": (0, 0),
            "destino": (4, 4),
            "w1": (0, 4),
            "w2": (4, 0),
            "w3": (2, 2),
            "w4": (1, 3),
        }
        costs, _ = ms.build_cost_matrix(g, pts, "length")
        order = ms._cheapest_insertion(costs, "origem", "destino", ["w1", "w2", "w3", "w4"])
        self.assertEqual(sorted(order), ["w1", "w2", "w3", "w4"])

    def test_extract_itinerary_consolidates_consecutive_streets(self):
        g = nx.MultiDiGraph()
        g.add_edge(1, 2, length=120.0, name="Av. Paulista", highway="primary")
        g.add_edge(2, 3, length=180.0, name="Av. Paulista", highway="primary")
        g.add_edge(3, 4, length=90.0, name="Rua da Consolação", highway="secondary")
        steps = ms.extract_itinerary(g, [1, 2, 3, 4])
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["street"], "Av. Paulista")
        self.assertAlmostEqual(steps[0]["distance_m"], 300.0)
        self.assertEqual(steps[1]["street"], "Rua da Consolação")
        self.assertAlmostEqual(steps[1]["distance_m"], 90.0)

    def test_multistop_returns_naive_baseline_comparison(self):
        g = make_grid(flooded_nodes={(1, 1)})
        res = ms.solve_multi_stop_route(
            g, (0, 0), (2, 2), [(0, 2)], weight_attr="climate_weight", compute_avoided=True
        )
        self.assertTrue(hasattr(res, "naive_node_path"))
        self.assertGreater(len(res.naive_node_path), 0)
        self.assertGreater(res.naive_distance_m, 0)


if __name__ == "__main__":
    unittest.main()
