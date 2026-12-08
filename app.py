"""
Sistema web de roteamento climático (replicação e extensão do artigo SBPO 2023).

A malha viária é a da região do artigo (lat -23.7748..-23.2959, lon
-46.6807..-46.3841), gerada localmente por baixar_mapa.py a partir de um
arquivo .osm.pbf e salva em sao_paulo.graphml (com cache binário rápido em
sao_paulo.pkl). O app carrega essa malha na inicialização e NÃO acessa a rede
para rotear.
"""

import functools
import hashlib
import logging
import os
import pickle
import threading

import networkx as nx
import numpy as np
import osmnx as ox
import requests
from flask import Flask, jsonify, render_template, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sklearn.neighbors import BallTree
from werkzeug.middleware.proxy_fix import ProxyFix

import multistop

app = Flask(__name__)

# Sob Gunicorn, encaminha os logs da aplicação para os handlers do Gunicorn
# (que o Dockerfile aponta para stdout/stderr). Em execução local, cai no
# logging padrão. Assim os app.logger.exception(...) realmente aparecem.
_gunicorn_logger = logging.getLogger("gunicorn.error")
if _gunicorn_logger.handlers:
    app.logger.handlers = _gunicorn_logger.handlers
    app.logger.setLevel(_gunicorn_logger.level)
else:
    logging.basicConfig(level=logging.INFO)

# Atrás de um proxy reverso (Cloud Run), confia em UM salto de
# X-Forwarded-For/Proto para recuperar o IP real do cliente. Sem isso, o rate
# limiter veria o IP do proxy para todos e penalizaria todos juntos.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# --- Rate limiting (anti-abuso) ---
# Em um deploy público, os endpoints que repassam consultas ao Nominatim podem
# ser abusados, transformando o servidor em um proxy aberto de geocoding e
# levando ao bloqueio do IP pela política de uso do Nominatim (1 req/s). Os
# limites abaixo contêm esse abuso por cliente (identificado pelo IP de origem).
#
# Atrás de proxy (Cloud Run), o IP real do cliente chega no cabeçalho
# X-Forwarded-For; por isso o app é envolvido pelo ProxyFix logo acima para que
# get_remote_address leia o IP correto.
#
# storage_uri="memory://" mantém os contadores em memória do processo — adequado
# para 1 worker (ver Dockerfile). Para múltiplos workers/instâncias, troque por
# um backend compartilhado (ex.: redis://).
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=["120 per hour", "20 per minute"],
    storage_uri="memory://",
    strategy="fixed-window",
)

# --- Configuração do OSMnx ---
ox.settings.use_cache = True
ox.settings.cache_folder = "cache"
ox.settings.http_user_agent = "ProjetoCemaden/1.0 (roteamento climatico)"

# Arquivos de malha viária (GraphML original e cache binário rápido).
GRAPH_FILE = "sao_paulo.graphml"
GRAPH_CACHE_FILE = "sao_paulo.pkl"

# SHA-256 esperado do sao_paulo.pkl, definido via variável de ambiente.
# pickle.load() executa código arbitrário embutido no arquivo; em um repositório
# PÚBLICO, um .pkl adulterado (ex.: via Pull Request) poderia rodar código no
# boot do servidor. Quando esta variável está definida, o app só desserializa o
# cache se o hash do arquivo bater — caso contrário, recusa o .pkl e reconstrói
# a malha a partir do .graphml (fonte confiável). Gere o hash com:
#     sha256sum sao_paulo.pkl        (Linux/macOS)
#     Get-FileHash sao_paulo.pkl     (Windows PowerShell)
# e configure-o como secret/variável CEMADEN_PKL_SHA256 no ambiente de deploy.
EXPECTED_PKL_SHA256 = (os.environ.get("CEMADEN_PKL_SHA256") or "").strip().lower()

# Raio da Terra em metros para cálculos geodésicos com a métrica Haversine.
EARTH_RADIUS_M = 6371000.0

# Endpoint do Nominatim (busca/geocoding de endereços).
NOMINATIM_URL = "https://nominatim.openstreetmap.org"
NOMINATIM_HEADERS = {"User-Agent": "ProjetoCemaden/1.0 (roteamento climatico)"}

# Penalidade (multiplicador) para o comprimento de uma rua alagada: valor alto
# e finito por padrão, e escalonado conforme a severidade operacional (CGE/Defesa Civil).
FLOOD_PENALTY = 1000
SEVERITY_PENALTIES = {
    "transitavel": 8.0,            # Lâmina d'água baixa: transitável com cautela
    "intransitavel": 1000.0,       # Alagamento severo (padrão)
    "interditado": float("inf"),   # Bloqueio total da Defesa Civil (intransponível)
}
MAX_FLOODED_SEGMENTS_PREVIEW = 400

# Roteamento de múltiplas paradas (TSP): limite de paradas por requisição e
# velocidade média padrão quando a via não possui metadados de velocidade.
MAX_WAYPOINTS = 15
DEFAULT_SPEED_KMH = 30.0
# Distância (m) acima da qual avisamos que o ponto está longe da via mais próxima.
SNAP_WARN_M = 300.0

