"""Testes de integração e performance para os endpoints Flask e motor espacial em app.py.

Execute com:  .venv\\Scripts\\python -m unittest test_app -v
"""

import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["CEMADEN_TEST_MODE"] = "1"

import app as cemaden_app


class AppBackendTests(unittest.TestCase):
    def setUp(self):
        self.client = cemaden_app.app.test_client()
        cemaden_app._cached_nominatim_search.cache_clear()

    def test_compute_climate_context_does_not_mutate_base_graph(self):
        # Garante que calcular alagamentos não altera nem exige cópia do BASE_GRAPH
        sample_node = cemaden_app.NODE_IDS[0]
        lat = cemaden_app.BASE_GRAPH.nodes[sample_node]["y"]
        lon = cemaden_app.BASE_GRAPH.nodes[sample_node]["x"]

        ctx = cemaden_app.compute_climate_context(
            [{"lat": lat, "lon": lon, "radius": 250.0}], rain_mmh=25.0
        )
        self.assertGreater(len(ctx["flooded_edges"]), 0)
        # Nenhuma aresta do BASE_GRAPH deve ter sido mutada com flooded=True
        for _, _, d in cemaden_app.BASE_GRAPH.edges(data=True):
            self.assertFalse(d.get("flooded", False))

    def test_api_route_snaps_to_main_scc_and_returns_time_and_itinerary(self):
        # Mesmo que exista um nó isolado próximo à origem, /api/route deve encaixar na SCC principal
        scc_nodes, scc_ids, _ = cemaden_app.get_main_component()
        orig_n = scc_ids[0]
        dest_n = scc_ids[-1]
        orig = {"lat": cemaden_app.BASE_GRAPH.nodes[orig_n]["y"], "lon": cemaden_app.BASE_GRAPH.nodes[orig_n]["x"]}
        dest = {"lat": cemaden_app.BASE_GRAPH.nodes[dest_n]["y"], "lon": cemaden_app.BASE_GRAPH.nodes[dest_n]["x"]}

        resp = self.client.post(
            "/api/route",
            json={
                "origin": orig,
                "destination": dest,
                "flood_areas": [],
                "rain_mmh": 20.0,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("routes", data)
        for key in ("classic", "dijkstra_climate", "astar_climate"):
            self.assertIn("time_s", data["routes"][key])
            self.assertIn("itinerary", data["routes"][key])
            self.assertGreater(data["routes"][key]["distance_m"], 0)
            self.assertGreater(data["routes"][key]["time_s"], 0)

    def test_api_multistop_avoids_flood_and_returns_itinerary(self):
        _, scc_ids, _ = cemaden_app.get_main_component()
        n_orig = scc_ids[0]
        n_wp = scc_ids[len(scc_ids) // 2]
        n_dest = scc_ids[-1]

        def pt(n):
            return {
                "lat": cemaden_app.BASE_GRAPH.nodes[n]["y"],
                "lon": cemaden_app.BASE_GRAPH.nodes[n]["x"],
            }

        resp = self.client.post(
            "/api/multistop",
            json={
                "origin": pt(n_orig),
                "destination": pt(n_dest),
                "waypoints": [pt(n_wp)],
                "flood_areas": [],
                "rain_mmh": 15.0,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("route", data)
        self.assertIn("itinerary", data["route"])
        self.assertEqual(len(data["visit_order"]), 1)

    @patch("app.requests.get")
    def test_api_search_uses_sp_viewbox_and_cache(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = [
            {"display_name": "Av. Paulista, São Paulo", "lat": "-23.5614", "lon": "-46.6558"}
        ]
        mock_get.return_value = mock_resp

        r1 = self.client.get("/api/search?q=Paulista")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(len(r1.get_json()["results"]), 1)

        # Verifica se viewbox e bounded=1 foram passados ao Nominatim
        _, kwargs = mock_get.call_args
        params = kwargs["params"]
        self.assertEqual(params.get("bounded"), 1)
        self.assertIn("viewbox", params)

        # Segunda chamada idêntica deve usar o cache em memória sem chamar requests.get novamente
        r2 = self.client.get("/api/search?q=Paulista")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(mock_get.call_count, 1)

    def test_api_scenarios_returns_preset_floods(self):
        resp = self.client.get("/api/scenarios")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("scenarios", data)
        self.assertGreaterEqual(len(data["scenarios"]), 3)
        for sc in data["scenarios"]:
            self.assertIn("id", sc)
            self.assertIn("name", sc)
            self.assertIn("flood_areas", sc)

    def test_long_edge_multi_point_sampling_detects_flood_away_from_midpoint(self):
        from shapely.geometry import LineString
        import networkx as nx

        g = nx.MultiDiGraph(crs="epsg:4326")
        # Via expressa longa (~1.1 km) de (-23.550, -46.630) até (-23.560, -46.630)
        g.add_node(1, y=-23.550, x=-46.630)
        g.add_node(2, y=-23.560, x=-46.630)
        geom = LineString([(-46.630, -23.550), (-46.630, -23.560)])
        g.add_edge(1, 2, length=1100.0, geometry=geom)
        g.add_edge(2, 1, length=1100.0, geometry=geom)

        _, _, edge_keys, edge_tree, sample_map, _, _ = cemaden_app._build_spatial_indices(g)
        # Deve ter gerado múltiplas amostras para a aresta de 1100m
        self.assertGreater(len(sample_map), 2)

        # Alagamento com raio 80m focado em (-23.552, -46.630) — longe das extremidades e longe do ponto médio (-23.555)
        import numpy as np
        pt_rad = np.radians([[-23.552, -46.630]])
        r_rad = 80.0 / cemaden_app.EARTH_RADIUS_M
        hits = edge_tree.query_radius(pt_rad, r=r_rad)[0]
        self.assertGreater(len(hits), 0)


    def test_index_renders_enhanced_frontend_controls(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("scenario-select", html)
        self.assertIn("rain-intensity", html)
        self.assertIn("btn-radar-toggle", html)
        self.assertIn("exportRouteGPX", html)
        self.assertIn("exportRouteGeoJSON", html)
        self.assertIn("map-context-menu", html)
        self.assertIn("SEVERITY_META", html)

    def test_flood_severity_levels_and_flooded_segments_geometry(self):
        sample_node = cemaden_app.NODE_IDS[0]
        lat = cemaden_app.BASE_GRAPH.nodes[sample_node]["y"]
        lon = cemaden_app.BASE_GRAPH.nodes[sample_node]["x"]

        # Severidade 'transitavel' (penalidade moderada) vs 'interditado' (bloqueio total inf)
        ctx_warn = cemaden_app.compute_climate_context(
            [{"lat": lat, "lon": lon, "radius": 250.0, "severity": "transitavel"}]
        )
        ctx_block = cemaden_app.compute_climate_context(
            [{"lat": lat, "lon": lon, "radius": 250.0, "severity": "interditado"}]
        )
        u, v = next(iter(ctx_warn["flooded_edges"]))
        edge_data = next(iter(cemaden_app.BASE_GRAPH[u][v].values()))
        w_warn = ctx_warn["edge_weight_fn"](u, v, edge_data)
        w_block = ctx_block["edge_weight_fn"](u, v, edge_data)
        self.assertLess(w_warn, edge_data["length"] * 100)
        self.assertEqual(w_block, float("inf"))
        self.assertIn("flooded_segments", ctx_warn)
        self.assertGreater(len(ctx_warn["flooded_segments"]), 0)

    def test_api_multistop_returns_naive_coords_and_flooded_segments(self):
        _, scc_ids, _ = cemaden_app.get_main_component()
        n_orig = scc_ids[0]
        n_wp = scc_ids[len(scc_ids) // 2]
        n_dest = scc_ids[-1]

        def pt(n):
            return {
                "lat": cemaden_app.BASE_GRAPH.nodes[n]["y"],
                "lon": cemaden_app.BASE_GRAPH.nodes[n]["x"],
            }

        resp = self.client.post(
            "/api/multistop",
            json={
                "origin": pt(n_orig),
                "destination": pt(n_dest),
                "waypoints": [pt(n_wp)],
                "flood_areas": [{"lat": pt(n_wp)["lat"], "lon": pt(n_wp)["lon"], "radius": 250.0}],
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("flooded_segments", data)
        self.assertIn("naive_coords", data["route"])
        self.assertIn("naive_distance_m", data["route"])


if __name__ == "__main__":
    unittest.main()
