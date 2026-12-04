"""
Roteamento de múltiplas paradas (TSP) sobre a malha viária com pesos climáticos.

Dado uma origem, um destino e uma lista de paradas intermediárias (waypoints),
encontra a ordem de visitação que minimiza o custo total, onde o custo de cada
trecho é o caminho mínimo (A*) sobre o atributo de peso informado — no app,
``climate_weight``, que penaliza fortemente as ruas alagadas. Assim, cada trecho
já desvia ativamente das vias alagadas e a ordem das paradas é escolhida levando
esses desvios em conta.

Este módulo é independente de Flask/OSMnx: trabalha com qualquer grafo NetworkX
(``DiGraph`` ou ``MultiDiGraph``). Se os nós tiverem os atributos ``x`` (lon) e
``y`` (lat), o A* usa a distância de círculo máximo como heurística.

Funções principais:
    * :func:`largest_scc_nodes`      - nós da maior componente fortemente conexa.
    * :func:`build_cost_matrix`      - matriz de custos par-a-par + cache de caminhos.
    * :func:`solve_multi_stop_route` - ordem ótima, rota concatenada e metadados.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import (
    Any,
    Callable,
    Dict,
    Hashable,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)

import networkx as nx

Node = Hashable
CostMatrix = Dict[str, Dict[str, float]]
PathCache = Dict[Tuple[str, str], List[Node]]
Heuristic = Callable[[Node, Node], float]
WeightFunc = Callable[[Node, Node, Mapping[str, Any]], float]
WeightSpec = Union[str, WeightFunc]

#: Velocidades urbanas médias estimadas por hierarquia viária OSM (km/h).
HIGHWAY_SPEED_KMH: Dict[str, float] = {
    "motorway": 70.0,
    "motorway_link": 45.0,
    "trunk": 55.0,
    "trunk_link": 40.0,
    "primary": 42.0,
    "primary_link": 35.0,
    "secondary": 36.0,
    "secondary_link": 30.0,
    "tertiary": 30.0,
    "tertiary_link": 25.0,
    "residential": 24.0,
    "living_street": 15.0,
    "unclassified": 28.0,
}
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")

#: Chaves reservadas em ``points_dict`` para origem e destino.
ORIGIN_KEY = "origem"
DESTINATION_KEY = "destino"

#: Até este número de paradas a solução é exata (programação dinâmica).
EXACT_LIMIT = 10

EARTH_RADIUS_M = 6371000.0


# --------------------------------------------------------------------------- #
# Exceções
# --------------------------------------------------------------------------- #
class MultiStopRoutingError(Exception):
    """Erro base do roteamento de múltiplas paradas."""

    def __init__(self, message: str, labels: Optional[Sequence[str]] = None) -> None:
        super().__init__(message)
        self.labels: List[str] = list(labels or [])


class StopOutsideNetworkError(MultiStopRoutingError):
    """Ponto ausente do grafo ou fora da maior componente fortemente conexa."""


class UnreachableStopError(MultiStopRoutingError):
    """Parada que não pode ser alcançada (ou da qual não se chega ao destino)."""


class NoFeasibleOrderError(MultiStopRoutingError):
    """Não existe nenhuma ordem de visitação viável entre as paradas."""


# --------------------------------------------------------------------------- #
# Resultados
# --------------------------------------------------------------------------- #
@dataclass
class RouteLeg:
    """Um trecho da rota (parada ``from_label`` -> parada ``to_label``)."""

    from_label: str
    to_label: str
    path: List[Node]
    cost: float
    distance_m: float
    time_s: float
    flooded_crossed: int  #: ruas alagadas que o trecho ainda atravessa.
    flooded_avoided: int  #: ruas alagadas que o caminho mais curto evitaria cruzar.


@dataclass
class MultiStopResult:
    """Resultado consolidado de :func:`solve_multi_stop_route`."""

    stop_sequence: List[str]  #: origem, paradas na ordem ótima, destino.
    visit_order: List[str]  #: apenas as paradas intermediárias, na ordem ótima.
    node_path: List[Node]  #: rota completa (sem nós duplicados nas junções).
    legs: List[RouteLeg]
    total_cost: float
    total_distance_m: float
    total_time_s: float
    flooded_crossed: int
    flooded_avoided: int
    method: str  #: ``"exact"`` ou ``"heuristic"``.
    skipped_stops: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    naive_node_path: List[Node] = field(default_factory=list)
    naive_distance_m: float = 0.0

    @property
    def total_distance_km(self) -> float:
        """Distância total em quilômetros."""
        return self.total_distance_m / 1000.0


# --------------------------------------------------------------------------- #
# Utilidades de grafo
# --------------------------------------------------------------------------- #
def largest_scc_nodes(graph: nx.Graph) -> Set[Node]:
    """Devolve o conjunto de nós da maior componente fortemente conexa.

    Em grafos não direcionados, equivale à maior componente conexa. É um
    cálculo caro em malhas grandes: calcule uma vez e reutilize via o parâmetro
    ``scc_nodes`` de :func:`solve_multi_stop_route`.
    """
    if graph.number_of_nodes() == 0:
        return set()
    if graph.is_directed():
        components: Iterable[Set[Node]] = nx.strongly_connected_components(graph)
    else:
        components = nx.connected_components(graph)
    return set(max(components, key=len))


def _haversine_heuristic(graph: nx.Graph) -> Optional[Heuristic]:
    """Heurística de círculo máximo (metros) ou ``None`` se faltarem coordenadas."""
    nodes = graph.nodes

    def has_coords(n: Node) -> bool:
        return "x" in nodes[n] and "y" in nodes[n]

    try:
        sample = next(iter(nodes))
    except StopIteration:
        return None
    if not has_coords(sample):
        return None

    def heuristic(u: Node, v: Node) -> float:
        lat1, lon1 = math.radians(nodes[u]["y"]), math.radians(nodes[u]["x"])
        lat2, lon2 = math.radians(nodes[v]["y"]), math.radians(nodes[v]["x"])
        a = (
            math.sin((lat2 - lat1) / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
        )
        return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))

    return heuristic


def _eval_weight(
    u: Node, v: Node, data: Mapping[str, Any], weight_spec: WeightSpec
) -> float:
    """Avalia o peso de uma aresta por nome de atributo ou função."""
    if callable(weight_spec):
        return float(weight_spec(u, v, data))
    return float(data.get(weight_spec, 1.0))


def _edge_data(
    graph: nx.Graph, u: Node, v: Node, weight_attr: WeightSpec
) -> Mapping[str, Any]:
    """Atributos da aresta u->v; em multigrafos, a de menor peso (como o NetworkX)."""
    if graph.is_multigraph():
        return min(
            graph[u][v].values(),
            key=lambda d: _eval_weight(u, v, d, weight_attr),
        )
    return graph[u][v]


def _nx_weight_arg(graph: nx.Graph, weight_attr: WeightSpec) -> Any:
    """Adapta ``weight_attr`` para a assinatura esperada por ``nx.astar_path``."""
    if isinstance(weight_attr, str):
        return weight_attr
    if graph.is_multigraph():
        return lambda u, v, edge_dict: min(
            weight_attr(u, v, d) for d in edge_dict.values()
        )
    return weight_attr


def estimate_edge_speed_kmh(
    edge_data: Mapping[str, Any],
    default_speed_kmh: float = 30.0,
    rain_mmh: float = 0.0,
) -> float:
    """Estima a velocidade operacional da via (km/h) considerando tipo/maxspeed e chuva."""
    base = float(default_speed_kmh)
    raw_max = edge_data.get("maxspeed")
    parsed_max: Optional[float] = None
    if raw_max is not None and str(raw_max).strip().lower() not in ("", "nan", "none"):
        m = _NUM_RE.search(str(raw_max))
        if m:
            val = float(m.group(1))
            if 5.0 <= val <= 130.0:
                # Fator de fluxo urbano (~75% da velocidade máxima regulamentada)
                parsed_max = max(12.0, min(90.0, val * 0.75))

    if parsed_max is not None:
        base = parsed_max
    else:
        hw = edge_data.get("highway")
        if isinstance(hw, (list, tuple)) and hw:
            hw = hw[0]
        if hw and str(hw) in HIGHWAY_SPEED_KMH:
            base = HIGHWAY_SPEED_KMH[str(hw)]

    if rain_mmh > 0:
        # Redução progressiva de velocidade em pista molhada (até 40% sob chuva intensa)
        wet_factor = max(0.60, 1.0 - 0.006 * float(rain_mmh))
        base *= wet_factor

    return max(5.0, base)


def extract_itinerary(
    graph: nx.Graph,
    path: Sequence[Node],
    weight_attr: WeightSpec = "length",
    length_attr: str = "length",
) -> List[Dict[str, Any]]:
    """Consolida os nomes das vias consecutivas ao longo de ``path``."""
    steps: List[Dict[str, Any]] = []
    for u, v in zip(path, path[1:]):
        data = _edge_data(graph, u, v, weight_attr)
        raw_name = data.get("name") or data.get("ref")
        if isinstance(raw_name, (list, tuple)):
            raw_name = raw_name[0] if raw_name else None
        name_str = str(raw_name).strip() if raw_name is not None else ""
        if not name_str or name_str.lower() in ("nan", "none"):
            name_str = "Via sem nome"
        dist = float(data.get(length_attr, 0.0))
        if steps and steps[-1]["street"] == name_str:
            steps[-1]["distance_m"] += dist
            steps[-1]["segments"] += 1
        else:
            steps.append({"street": name_str, "distance_m": dist, "segments": 1})
    return steps


def _shortest_path(
    graph: nx.Graph,
    source: Node,
    target: Node,
    weight_attr: WeightSpec,
    heuristic: Optional[Heuristic],
) -> Tuple[float, Optional[List[Node]]]:
    """A* entre dois nós. Devolve ``(custo, caminho)`` ou ``(inf, None)``.

    Equivale a ``nx.astar_path_length`` + ``nx.astar_path``, mas executa o A* uma
    única vez e soma o custo pelo próprio caminho encontrado.
    """
    if source == target:
        return 0.0, [source]
    nx_w = _nx_weight_arg(graph, weight_attr)
    try:
        path = nx.astar_path(
            graph, source, target, heuristic=heuristic, weight=nx_w
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return math.inf, None
    cost = sum(
        _eval_weight(u, v, _edge_data(graph, u, v, weight_attr), weight_attr)
        for u, v in zip(path, path[1:])
    )
    if not math.isfinite(cost):  # caminho só existe por vias com peso infinito
        return math.inf, None
    return float(cost), path


# --------------------------------------------------------------------------- #
# Matriz de custos
# --------------------------------------------------------------------------- #
def build_cost_matrix(
    graph: nx.Graph,
    points_dict: Mapping[str, Node],
    weight_attr: WeightSpec = "weight",
    *,
    pairs: Optional[Iterable[Tuple[str, str]]] = None,
    use_geo_heuristic: bool = True,
) -> Tuple[CostMatrix, PathCache]:
    """Calcula o custo mínimo (A*) entre pares de pontos e guarda os caminhos.

    Args:
        graph: grafo NetworkX com o atributo ``weight_attr`` nas arestas.
        points_dict: ``{'origem': n0, 'destino': nf, 'w1': n1, ...}``.
        weight_attr: atributo de peso das arestas.
        pairs: pares ordenados ``(rótulo_u, rótulo_v)`` a calcular. Se ``None``,
            calcula todos os pares ordenados (o grafo é direcionado, então
            ``C(u,v)`` pode diferir de ``C(v,u)``).
        use_geo_heuristic: usa distância de círculo máximo como heurística do A*.
            Só é admissível se ``weight_attr`` for ≥ comprimento da aresta em
            metros (caso de ``length`` e ``climate_weight``); caso contrário,
            passe ``False`` para obter um Dijkstra puro.

    Returns:
        ``(costs, paths)``: ``costs[u][v]`` é o custo (``math.inf`` se
        inalcançável) e ``paths[(u, v)]`` é a lista de nós do caminho mínimo
        (ausente quando inalcançável). Pares nunca consultados não aparecem.
        Pares com os mesmos nós de grafo são calculados uma única vez.
    """
    heuristic = _haversine_heuristic(graph) if use_geo_heuristic else None
    if pairs is None:
        pairs = [(u, v) for u in points_dict for v in points_dict if u != v]

    costs: CostMatrix = {label: {} for label in points_dict}
    paths: PathCache = {}
    memo: Dict[Tuple[Node, Node], Tuple[float, Optional[List[Node]]]] = {}

    for u_label, v_label in pairs:
        key = (points_dict[u_label], points_dict[v_label])
        if key not in memo:
            memo[key] = _shortest_path(graph, key[0], key[1], weight_attr, heuristic)
        cost, path = memo[key]
        costs[u_label][v_label] = cost
        if path is not None:
            paths[(u_label, v_label)] = path
    return costs, paths


# --------------------------------------------------------------------------- #
# Solvers de ordem de visitação
# --------------------------------------------------------------------------- #
def _order_cost(costs: CostMatrix, start: str, end: str, order: Sequence[str]) -> float:
    """Custo total de ``start -> order... -> end``."""
    seq = [start, *order, end]
    return sum(costs[a][b] for a, b in zip(seq, seq[1:]))


def _solve_exact(
    costs: CostMatrix, start: str, end: str, mids: Sequence[str]
) -> Tuple[List[str], float]:
    """Ordem ótima exata via Held-Karp (programação dinâmica sobre subconjuntos).

    Minimiza ``C(start,π1) + Σ C(πj,πj+1) + C(πN,end)`` em O(N²·2ᴺ), muito mais
    rápido que testar as N! permutações e com o mesmo resultado.
    """
    n = len(mids)
    if n == 0:
        return [], costs[start][end]

    size = 1 << n
    dp = [[math.inf] * n for _ in range(size)]
    parent = [[-1] * n for _ in range(size)]
    for j, m in enumerate(mids):
        dp[1 << j][j] = costs[start][m]

    for mask in range(1, size):
        for j in range(n):
            cur = dp[mask][j]
            if not (mask >> j) & 1 or cur == math.inf:
                continue
            row = costs[mids[j]]
            for k in range(n):
                if (mask >> k) & 1:
                    continue
                new_cost = cur + row[mids[k]]
                new_mask = mask | (1 << k)
                if new_cost < dp[new_mask][k]:
                    dp[new_mask][k] = new_cost
                    parent[new_mask][k] = j

    full = size - 1
    best, last = math.inf, -1
    for j in range(n):
        total = dp[full][j] + costs[mids[j]][end]
        if total < best:
            best, last = total, j
    if last < 0:
        raise NoFeasibleOrderError(
            "Não existe uma ordem de visitação viável que passe por todas as paradas."
        )

    order: List[str] = []
    mask, j = full, last
    while j != -1:
        order.append(mids[j])
        prev = parent[mask][j]
        mask ^= 1 << j
        j = prev
    order.reverse()
    return order, best


def _nearest_neighbor(
    costs: CostMatrix, start: str, mids: Sequence[str]
) -> List[str]:
    """Constrói uma ordem pelo vizinho mais próximo a partir de ``start``."""
    remaining = list(mids)
    order: List[str] = []
    current = start
    while remaining:
        nxt = min(remaining, key=lambda m: costs[current][m])
        if costs[current][nxt] == math.inf:
            raise NoFeasibleOrderError(
                f"Sem caminho de '{current}' para as paradas restantes: "
                f"{', '.join(remaining)}.",
                remaining,
            )
        order.append(nxt)
        remaining.remove(nxt)
        current = nxt
    return order


def _cheapest_insertion(
    costs: CostMatrix, start: str, end: str, mids: Sequence[str]
) -> List[str]:
    """Constrói uma ordem pela heurística de Inserção Mais Econômica (Cheapest Insertion)."""
    tour: List[str] = [start, end]
    remaining = list(mids)
    while remaining:
        best_w: Optional[str] = None
        best_pos: int = 1
        best_delta = math.inf
        for w in remaining:
            for i in range(len(tour) - 1):
                u, v = tour[i], tour[i + 1]
                c_uw = costs[u][w]
                c_wv = costs[w][v]
                if not (math.isfinite(c_uw) and math.isfinite(c_wv)):
                    continue
                c_uv = costs[u][v] if math.isfinite(costs[u][v]) else 0.0
                delta = c_uw + c_wv - c_uv
                if delta < best_delta:
                    best_delta = delta
                    best_w = w
                    best_pos = i + 1
        if best_w is None:
            raise NoFeasibleOrderError(
                f"Sem inserção viável para as paradas restantes: {', '.join(remaining)}.",
                remaining,
            )
        tour.insert(best_pos, best_w)
        remaining.remove(best_w)
    return tour[1:-1]


def _two_opt(
    costs: CostMatrix, start: str, end: str, order: List[str]
) -> List[str]:
    """Melhora ``order`` com 2-opt (extremos fixos, custos assimétricos).

    Inverte segmentos enquanto isso reduzir o custo total; reavalia o custo
    completo a cada candidato, o que é correto para matrizes assimétricas.
    """
    best = list(order)
    best_cost = _order_cost(costs, start, end, best)
    improved = True
    while improved:
        improved = False
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                candidate = best[:i] + best[i : j + 1][::-1] + best[j + 1 :]
                cand_cost = _order_cost(costs, start, end, candidate)
                if cand_cost < best_cost - 1e-9:
                    best, best_cost = candidate, cand_cost
                    improved = True
    return best


def _solve_heuristic(
    costs: CostMatrix, start: str, end: str, mids: Sequence[str]
) -> Tuple[List[str], float]:
    """Combina Vizinho Mais Próximo e Inserção Mais Econômica seguidos de 2-opt."""
    candidates: List[Tuple[List[str], float]] = []
    for builder in (_nearest_neighbor, _cheapest_insertion):
        try:
            initial = builder(costs, start, mids) if builder is _nearest_neighbor else builder(costs, start, end, mids)
            refined = _two_opt(costs, start, end, initial)
            total = _order_cost(costs, start, end, refined)
            if math.isfinite(total):
                candidates.append((refined, total))
        except NoFeasibleOrderError:
            continue

    if not candidates:
        raise NoFeasibleOrderError(
            "A heurística não encontrou uma ordem viável até o destino."
        )
    return min(candidates, key=lambda item: item[1])


# --------------------------------------------------------------------------- #
# Métricas dos trechos
# --------------------------------------------------------------------------- #
def _path_stats(
    graph: nx.Graph,
    path: Sequence[Node],
    weight_attr: WeightSpec,
    length_attr: str,
    flood_attr: str,
    flooded_edges: Optional[Set[Tuple[Node, Node]]] = None,
    default_speed_kmh: float = 30.0,
    rain_mmh: float = 0.0,
    use_road_speeds: bool = False,
) -> Tuple[float, int, float]:
    """Devolve ``(distância_m, nº de ruas alagadas atravessadas, tempo_s)`` do caminho."""
    distance, flooded, total_time_s = 0.0, 0, 0.0
    fallback_mps = max(default_speed_kmh, 0.1) / 3.6
    for u, v in zip(path, path[1:]):
        data = _edge_data(graph, u, v, weight_attr)
        seg_len = float(data.get(length_attr, 0.0))
        distance += seg_len
        is_flooded = bool(data.get(flood_attr)) or (
            flooded_edges is not None and (u, v) in flooded_edges
        )
        flooded += 1 if is_flooded else 0
        if use_road_speeds or rain_mmh > 0:
            spd_kmh = estimate_edge_speed_kmh(data, default_speed_kmh, rain_mmh)
            total_time_s += seg_len / (max(spd_kmh, 0.1) / 3.6)
        else:
            total_time_s += seg_len / fallback_mps
    return distance, flooded, total_time_s


# --------------------------------------------------------------------------- #
# API principal
# --------------------------------------------------------------------------- #
def solve_multi_stop_route(
    graph: nx.Graph,
    origin_node: Node,
    destination_node: Node,
    waypoint_nodes: Sequence[Node],
    *,
    weight_attr: WeightSpec = "weight",
    length_attr: str = "length",
    flood_attr: str = "flooded",
    flooded_edges: Optional[Set[Tuple[Node, Node]]] = None,
    speed_kmh: float = 30.0,
    rain_mmh: float = 0.0,
    use_road_speeds: bool = False,
    waypoint_labels: Optional[Sequence[str]] = None,
    scc_nodes: Optional[Set[Node]] = None,
    skip_unreachable: bool = False,
    exact_limit: int = EXACT_LIMIT,
    compute_avoided: bool = True,
) -> MultiStopResult:
    """Encontra a melhor ordem de visitação das paradas e monta a rota completa."""
    n_wp = len(waypoint_nodes)
    labels = (
        list(waypoint_labels)
        if waypoint_labels is not None
        else [f"w{i + 1}" for i in range(n_wp)]
    )
    if len(labels) != n_wp:
        raise ValueError("waypoint_labels deve ter o mesmo tamanho de waypoint_nodes.")
    if len(set(labels)) != n_wp or {ORIGIN_KEY, DESTINATION_KEY} & set(labels):
        raise ValueError(
            f"Rótulos de paradas devem ser únicos e diferentes de "
            f"'{ORIGIN_KEY}'/'{DESTINATION_KEY}'."
        )

    points: Dict[str, Node] = {
        ORIGIN_KEY: origin_node,
        DESTINATION_KEY: destination_node,
        **dict(zip(labels, waypoint_nodes)),
    }
    warnings: List[str] = []
    skipped: List[str] = []

    # 1) Todos os nós devem existir e pertencer à maior componente fortemente conexa.
    problems = {
        label: "não existe na malha viária"
        for label, node in points.items()
        if node not in graph
    }
    if len(problems) < len(points):
        scc = scc_nodes if scc_nodes is not None else largest_scc_nodes(graph)
        for label, node in points.items():
            if label not in problems and node not in scc:
                problems[label] = (
                    "está numa região isolada da malha (fora da maior componente "
                    "fortemente conexa)"
                )
    for fatal in (ORIGIN_KEY, DESTINATION_KEY):
        if fatal in problems:
            raise StopOutsideNetworkError(
                f"O ponto de {fatal} {problems[fatal]}.", [fatal]
            )
    bad = [label for label in labels if label in problems]
    if bad:
        message = "; ".join(f"'{b}' {problems[b]}" for b in bad)
        if not skip_unreachable:
            raise StopOutsideNetworkError(f"Parada inacessível: {message}.", bad)
        warnings.append(f"Paradas ignoradas: {message}.")
        skipped.extend(bad)
        labels = [label for label in labels if label not in problems]

    # 2) Matriz de custos (somente os pares necessários ao problema).
    pairs: List[Tuple[str, str]] = [(ORIGIN_KEY, DESTINATION_KEY)]
    pairs += [(ORIGIN_KEY, w) for w in labels]
    pairs += [(w, DESTINATION_KEY) for w in labels]
    pairs += [(a, b) for a in labels for b in labels if a != b]
    active_points = {k: points[k] for k in (ORIGIN_KEY, DESTINATION_KEY, *labels)}
    costs, paths = build_cost_matrix(
        graph, active_points, weight_attr, pairs=pairs
    )

    # 3) Paradas inalcançáveis a partir da origem ou sem saída até o destino.
    unreachable = [
        w
        for w in labels
        if costs[ORIGIN_KEY][w] == math.inf or costs[w][DESTINATION_KEY] == math.inf
    ]
    if unreachable:
        message = ", ".join(f"'{u}'" for u in unreachable)
        if not skip_unreachable:
            raise UnreachableStopError(
                f"Parada(s) inacessível(is) por vias transitáveis: {message}.",
                unreachable,
            )
        warnings.append(f"Paradas ignoradas por serem inacessíveis: {message}.")
        skipped.extend(unreachable)
        labels = [w for w in labels if w not in unreachable]

    if not labels and costs[ORIGIN_KEY][DESTINATION_KEY] == math.inf:
        raise NoFeasibleOrderError("Não existe rota entre a origem e o destino.")

    # 4) Ordem ótima das paradas.
    if len(labels) <= exact_limit:
        order, total_cost = _solve_exact(costs, ORIGIN_KEY, DESTINATION_KEY, labels)
        method = "exact"
    else:
        order, total_cost = _solve_heuristic(costs, ORIGIN_KEY, DESTINATION_KEY, labels)
        method = "heuristic"

    # 5) Concatena os trechos e consolida os metadados.
    sequence = [ORIGIN_KEY, *order, DESTINATION_KEY]
    heuristic = _haversine_heuristic(graph)
    node_path: List[Node] = []
    naive_node_path: List[Node] = []
    naive_distance_total: float = 0.0
    legs: List[RouteLeg] = []

    for a, b in zip(sequence, sequence[1:]):
        leg_path = paths[(a, b)] if (a, b) in paths else [points[a]]
        distance, flooded, leg_time_s = _path_stats(
            graph,
            leg_path,
            weight_attr,
            length_attr,
            flood_attr,
            flooded_edges=flooded_edges,
            default_speed_kmh=speed_kmh,
            rain_mmh=rain_mmh,
            use_road_speeds=use_road_speeds,
        )

        avoided = 0
        naive_leg = leg_path
        naive_dist = distance
        if compute_avoided and length_attr != weight_attr:
            _, naive = _shortest_path(graph, points[a], points[b], length_attr, heuristic)
            if naive is not None:
                naive_leg = naive
                naive_dist, naive_flooded, _ = _path_stats(
                    graph,
                    naive,
                    length_attr,
                    length_attr,
                    flood_attr,
                    flooded_edges=flooded_edges,
                )
                avoided = max(0, naive_flooded - flooded)

        node_path.extend(leg_path if not node_path else leg_path[1:])
        naive_node_path.extend(naive_leg if not naive_node_path else naive_leg[1:])
        naive_distance_total += naive_dist
        legs.append(
            RouteLeg(
                from_label=a,
                to_label=b,
                path=leg_path,
                cost=costs[a][b],
                distance_m=distance,
                time_s=leg_time_s,
                flooded_crossed=flooded,
                flooded_avoided=avoided,
            )
        )
        if flooded:
            warnings.append(
                f"O trecho '{a}' → '{b}' ainda atravessa {flooded} via(s) alagada(s): "
                "não há alternativa livre de alagamento."
            )

    return MultiStopResult(
        stop_sequence=sequence,
        visit_order=order,
        node_path=node_path,
        legs=legs,
        total_cost=total_cost,
        total_distance_m=sum(leg.distance_m for leg in legs),
        total_time_s=sum(leg.time_s for leg in legs),
        flooded_crossed=sum(leg.flooded_crossed for leg in legs),
        flooded_avoided=sum(leg.flooded_avoided for leg in legs),
        method=method,
        skipped_stops=skipped,
        warnings=warnings,
        naive_node_path=naive_node_path,
        naive_distance_m=naive_distance_total,
    )
