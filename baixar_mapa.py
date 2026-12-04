"""
Gera a malha viária da região do artigo "Rain and flood informed vehicle
routing problem" (SBPO 2023) a partir de um arquivo .osm.pbf LOCAL.

Abordagem (robusta, sem depender de APIs online):
Lê o extrato do Sudeste (baixado do Geofabrik) com a biblioteca pyrosm,
recorta a bounding box da região do artigo e converte em um grafo networkx
compatível com OSMnx. Nenhuma requisição de rede é feita — resolve de vez os
erros de Overpass/cota.

Região do artigo (Seção 3/4):
    latitudes  -23.7748 a -23.2959
    longitudes -46.6807 a -46.3841

Uso:
    .venv/bin/python baixar_mapa.py

Gera 'sao_paulo.graphml', carregado pelo app.
"""

import glob
import os

import osmnx as ox
from pyrosm import OSM

GRAPH_FILE = "sao_paulo.graphml"

# Região EXATA do artigo. bounding_box do pyrosm = [oeste, sul, leste, norte].
WEST, SOUTH, EAST, NORTH = -46.6807, -23.7748, -46.3841, -23.2959
BBOX = [WEST, SOUTH, EAST, NORTH]


def find_pbf():
    """Localiza o arquivo .osm.pbf na pasta do projeto."""
    candidates = glob.glob("*.osm.pbf") + glob.glob("*.pbf")
    if not candidates:
        raise SystemExit(
            "Nenhum arquivo .pbf encontrado na pasta do projeto.\n"
            "Baixe o extrato do Sudeste do Geofabrik e coloque-o aqui."
        )
    # Usa o maior (o extrato regional costuma ser o maior arquivo).
    return max(candidates, key=os.path.getsize)


def main():
    pbf = find_pbf()
    print(f"Lendo o PBF local: {pbf}")
    print(f"Recortando a região do artigo: lon {WEST}..{EAST}, lat {SOUTH}..{NORTH}")
    print("Isso processa o arquivo localmente e pode levar alguns minutos...\n")

    # bounding_box recorta já na leitura, economizando memória/tempo.
    osm = OSM(pbf, bounding_box=BBOX)

    # 'driving' = ruas trafegáveis por carro (equivalente ao 'drive' do artigo).
    print("Extraindo a malha viária (network_type='driving')...")
    nodes, edges = osm.get_network(network_type="driving", nodes=True)
    print(f"  {len(nodes):,} nós e {len(edges):,} segmentos de rua extraídos.")

    # Converte em grafo networkx compatível com OSMnx.
    print("Construindo o grafo...")
    G = osm.to_graph(
        nodes, edges, graph_type="networkx", osmnx_compatible=True, retain_all=False
    )

    # Garante CRS e comprimentos das arestas (em metros) para o roteamento.
    G.graph.setdefault("crs", "epsg:4326")
    G = ox.distance.add_edge_lengths(G)

    ox.save_graphml(G, GRAPH_FILE)
    if os.path.exists("sao_paulo.pkl"):
        os.remove("sao_paulo.pkl")
    print(f"\nConcluído! {len(G.nodes):,} nós e {len(G.edges):,} ruas.")
    print(f"Malha salva em: {GRAPH_FILE}")


if __name__ == "__main__":
    main()