# Atributos essenciais mantidos no cache binário para reduzir consumo de RAM.
_KEEP_NODE_ATTRS = {"x", "y", "street_count"}
_KEEP_EDGE_ATTRS = {
    "length",
    "geometry",
    "name",
    "ref",
    "highway",
    "maxspeed",
    "oneway",
    "reversed",
    "osmid",
}


def _to_bool(value):
    """Converte valores de 'oneway' do OSM ('yes'/'no'/'true'/...) em bool."""
    return str(value).strip().lower() in ("yes", "true", "1", "t")


def _strip_unused_attributes(G):
    """Remove metadados pesados do OSM que não são utilizados no roteamento."""
    for _, d in G.nodes(data=True):
        for k in list(d.keys()):
            if k not in _KEEP_NODE_ATTRS:
                del d[k]
    for _, _, d in G.edges(data=True):
        for k in list(d.keys()):
            if k not in _KEEP_EDGE_ATTRS:
                del d[k]


def _build_spatial_indices(G):
    """Constrói os índices BallTree de nós e de múltiplos pontos por aresta."""
    node_ids = list(G.nodes)
    node_lats = [G.nodes[n]["y"] for n in node_ids]
    node_lons = [G.nodes[n]["x"] for n in node_ids]
    node_tree = BallTree(
        np.radians(np.column_stack([node_lats, node_lons])), metric="haversine"
    )

    edge_keys = list(G.edges(keys=True))
    edge_pts = []
    sample_to_edge_idx = []

    for idx, (u, v, k) in enumerate(edge_keys):
        d = G[u][v][k]
        geom = d.get("geometry")
        length = float(d.get("length", 0.0))
        if geom is not None and hasattr(geom, "interpolate"):
            # Amostra múltiplos pontos ao longo de vias longas (ex.: Marginais e viadutos)
            n_samples = 1 if length < 90.0 else min(9, max(3, int(length // 60.0)))
            fracs = [0.5] if n_samples == 1 else np.linspace(0.1, 0.9, n_samples)
            for f in fracs:
                p = geom.interpolate(float(f), normalized=True)
                edge_pts.append((p.y, p.x))
                sample_to_edge_idx.append(idx)
        else:
            y_mid = (G.nodes[u]["y"] + G.nodes[v]["y"]) / 2.0
            x_mid = (G.nodes[u]["x"] + G.nodes[v]["x"]) / 2.0
            edge_pts.append((y_mid, x_mid))
            sample_to_edge_idx.append(idx)

    edge_tree = BallTree(np.radians(edge_pts), metric="haversine")
    sample_to_edge_arr = np.asarray(sample_to_edge_idx, dtype=np.int32)

    bbox = {
        "south": min(node_lats),
        "north": max(node_lats),
        "west": min(node_lons),
        "east": max(node_lons),
    }

    scc_set = multistop.largest_scc_nodes(G)
    scc_ids = [n for n in node_ids if n in scc_set]
    scc_coords = np.radians(
        [[G.nodes[n]["y"], G.nodes[n]["x"]] for n in scc_ids]
    )
    main_scc = (scc_set, scc_ids, BallTree(scc_coords, metric="haversine"))

    return (
        node_ids,
        node_tree,
        edge_keys,
        edge_tree,
        sample_to_edge_arr,
        bbox,
        main_scc,
    )


def _make_synthetic_sp_graph():
    """Cria uma malha sintética em coordenadas de São Paulo para testes rápidos."""
    g = nx.MultiDiGraph(crs="epsg:4326")
    n = 6
    streets_h = [
        "Av. Paulista",
        "Rua Alameda Santos",
        "Rua São Carlos do Pinhal",
        "Av. Brigadeiro Luís Antônio",
        "Rua Treze de Maio",
        "Rua Vergueiro",
    ]
    streets_v = [
        "Rua da Consolação",
        "Rua Augusta",
        "Alameda Campinas",
        "Av. Nove de Julho",
        "Rua Pamplona",
        "Av. 23 de Maio",
    ]
    for r in range(n):
        for c in range(n):
            g.add_node((r, c), y=-23.565 + r * 0.002, x=-46.660 + c * 0.002)
    for r in range(n):
        for c in range(n):
            if c + 1 < n:
                u, v = (r, c), (r, c + 1)
                g.add_edge(u, v, length=220.0, name=streets_h[r], highway="primary", maxspeed="50")
                g.add_edge(v, u, length=220.0, name=streets_h[r], highway="primary", maxspeed="50")
            if r + 1 < n:
                u, v = (r, c), (r + 1, c)
                g.add_edge(u, v, length=220.0, name=streets_v[c], highway="secondary", maxspeed="40")
                g.add_edge(v, u, length=220.0, name=streets_v[c], highway="secondary", maxspeed="40")
    # Nó isolado sem saída (para testar snap na maior SCC)
    g.add_node("beco_isolado", y=-23.5651, x=-46.6601)
    g.add_edge((0, 0), "beco_isolado", length=15.0, name="Beco Sem Saída", highway="residential")
    return g


def _sha256_of_file(path, chunk_size=1 << 20):
    """Calcula o SHA-256 de um arquivo lendo em blocos (sem carregar tudo na RAM)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def _pickle_cache_is_trusted(path):
    """
    Decide se é seguro desserializar o cache .pkl.

    - Se CEMADEN_PKL_SHA256 estiver definida, exige que o hash do arquivo bata
      exatamente; qualquer divergência => NÃO confiável (recusa o pickle).
    - Se não estiver definida, segue carregando, mas emite um aviso — útil em
      desenvolvimento local, onde o arquivo é gerado pela própria máquina.
    """
    if not EXPECTED_PKL_SHA256:
        print(
            "Aviso: CEMADEN_PKL_SHA256 não definida; carregando o cache .pkl sem "
            "verificação de integridade. Em deploy público, defina essa variável "
            "para impedir a desserialização de um .pkl adulterado."
        )
        return True

    actual = _sha256_of_file(path)
    if actual == EXPECTED_PKL_SHA256:
        print("Integridade do cache .pkl verificada (SHA-256 confere).")
        return True

    print(
        "ALERTA DE SEGURANÇA: o SHA-256 de "
        f"'{path}' não confere com CEMADEN_PKL_SHA256.\n"
        f"  esperado: {EXPECTED_PKL_SHA256}\n"
        f"  obtido:   {actual}\n"
        "Recusando desserializar o cache e reconstruindo a malha a partir do .graphml."
    )
    return False


def _load_or_build_engine():
    """Carrega a malha e índices espaciais do cache binário (.pkl) ou do .graphml."""
    if os.environ.get("CEMADEN_TEST_MODE") == "1":
        G = _make_synthetic_sp_graph()
        return (G, *_build_spatial_indices(G))

    if not os.path.exists(GRAPH_FILE) and not os.path.exists(GRAPH_CACHE_FILE):
        raise SystemExit(
            f"Arquivo '{GRAPH_FILE}' não encontrado.\n"
            "Rode primeiro:  .venv\\Scripts\\python baixar_mapa.py\n"
            "para gerar a malha da região do artigo a partir do arquivo .pbf."
        )

    cache_valid = (
        os.path.exists(GRAPH_CACHE_FILE)
        and (
            not os.path.exists(GRAPH_FILE)
            or os.path.getmtime(GRAPH_CACHE_FILE) >= os.path.getmtime(GRAPH_FILE)
        )
    )
    if cache_valid and _pickle_cache_is_trusted(GRAPH_CACHE_FILE):
        try:
            print(f"Carregando malha e índices do cache rápido '{GRAPH_CACHE_FILE}'...")
            with open(GRAPH_CACHE_FILE, "rb") as f:
                payload = pickle.load(f)
            if isinstance(payload, tuple) and len(payload) == 8:
                G = payload[0]
                print(
                    f"Cache carregado instantaneamente: {len(G.nodes):,} nós e {len(G.edges):,} ruas."
                )
                return payload
        except Exception as exc:  # noqa: BLE001
            print(f"Aviso: falha ao ler cache '{GRAPH_CACHE_FILE}' ({exc}); recriando...")

    # Chegou aqui porque não há cache válido/confiável. Se o .graphml também não
    # existir (caso típico de deploy, onde só o .pkl é versionado), não há como
    # reconstruir: aborta com mensagem clara em vez de estourar adiante.
    if not os.path.exists(GRAPH_FILE):
        raise SystemExit(
            "Não foi possível carregar a malha viária: o cache "
            f"'{GRAPH_CACHE_FILE}' não pôde ser usado com segurança e o arquivo "
            f"'{GRAPH_FILE}' não está presente para reconstrução.\n"
            "Se definiu CEMADEN_PKL_SHA256, confirme que o hash corresponde ao "
            ".pkl publicado; caso contrário, regenere o cache com baixar_mapa.py."
        )

    print(f"Carregando a malha da região do artigo de '{GRAPH_FILE}' (1ª vez)...")
    G = ox.load_graphml(
        GRAPH_FILE,
        edge_dtypes={"oneway": _to_bool, "reversed": _to_bool},
    )
    _strip_unused_attributes(G)
    print(f"Malha carregada: {len(G.nodes):,} nós e {len(G.edges):,} ruas.")
    print("Construindo índices espaciais (BallTree multi-ponto e SCC)...")
    indices = _build_spatial_indices(G)
    payload = (G, *indices)
    try:
        with open(GRAPH_CACHE_FILE, "wb") as f:
            pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL)
        print(f"Cache binário salvo em '{GRAPH_CACHE_FILE}' para inicializações futuras (~1s).")
    except Exception as exc:  # noqa: BLE001
        print(f"Aviso: não foi possível salvar cache binário: {exc}")
    return payload


(
    BASE_GRAPH,
    NODE_IDS,
    NODE_TREE,
    EDGE_KEYS,
    EDGE_TREE,
    EDGE_SAMPLE_TO_IDX,
    BBOX,
    _MAIN_SCC,
) = _load_or_build_engine()
_MAIN_SCC_LOCK = threading.Lock()


def within_bounds(lat, lon):
    """Verifica se um ponto está dentro da área coberta (São Paulo capital)."""
    return BBOX["south"] <= lat <= BBOX["north"] and BBOX["west"] <= lon <= BBOX["east"]


@functools.lru_cache(maxsize=256)
def _cached_geocode(address: str):
    """Converte um endereço em (lat, lon) com cache em memória."""
    try:
        lat, lon = ox.geocode(address)
        return float(lat), float(lon)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Não foi possível localizar o endereço: {address!r}") from exc


def geocode_address(address):
    """Converte um endereço em (lat, lon). Lança ValueError se não encontrar."""
    return _cached_geocode(str(address).strip())


@functools.lru_cache(maxsize=256)
def _cached_nominatim_search(query: str):
    """Consulta o Nominatim restrita à bounding box da malha de São Paulo."""
    viewbox = f"{BBOX['west']},{BBOX['north']},{BBOX['east']},{BBOX['south']}"
    resp = requests.get(
        f"{NOMINATIM_URL}/search",
        params={
            "q": query,
            "format": "json",
            "addressdetails": 1,
            "limit": 5,
            "countrycodes": "br",
            "viewbox": viewbox,
            "bounded": 1,
            "accept-language": "pt-BR",
        },
        headers=NOMINATIM_HEADERS,
        timeout=15,
    )
    resp.raise_for_status()
    items = resp.json()
    return [
        {
            "label": item.get("display_name", ""),
            "lat": float(item["lat"]),
            "lon": float(item["lon"]),
        }
        for item in items
    ]


def build_graph(orig, dest):
    """Valida que origem e destino estão na área coberta e devolve o grafo base."""
    if not within_bounds(*orig) or not within_bounds(*dest):
        raise ValueError(
            "Origem e destino precisam estar dentro de São Paulo capital."
        )
    return BASE_GRAPH


def compute_climate_context(flood_areas, rain_mmh: float = 0.0, G=None):
    """
    Identifica em O(k log |E|) as arestas alagadas sem copiar nem mutar o grafo base,
    suportando níveis de severidade ('transitavel', 'intransitavel', 'interditado')
    e extraindo os segmentos viários afetados para visualização no mapa.
    """
    if G is None:
        G = BASE_GRAPH

    rain_val = max(0.0, float(rain_mmh or 0.0))
    rain_factor = 1.0 + (rain_val / 100.0)
    edge_penalties = {}

    def mark_edge(a, b, pen):
        prev = edge_penalties.get((a, b), 0.0)
        if pen > prev:
            edge_penalties[(a, b)] = pen

    for area in flood_areas:
        if isinstance(area, (list, tuple)):
            lat, lon = float(area[0]), float(area[1])
            radius_m = float(area[2]) if len(area) > 2 else 150.0
            sev = str(area[3]).lower() if len(area) > 3 else "intransitavel"
        else:
            lat = float(area["lat"])
            lon = float(area["lon"])
            radius_m = float(area.get("radius", 150.0))
            sev = str(area.get("severity", "intransitavel")).lower()

        penalty = SEVERITY_PENALTIES.get(sev, float(FLOOD_PENALTY))
        r_rad = max(radius_m, 10.0) / EARTH_RADIUS_M
        pt_rad = np.radians([[lat, lon]])

        # 1. Ruas cujos pontos amostrados estão dentro da área circular
        sample_idxs = EDGE_TREE.query_radius(pt_rad, r=r_rad)[0]
        edge_idxs = set(int(EDGE_SAMPLE_TO_IDX[s]) for s in sample_idxs)
        for idx in edge_idxs:
            u, v, _ = EDGE_KEYS[idx]
            if G.has_edge(u, v):
                mark_edge(u, v, penalty)
            if G.has_edge(v, u):
                mark_edge(v, u, penalty)

        # 2. Nós/cruzamentos dentro da área (bloqueia vias incidentes)
        node_idxs = NODE_TREE.query_radius(pt_rad, r=r_rad)[0]
        for idx in node_idxs:
            n = NODE_IDS[idx]
            if n in G:
                for nbr in G.adj[n]:
                    mark_edge(n, nbr, penalty)
                    if G.has_edge(nbr, n):
                        mark_edge(nbr, n, penalty)

        # 3. Fallback: se nenhuma rua ou nó foi capturado (ex.: raio diminuto)
        if len(edge_idxs) == 0 and len(node_idxs) == 0:
            try:
                u, v, _ = ox.distance.nearest_edges(G, X=lon, Y=lat)
                if G.has_edge(u, v):
                    mark_edge(u, v, penalty)
                if G.has_edge(v, u):
                    mark_edge(v, u, penalty)
            except Exception:  # noqa: BLE001
                pass

    flooded_edges = set(edge_penalties.keys())

    # Extrai coordenadas das vias bloqueadas (sem duplicar sentidos opostos)
    flooded_segments = []
    seen_undirected = set()
    for u, v in flooded_edges:
        pair = (u, v) if str(u) <= str(v) else (v, u)
        if pair in seen_undirected:
            continue
        seen_undirected.add(pair)
        if u in G.nodes and v in G.nodes:
            flooded_segments.append([
                [G.nodes[u]["y"], G.nodes[u]["x"]],
                [G.nodes[v]["y"], G.nodes[v]["x"]],
            ])
            if len(flooded_segments) >= MAX_FLOODED_SEGMENTS_PREVIEW:
                break

    def edge_weight_fn(u, v, data):
        w = float(data.get("length", 1.0)) * rain_factor
        if (u, v) in edge_penalties:
            w *= edge_penalties[(u, v)]
        elif data.get("flooded"):
            w *= FLOOD_PENALTY
        return w

    if G.is_multigraph():
        def nx_weight_fn(u, v, edge_dict):
            return min(edge_weight_fn(u, v, d) for d in edge_dict.values())
    else:
        nx_weight_fn = edge_weight_fn

    return {
        "flooded_edges": flooded_edges,
        "edge_penalties": edge_penalties,
        "flooded_segments": flooded_segments,
        "total_flooded_edges": len(flooded_edges),
        "rain_mmh": rain_val,
        "edge_weight_fn": edge_weight_fn,
        "nx_weight_fn": nx_weight_fn,
    }


def apply_climate_weights(G, flood_areas, rain_mmh: float = 0.0):
    """Compatibilidade legada: aplica os pesos climáticos diretamente em um grafo G."""
    ctx = compute_climate_context(flood_areas, rain_mmh=rain_mmh, G=G)
    flooded_edges = ctx["flooded_edges"]
    for u, v, d in G.edges(data=True):
        d["rain"] = rain_mmh
        d["flooded"] = (u, v) in flooded_edges
        d["climate_weight"] = ctx["edge_weight_fn"](u, v, d)


def get_main_component():
    """Devolve (nós da maior SCC, ids indexados, BallTree dos nós da SCC)."""
    global _MAIN_SCC
    with _MAIN_SCC_LOCK:
        if _MAIN_SCC is None:
            nodes = multistop.largest_scc_nodes(BASE_GRAPH)
            ids = [n for n in NODE_IDS if n in nodes]
            coords = np.radians(
                [[BASE_GRAPH.nodes[n]["y"], BASE_GRAPH.nodes[n]["x"]] for n in ids]
            )
            _MAIN_SCC = (nodes, ids, BallTree(coords, metric="haversine"))
        return _MAIN_SCC


def snap_to_main_component(lat, lon):
    """Nó da maior SCC mais próximo de (lat, lon) e a distância até ele (m)."""
    _, ids, tree = get_main_component()
    dist, idx = tree.query(np.radians([[lat, lon]]), k=1)
    return ids[int(idx[0][0])], float(dist[0][0]) * EARTH_RADIUS_M


def route_coords(G, path):
    """Converte uma lista de nós em [[lat, lon], ...]."""
    return [[G.nodes[n]["y"], G.nodes[n]["x"]] for n in path]


def path_cost(G, path, weight):
    total = 0.0
    for u, v in zip(path, path[1:]):
        if callable(weight):
            total += min(weight(u, v, data) for data in G[u][v].values())
        else:
            total += min(float(data.get(weight, 0.0)) for data in G[u][v].values())
    return total


def path_time_s(G, path, weight_spec="length", default_speed_kmh=DEFAULT_SPEED_KMH, rain_mmh=0.0):
    """Calcula o tempo estimado de viagem (s) considerando velocidade da via e chuva."""
    _, _, total_s = multistop._path_stats(
        G,
        path,
        weight_spec,
        "length",
        "flooded",
        default_speed_kmh=default_speed_kmh,
        rain_mmh=rain_mmh,
        use_road_speeds=True,
    )
    return total_s


def count_flooded(G, path, flooded_edges=None):
    count = 0
    for u, v in zip(path, path[1:]):
        if (flooded_edges is not None and (u, v) in flooded_edges) or any(
            data.get("flooded") for data in G[u][v].values()
        ):
            count += 1
    return count


# --- Cenários Históricos / Críticos de Alagamento em São Paulo ---
PRESET_SCENARIOS = [
    {
        "id": "marginal_tiete",
        "name": "Transbordamento Marginal Tietê (Ponte das Bandeiras)",
        "description": "Bloqueio severo na Marginal Tietê e Av. do Estado próximo à Ponte das Bandeiras.",
        "origin": {"label": "Santana (Zona Norte)", "lat": -23.5015, "lon": -46.6248},
        "destination": {"label": "Praça da Sé (Centro)", "lat": -23.5505, "lon": -46.6333},
        "waypoints": [],
        "flood_areas": [
            {"lat": -23.5187, "lon": -46.6258, "radius": 380},
            {"lat": -23.5235, "lon": -46.6285, "radius": 320},
            {"lat": -23.5310, "lon": -46.6265, "radius": 280},
        ],
    },
    {
        "id": "anhangabau_23maio",
        "name": "Eixo Vale do Anhangabaú / Corredor 23 de Maio",
        "description": "Alagamento nos fundos de vale do Anhangabaú, Terminal Bandeira e Baixada do Glicério.",
        "origin": {"label": "Paraíso (Av. Paulista)", "lat": -23.5745, "lon": -46.6415},
        "destination": {"label": "Santa Cecília", "lat": -23.5390, "lon": -46.6490},
        "waypoints": [],
        "flood_areas": [
            {"lat": -23.5488, "lon": -46.6385, "radius": 320},
            {"lat": -23.5555, "lon": -46.6395, "radius": 300},
            {"lat": -23.5562, "lon": -46.6265, "radius": 280},
        ],
    },
    {
        "id": "pompeia_agua_branca",
        "name": "Enxurrada Zona Oeste (Pompeia / Palestra Itália)",
        "description": "Cheia na bacia do Córrego Água Preta afetando Av. Francisco Matarazzo e Av. Sumaré.",
        "origin": {"label": "Perdizes", "lat": -23.5365, "lon": -46.6710},
        "destination": {"label": "Barra Funda", "lat": -23.5255, "lon": -46.6515},
        "waypoints": [],
        "flood_areas": [
            {"lat": -23.5278, "lon": -46.6725, "radius": 300},
            {"lat": -23.5290, "lon": -46.6645, "radius": 280},
        ],
    },
    {
        "id": "multistop_centro_expandido",
        "name": "Logística Multi-Paradas sob Temporal (Centro Expandido)",
        "description": "Rota de atendimento a 4 paradas desviando de alagamentos na Nove de Julho e Glicério.",
        "origin": {"label": "Av. Paulista, 1000", "lat": -23.5649, "lon": -46.6520},
        "destination": {"label": "Vila Madalena", "lat": -23.5535, "lon": -46.6780},
        "waypoints": [
            {"label": "Liberdade", "lat": -23.5580, "lon": -46.6345},
            {"label": "República", "lat": -23.5440, "lon": -46.6425},
            {"label": "Vila Mariana", "lat": -23.5840, "lon": -46.6365},
            {"label": "Jardins", "lat": -23.5675, "lon": -46.6660},
        ],
        "flood_areas": [
            {"lat": -23.5595, "lon": -46.6495, "radius": 280},
            {"lat": -23.5562, "lon": -46.6265, "radius": 260},
            {"lat": -23.5488, "lon": -46.6385, "radius": 260},
        ],
    },
]


@app.route("/")
@limiter.exempt
def index():
    return render_template("index.html")


@app.route("/api/scenarios")
@limiter.exempt
def api_scenarios():
    """Devolve cenários históricos/críticos de alagamento pré-configurados."""
    return jsonify({"scenarios": PRESET_SCENARIOS})


@app.errorhandler(429)
def ratelimit_handler(exc):
    """Responde a estouros de rate limit em JSON (o front-end consome JSON)."""
    return (
        jsonify({
            "error": "Muitas requisições em pouco tempo. Aguarde um instante e tente novamente.",
            "retry_after": getattr(exc, "description", None),
        }),
        429,
    )


@app.errorhandler(500)
def internal_error_handler(exc):
    """
    Rede de segurança: qualquer exceção não tratada vira um 500 genérico em JSON,
    sem stack trace nem detalhes internos no corpo. O traceback fica nos logs.
    """
    app.logger.exception("Erro interno não tratado")
    return jsonify({"error": "Erro interno no servidor."}), 500


@app.route("/api/geocode", methods=["POST"])
@limiter.limit("10 per minute")
def api_geocode():
    """Geocodifica um único endereço (usado para posicionar marcadores)."""
    data = request.get_json(force=True)
    try:
        lat, lon = geocode_address(data["address"])
        return jsonify({"lat": lat, "lon": lon})
    except (KeyError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/search")
@limiter.limit("30 per minute")
def api_search():
    """
    Busca endereços (autocomplete) restritos à área de São Paulo com cache LRU.
    """
    query = (request.args.get("q") or "").strip()
    if len(query) < 3:
        return jsonify({"results": []})

    try:
        results = _cached_nominatim_search(query)
        return jsonify({"results": results})
    except requests.RequestException:
        # Não expõe a exceção crua (pode conter URL interna, timeouts, etc.).
        app.logger.warning("Falha ao consultar o Nominatim em /api/search", exc_info=True)
        return jsonify({"error": "Serviço de busca de endereços indisponível. Tente novamente."}), 503


def parse_flood_areas(data):
    """Extrai as áreas de alagamento do JSON da requisição."""
    raw_areas = data.get("flood_areas")
    if raw_areas is None:
        raw_areas = data.get("flood_points", [])

    flood_areas = []
    for item in raw_areas:
        if isinstance(item, (list, tuple)):
            flood_areas.append({
                "lat": float(item[0]),
                "lon": float(item[1]),
                "radius": float(item[2]) if len(item) > 2 else 150.0,
                "severity": str(item[3]).lower() if len(item) > 3 else "intransitavel",
            })
        elif isinstance(item, dict):
            flood_areas.append({
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "radius": float(item.get("radius", 150.0)),
                "severity": str(item.get("severity", "intransitavel")).lower(),
            })
    return flood_areas


@app.route("/api/route", methods=["POST"])
@limiter.limit("20 per minute")
def api_route():
    """
    Recebe origem, destino, áreas de alagamento e intensidade de chuva; roda os
    algoritmos sobre o grafo base (sem clonagem em memória) e devolve as rotas.
    """
    data = request.get_json(force=True)

    try:
        orig = resolve_point(data.get("origin"))
        dest = resolve_point(data.get("destination"))
        # Intensidade de chuva foi removida do produto: o roteamento não
        # considera mais chuva. Fixamos em 0.0 (rain_factor = 1.0, sem efeito),
        # ignorando qualquer rain_mmh enviado pelo cliente.
        rain_mmh = 0.0
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400

    flood_areas = parse_flood_areas(data)

    try:
        G = build_graph(orig, dest)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    ctx = compute_climate_context(flood_areas, rain_mmh=rain_mmh, G=G)
    flooded_edges = ctx["flooded_edges"]
    nx_weight = ctx["nx_weight_fn"]
    edge_weight = ctx["edge_weight_fn"]

    # Encaixa origem e destino na maior Componente Fortemente Conexa (SCC)
    warnings = []
    orig_node, orig_dist_m = snap_to_main_component(orig[0], orig[1])
    dest_node, dest_dist_m = snap_to_main_component(dest[0], dest[1])
    if orig_dist_m > SNAP_WARN_M:
        warnings.append(f"Origem está a {orig_dist_m:.0f} m da via mais próxima.")
    if dest_dist_m > SNAP_WARN_M:
        warnings.append(f"Destino está a {dest_dist_m:.0f} m da via mais próxima.")

    def heuristic(u, v):
        return ox.distance.great_circle(
            G.nodes[u]["y"], G.nodes[u]["x"], G.nodes[v]["y"], G.nodes[v]["x"]
        )

    try:
        path_classic = nx.shortest_path(G, orig_node, dest_node, weight="length")
        path_climate = nx.shortest_path(G, orig_node, dest_node, weight=nx_weight)
        path_astar = nx.astar_path(
            G, orig_node, dest_node, heuristic=heuristic, weight=nx_weight
        )
    except nx.NetworkXNoPath:
        return jsonify({"error": "Não existe rota entre os pontos informados."}), 400

    def build_route_summary(path, w_spec):
        dist_m = round(path_cost(G, path, "length"))
        t_s = round(path_time_s(G, path, w_spec, DEFAULT_SPEED_KMH, rain_mmh))
        return {
            "coords": route_coords(G, path),
            "distance_m": dist_m,
            "time_s": t_s,
            "flooded": count_flooded(G, path, flooded_edges),
            "itinerary": multistop.extract_itinerary(G, path, w_spec),
        }

    result = {
        "origin": {"lat": orig[0], "lon": orig[1]},
        "destination": {"lat": dest[0], "lon": dest[1]},
        "rain_mmh": rain_mmh,
        "warnings": warnings,
        "total_flooded_edges": ctx["total_flooded_edges"],
        "flooded_segments": ctx["flooded_segments"],
        "flood_areas": flood_areas,
        "routes": {
            "classic": build_route_summary(path_classic, "length"),
            "dijkstra_climate": build_route_summary(path_climate, edge_weight),
            "astar_climate": build_route_summary(path_astar, edge_weight),
        },
    }
    return jsonify(result)


@app.route("/api/multistop", methods=["POST"])
@limiter.limit("10 per minute")
def api_multistop():
    """
    Roteamento de múltiplas paradas (TSP) com desvio de alagamentos e chuva.
    """
    data = request.get_json(force=True)

    raw_waypoints = data.get("waypoints") or []
    if len(raw_waypoints) > MAX_WAYPOINTS:
        return jsonify({"error": f"No máximo {MAX_WAYPOINTS} paradas intermediárias por rota."}), 400

    try:
        orig = resolve_point(data.get("origin"))
        dest = resolve_point(data.get("destination"))
        waypoints = []
        for i, raw in enumerate(raw_waypoints, start=1):
            try:
                waypoints.append(resolve_point(raw))
            except ValueError as exc:
                raise ValueError(f"Parada {i}: {exc}") from exc
        speed_kmh = float(data.get("speed_kmh") or DEFAULT_SPEED_KMH)
        # Intensidade de chuva removida do produto: fixado em 0.0 (sem efeito),
        # ignorando qualquer rain_mmh enviado pelo cliente.
        rain_mmh = 0.0
        flood_areas = parse_flood_areas(data)
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify({"error": str(exc)}), 400

    labels = [f"Parada {i}" for i in range(1, len(waypoints) + 1)]
    named_points = [("Origem", orig), ("Destino", dest)] + list(zip(labels, waypoints))
    outside = [name for name, p in named_points if not within_bounds(*p)]
    if outside:
        return jsonify({
            "error": f"Fora de São Paulo capital: {', '.join(outside)}.",
            "unreachable_stops": [n for n in outside if n in labels],
        }), 400

    try:
        G = build_graph(orig, dest)
        ctx = compute_climate_context(flood_areas, rain_mmh=rain_mmh, G=G)
    except Exception:  # noqa: BLE001
        # Detalhe real só nos logs do servidor; cliente recebe mensagem genérica
        # para não vazar internals (caminhos, tipos de exceção, stack) ao público.
        app.logger.exception("Falha ao preparar a malha viária em /api/multistop")
        return jsonify({"error": "Erro interno ao preparar a malha viária."}), 500

    warnings = []
    snapped = {}
    for name, (lat, lon) in named_points:
        node, dist_m = snap_to_main_component(lat, lon)
        snapped[name] = node
        if dist_m > SNAP_WARN_M:
            warnings.append(f"{name} está a {dist_m:.0f} m da via mais próxima.")

    try:
        result = multistop.solve_multi_stop_route(
            G,
            snapped["Origem"],
            snapped["Destino"],
            [snapped[label] for label in labels],
            weight_attr=ctx["edge_weight_fn"],
            flooded_edges=ctx["flooded_edges"],
            speed_kmh=speed_kmh,
            rain_mmh=rain_mmh,
            use_road_speeds=True,
            waypoint_labels=labels,
            scc_nodes=get_main_component()[0],
            skip_unreachable=bool(data.get("skip_unreachable", False)),
        )
    except multistop.MultiStopRoutingError as exc:
        status = 422 if isinstance(exc, (multistop.UnreachableStopError,
                                         multistop.StopOutsideNetworkError)) else 400
        return jsonify({"error": str(exc), "unreachable_stops": exc.labels}), status

    requested = dict(named_points)
    stops = []
    for position, label in enumerate(result.stop_sequence):
        if label == multistop.ORIGIN_KEY:
            kind, name = "origin", "Origem"
        elif label == multistop.DESTINATION_KEY:
            kind, name = "destination", "Destino"
        else:
            kind, name = "waypoint", label
        lat, lon = requested[name]
        stops.append({
            "type": kind,
            "label": name,
            "order": position if kind == "waypoint" else None,
            "input_index": labels.index(label) + 1 if kind == "waypoint" else None,
            "lat": lat,
            "lon": lon,
        })

    def display(label):
        return {"origem": "Origem", "destino": "Destino"}.get(label, label)

    return jsonify({
        "method": result.method,
        "stops": stops,
        "visit_order": result.visit_order,
        "skipped_stops": result.skipped_stops,
        "warnings": warnings + result.warnings,
        "rain_mmh": rain_mmh,
        "total_flooded_edges": ctx["total_flooded_edges"],
        "flooded_segments": ctx["flooded_segments"],
        "flood_areas": flood_areas,
        "route": {
            "coords": route_coords(G, result.node_path),
            "naive_coords": route_coords(G, result.naive_node_path),
            "distance_m": round(result.total_distance_m),
            "naive_distance_m": round(result.naive_distance_m),
            "time_s": round(result.total_time_s),
            "speed_kmh": speed_kmh,
            "flooded_crossed": result.flooded_crossed,
            "flooded_avoided": result.flooded_avoided,
            "itinerary": multistop.extract_itinerary(
                G, result.node_path, ctx["edge_weight_fn"]
            ),
        },
        "legs": [
            {
                "from": display(leg.from_label),
                "to": display(leg.to_label),
                "distance_m": round(leg.distance_m),
                "time_s": round(leg.time_s),
                "flooded_crossed": leg.flooded_crossed,
                "flooded_avoided": leg.flooded_avoided,
            }
            for leg in result.legs
        ],
    })


def resolve_point(point):
    """Aceita {'address': '...'} ou {'lat': .., 'lon': ..} e devolve (lat, lon)."""
    if not point:
        raise ValueError("Origem e destino são obrigatórios.")
    if "lat" in point and "lon" in point and point["lat"] is not None:
        return float(point["lat"]), float(point["lon"])
    if point.get("address"):
        return geocode_address(point["address"])
    raise ValueError("Informe um endereço ou coordenadas para origem e destino.")


# Em produção (Docker/Cloud Run) o servidor é o Gunicorn, que importa o objeto
# `app` diretamente e faz o bind em 0.0.0.0:$PORT (ver Dockerfile).
# O bloco abaixo só é usado para execução local de desenvolvimento.
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    print("\n========================================================")
    print(f" Servidor rodando em: http://127.0.0.1:{port}")
    print("========================================================\n")
    app.run(debug=False, host="127.0.0.1", port=port)
