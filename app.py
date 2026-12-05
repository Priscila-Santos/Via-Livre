import heapq
import ast
from html import escape
import json
import logging
import math
import os
import time

INICIO_APP = time.perf_counter()

import networkx as nx
import numpy as np
import pandas as pd
import requests
import streamlit as st

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
LOGGER = logging.getLogger("via_livre")
LOGGER.info("carregamento_dependencias: %.3f s", time.perf_counter() - INICIO_APP)

# ==============================================================================
# CONFIGURAÇÃO DA PÁGINA
# ==============================================================================
st.set_page_config(
    page_title="Via Livre | Rotas Acessíveis no Recife",
    layout="wide"
)

PHOTON_URL = "https://photon.komoot.io/api/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "ViaLivre/1.0 (projeto academico UFRB; roteamento acessivel)"
OPCAO_BUSCA = "Buscar outro local ou endereço..."

LIMITE_INCLINACAO_PCT = 8.33
LIMITE_RUGOSIDADE_ALERTA = 2.2
DISTANCIA_MAX_NO_M = 150.0

COR_VIA_LIVRE = "#0072B2"
COR_CONVENCIONAL = "#D55E00"
COR_ALERTA = "#E69F00"

CIDADES_CONFIG = {
    "Recife, Pernambuco, Brazil": {
        "centro": (-8.0565, -34.8920),
        "raio_m": 1300,
        "slug": "recife",
        "prob_paralelepipedo": 0.20,
        "perfil_desc": "Estudo de caso do artigo: malha costeira densa, com trechos planos, pontes e rampas.",
        "locais_sugeridos": {
            "Praça do Derby, Recife, PE": (-8.0556, -34.8981),
            "Universidade Católica de Pernambuco (UNICAP), Recife, PE": (-8.0558, -34.8878),
            "Parque Treze de Maio, Recife, PE": (-8.0582, -34.8815),
            "Hospital da Restauração, Recife, PE": (-8.0542, -34.8965),
            "Mercado da Boa Vista, Recife, PE": (-8.0628, -34.8889),
        }
    }
}

SUPERFICIE_RMS_MAP = {
    "asphalt": (0.45, 0.12),
    "concrete": (0.50, 0.15),
    "paved": (0.65, 0.20),
    "paving_stones": (1.15, 0.25),
    "sett": (2.35, 0.45),
    "cobblestone": (2.95, 0.55),
    "compacted": (1.80, 0.35),
    "unpaved": (2.60, 0.50),
    "dirt": (3.10, 0.60),
    "gravel": (2.85, 0.55)
}

SUPERFICIE_ALIAS = {
    "fine_gravel": "gravel",
    "pebblestone": "gravel",
    "ground": "dirt",
    "earth": "dirt",
    "mud": "dirt",
    "grass": "unpaved",
    "sand": "unpaved",
    "unhewn_cobblestone": "cobblestone",
    "bricks": "paving_stones",
    "brick": "paving_stones",
}

def registrar_tempo(etapa, inicio, **detalhes):
    duracao = time.perf_counter() - inicio
    contexto = ", ".join(f"{chave}={valor}" for chave, valor in detalhes.items())
    LOGGER.info("%s: %.3f s%s", etapa, duracao, f" ({contexto})" if contexto else "")
    return duracao

# ==============================================================================
# MÓDULO 1: EXTRAÇÃO GEOESPACIAL E MODELAGEM FÍSICA (SISTEMA INTERNACIONAL)
# ==============================================================================

def distancia_haversine(lat1, lon1, lat2, lon2):
    """Calcula a distância geodésica em metros (SI) entre duas coordenadas."""
    R = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2)**2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))

def normalizar_superficie(valor):
    """Normaliza a tag surface do OpenStreetMap para uma classe presente na tabela de rugosidade."""
    if isinstance(valor, list):
        valor = valor[0] if valor else None
    if not isinstance(valor, str):
        return None
    base = valor.split(":")[0].strip().lower()
    base = SUPERFICIE_ALIAS.get(base, base)
    return base if base in SUPERFICIE_RMS_MAP else None

@st.cache_data(show_spinner=False)
def geocodificar_endereco(endereco, fallback_coords):
    """Converte endereço textual em coordenadas geográficas via OpenStreetMap."""
    inicio = time.perf_counter()
    try:
        resp = requests.get(
            NOMINATIM_URL,
            params={"q": endereco, "format": "jsonv2", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=6
        )
        resp.raise_for_status()
        resultados = resp.json()
        if not resultados:
            raise ValueError("Endereço não encontrado")
        resultado = ((float(resultados[0]["lat"]), float(resultados[0]["lon"])), True)
    except Exception as erro:
        LOGGER.warning("Geocodificação OSM falhou: %s", type(erro).__name__)
        resultado = (fallback_coords, False)
    registrar_tempo("geocodificacao", inicio, encontrado=resultado[1])
    return resultado

@st.cache_data(show_spinner=False, ttl=3600)
def buscar_candidatos(consulta, lat, lon, raio_max_m):
    """Busca até cinco locais candidatos por texto livre, restritos ao entorno da cidade (Photon/OpenStreetMap)."""
    inicio = time.perf_counter()
    try:
        resp = requests.get(
            PHOTON_URL,
            params={"q": consulta, "lat": lat, "lon": lon, "limit": 10},
            headers={"User-Agent": USER_AGENT},
            timeout=6
        )
        resp.raise_for_status()
        itens = resp.json().get("features", [])
    except Exception as erro:
        LOGGER.warning("Busca Photon falhou: %s", type(erro).__name__)
        registrar_tempo("geocodificacao_photon", inicio, resultados=0)
        return None

    candidatos, vistos = [], set()
    for item in itens:
        try:
            lon_f, lat_f = item["geometry"]["coordinates"]
        except (KeyError, ValueError, TypeError):
            continue
        if distancia_haversine(lat, lon, lat_f, lon_f) > raio_max_m:
            continue
        props = item.get("properties", {})
        partes = []
        for chave in ("name", "street", "district", "locality", "city"):
            texto = props.get(chave)
            if texto and texto not in partes:
                partes.append(str(texto))
        rotulo = ", ".join(partes) if partes else "Local sem nome"
        if props.get("housenumber"):
            rotulo = f"{rotulo}, nº {props['housenumber']}"
        if rotulo in vistos:
            continue
        vistos.add(rotulo)
        candidatos.append((rotulo, (float(lat_f), float(lon_f))))
        if len(candidatos) == 5:
            break
    registrar_tempo("geocodificacao_photon", inicio, resultados=len(candidatos))
    return candidatos

def _gerar_malha_fallback(centro, seed_str):
    """Gera malha de demonstração caso o grafo OSM pré-processado esteja ausente."""
    G_grid = nx.MultiDiGraph(crs="epsg:4326")
    lat0, lon0 = centro
    passo = 0.0009
    n = 8
    rng = np.random.default_rng(sum(ord(c) for c in seed_str))

    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            nid = (i + n) * (2 * n + 1) + (j + n)
            G_grid.add_node(nid, y=lat0 + i * passo, x=lon0 + j * passo)

    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            u = (i + n) * (2 * n + 1) + (j + n)
            for di, dj in [(1, 0), (-1, 0), (0, 1), (0, -1)]:
                ni, nj = i + di, j + dj
                if -n <= ni <= n and -n <= nj <= n:
                    v = (ni + n) * (2 * n + 1) + (nj + n)
                    dist = distancia_haversine(
                        G_grid.nodes[u]["y"], G_grid.nodes[u]["x"],
                        G_grid.nodes[v]["y"], G_grid.nodes[v]["x"]
                    )
                    rua = f"Rua Setor {abs(i)+1}" if di == 0 else f"Avenida Transversal {abs(j)+1}"
                    if rng.random() > 0.08:
                        G_grid.add_edge(u, v, key=0, length=dist, name=rua)
    return G_grid

def adicionar_elevacao_real(G, seed_str, arquivo_elev):
    """Carrega elevações locais; usa um modelo determinístico se não houver dados pré-processados."""
    inicio = time.perf_counter()
    nos = list(G.nodes(data=True))

    if nos and all("elevation" in dados for _, dados in nos):
        fonte = G.graph.get("elevation_source", "Altimetria pré-processada local")
        if fonte == "Altimetria sintetica parametrizada (local)":
            fonte = "Altimetria sintética parametrizada (local)"
        real = str(G.graph.get("elevation_real", "false")).lower() in {"true", "1"}
        registrar_tempo("carregamento_elevacao", inicio, fonte=fonte, nos=len(nos))
        return fonte, real

    if arquivo_elev and os.path.exists(arquivo_elev):
        try:
            with open(arquivo_elev, "r", encoding="utf-8") as f:
                salvo = json.load(f)
            if all(str(n) in salvo for n, _ in nos):
                for n, _ in nos:
                    G.nodes[n]["elevation"] = float(salvo[str(n)])
                G.graph["elevation_source"] = "SRTM via Open-Elevation (cache local)"
                G.graph["elevation_real"] = "true"
                registrar_tempo("carregamento_elevacao", inicio, fonte="cache local", nos=len(nos))
                return G.graph["elevation_source"], True
        except (OSError, ValueError, TypeError) as erro:
            LOGGER.warning("Cache local de elevação inválido: %s", type(erro).__name__)

    rng = np.random.default_rng(sum(ord(c) for c in seed_str))
    for node_id, dados in nos:
        dados["elevation"] = round(
            float(
                15.0
                + 18.0 * math.sin(dados["y"] * 900.0) * math.cos(dados["x"] * 900.0)
                + rng.normal(0, 0.3)
            ),
            2
        )

    fonte_dados = "Altimetria sintética parametrizada (local)"
    G.graph["elevation_source"] = fonte_dados
    G.graph["elevation_real"] = "false"
    registrar_tempo("carregamento_elevacao", inicio, fonte=fonte_dados, nos=len(nos))
    return fonte_dados, False

def normalizar_atributos_graphml(G):
    """Converte tipos de coordenadas, métricas e tags serializadas no GraphML."""
    for _, dados in G.nodes(data=True):
        for chave in ("x", "y", "elevation"):
            if chave in dados:
                dados[chave] = float(dados[chave])

    atributos_lista = ("osmid", "highway", "name", "surface", "smoothness", "incline", "wheelchair", "kerb")
    for _, _, _, dados in G.edges(keys=True, data=True):
        if "length" in dados:
            dados["length"] = float(dados["length"])
        for chave in atributos_lista:
            valor = dados.get(chave)
            if isinstance(valor, str) and valor.startswith("["):
                try:
                    dados[chave] = ast.literal_eval(valor)
                except (SyntaxError, ValueError):
                    LOGGER.warning("Atributo %s inválido no GraphML", chave)

@st.cache_resource(show_spinner="Carregando malha viária da cidade...")
def carregar_grafo_cidade(cidade_nome):
    """Constrói e enriquece o multigrafo direcionado da malha viária do município."""
    inicio_grafo = time.perf_counter()
    cfg = CIDADES_CONFIG[cidade_nome]
    diretorio_cache = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_mapas")
    os.makedirs(diretorio_cache, exist_ok=True)
    slug = cfg["slug"]
    arquivo_cache = os.path.join(diretorio_cache, f"{slug}.graphml")
    arquivo_elev = os.path.join(diretorio_cache, f"{slug}_elevacao.json")

    G = None
    fonte_osm = ""
    malha_real = True

    if os.path.exists(arquivo_cache):
        inicio_cache = time.perf_counter()
        try:
            G = nx.read_graphml(arquivo_cache, node_type=int)
            normalizar_atributos_graphml(G)
            fonte_osm = "OpenStreetMap (grafo pré-processado local)"
            registrar_tempo(
                "carregamento_grafo_cache",
                inicio_cache,
                vertices=G.number_of_nodes(),
                arestas=G.number_of_edges()
            )
        except (OSError, ValueError, nx.NetworkXError) as erro:
            LOGGER.error("Não foi possível carregar o grafo local: %s", type(erro).__name__)
            G = None

    if G is None:
        G = _gerar_malha_fallback(cfg["centro"], cidade_nome)
        fonte_osm = "Malha urbana parametrizada"
        malha_real = False
        LOGGER.error("Grafo OSM pré-processado ausente; usando malha sintética de demonstração")

    fonte_elev, elevacao_real = adicionar_elevacao_real(
        G, cidade_nome, arquivo_elev if malha_real else None
    )
    rng = np.random.default_rng(42)
    registros = []

    for u, v, k, data in G.edges(keys=True, data=True):
        d = max(float(data.get("length", 5.0)), 1.0)
        delta_h = abs(G.nodes[v].get("elevation", 0.0) - G.nodes[u].get("elevation", 0.0))
        inclinacao_pct = min((delta_h / max(d, 20.0)) * 100.0, 25.0)
        inclinacao_rad = math.atan(inclinacao_pct / 100.0)

        superficie_osm = normalizar_superficie(data.get("surface"))
        if superficie_osm:
            superficie = superficie_osm
        else:
            superficie = "sett" if rng.random() < cfg["prob_paralelepipedo"] else "asphalt"

        media_rms, std_rms = SUPERFICIE_RMS_MAP[superficie]
        rms_az = max(0.15, float(rng.normal(media_rms, std_rms)))

        if inclinacao_pct > 12.0 or rms_az > 3.1:
            classe = 3
        elif inclinacao_pct > LIMITE_INCLINACAO_PCT:
            classe = 2
        elif rms_az > 1.5:
            classe = 1
        else:
            classe = 0

        escada = "steps" in str(data.get("highway", ""))

        data["inclinacao_pct"] = round(inclinacao_pct, 2)
        data["inclinacao_rad"] = round(inclinacao_rad, 4)
        data["rms_az_ms2"] = round(rms_az, 4)
        data["superficie"] = superficie
        data["superficie_osm"] = bool(superficie_osm)
        data["escada"] = escada
        data["classe"] = classe

        registros.append({
            "comprimento_m": round(d, 2),
            "rms_az_ms2": round(rms_az, 4),
            "inclinacao_rad": round(inclinacao_rad, 4),
            "inclinacao_pct": round(inclinacao_pct, 2),
            "classe": classe,
            "superficie_osm": bool(superficie_osm),
            "escada": escada
        })

    df = pd.DataFrame(registros)
    qualidade = {
        "malha_real": malha_real,
        "elevacao_real": elevacao_real,
        "pct_superficie_osm": float(df["superficie_osm"].mean() * 100.0) if len(df) else 0.0,
        "pct_escadas": float(df["escada"].mean() * 100.0) if len(df) else 0.0,
    }
    registrar_tempo(
        "carregamento_grafo_total",
        inicio_grafo,
        fonte=fonte_osm,
        vertices=G.number_of_nodes(),
        arestas=G.number_of_edges()
    )
    return G, df, f"{fonte_osm} + {fonte_elev}", qualidade

# ==============================================================================
# MÓDULO 2: ALGORITMOS EM GRAFOS (A* E DIJKSTRA COM MIN-HEAP)
# ==============================================================================

def atualizar_pesos_dinamicos(G, alpha, beta, bloqueio_coords=None):
    """Aplica a função de custo multiobjetivo w(e), restrições rígidas e bloqueios dinâmicos às arestas."""
    for u, v, k, data in G.edges(keys=True, data=True):
        d = float(data.get("length", 10.0))
        pen_inc = data["inclinacao_pct"] / LIMITE_INCLINACAO_PCT
        pen_rug = data["rms_az_ms2"] / 1.5
        classe = data["classe"]

        bloqueada = False
        if bloqueio_coords:
            lat_u, lon_u = G.nodes[u]["y"], G.nodes[u]["x"]
            lat_v, lon_v = G.nodes[v]["y"], G.nodes[v]["x"]
            dist_u = distancia_haversine(bloqueio_coords[0], bloqueio_coords[1], lat_u, lon_u)
            dist_v = distancia_haversine(bloqueio_coords[0], bloqueio_coords[1], lat_v, lon_v)
            if min(dist_u, dist_v) <= 35.0:
                bloqueada = True

        data["bloqueada"] = bloqueada
        if bloqueada or data.get("escada", False):
            data["peso_acessivel"] = float("inf")
        elif classe == 3:
            data["peso_acessivel"] = d * 60.0
        else:
            data["peso_acessivel"] = d * (1.0 + alpha * pen_inc + beta * pen_rug)

def busca_min_heap(G, origem, destino, atributo_peso="peso_acessivel", usar_heuristica=True):
    """Executa busca A* ou Dijkstra utilizando fila de prioridade binária (Min-Heap)."""
    t0 = time.perf_counter()
    algoritmo = "A*" if usar_heuristica else "Dijkstra"
    fila = [(0.0, origem)]
    veio_de = {}
    custo_g = {no: float("inf") for no in G.nodes}
    custo_g[origem] = 0.0
    fechados = set()
    nos_expandidos = 0
    lat_dest, lon_dest = G.nodes[destino]["y"], G.nodes[destino]["x"]

    while fila:
        _, atual = heapq.heappop(fila)
        if atual in fechados:
            continue
        fechados.add(atual)
        nos_expandidos += 1

        if atual == destino:
            caminho = []
            while atual in veio_de:
                caminho.append(atual)
                atual = veio_de[atual]
            caminho.append(origem)
            tempo_ms = (time.perf_counter() - t0) * 1000.0
            LOGGER.info(
                "calculo_rota: %.3f ms (algoritmo=%s, vertices_expandidos=%s)",
                tempo_ms,
                algoritmo,
                nos_expandidos
            )
            return caminho[::-1], custo_g[destino], nos_expandidos, tempo_ms

        for vizinho in G.neighbors(atual):
            if vizinho in fechados:
                continue
            arestas = G.get_edge_data(atual, vizinho)
            peso_aresta = min(float(attr.get(atributo_peso, attr.get("length", 1.0))) for attr in arestas.values())
            if math.isinf(peso_aresta):
                continue

            tentativa_g = custo_g[atual] + peso_aresta
            if tentativa_g < custo_g[vizinho]:
                veio_de[vizinho] = atual
                custo_g[vizinho] = tentativa_g
                h = distancia_haversine(G.nodes[vizinho]["y"], G.nodes[vizinho]["x"], lat_dest, lon_dest) if usar_heuristica else 0.0
                heapq.heappush(fila, (tentativa_g + h, vizinho))

    tempo_ms = (time.perf_counter() - t0) * 1000.0
    LOGGER.info(
        "calculo_rota_sem_caminho: %.3f ms (algoritmo=%s, vertices_expandidos=%s)",
        tempo_ms,
        algoritmo,
        nos_expandidos
    )
    return [], float("inf"), nos_expandidos, tempo_ms

def analisar_rota(G, caminho, atributo_selecao="peso_acessivel"):
    """Extrai métricas físicas (SI), alertas normativos e perfil longitudinal da rota."""
    if len(caminho) < 2:
        return 0.0, 0.0, 0.0, [], [], {}
    dist_total, soma_rms, max_inc = 0.0, 0.0, 0.0
    alertas = []
    perfil_trechos = []
    pontos_bloqueaveis = {}
    dist_acumulada = 0.0

    for idx, (u, v) in enumerate(zip(caminho[:-1], caminho[1:]), start=1):
        melhor_aresta = min(
            G.get_edge_data(u, v).values(),
            key=lambda a: float(a.get(atributo_selecao, a.get("length", 1.0)))
        )
        comp = float(melhor_aresta.get("length", 0.0))
        rms = float(melhor_aresta.get("rms_az_ms2", 0.0))
        inc = float(melhor_aresta.get("inclinacao_pct", 0.0))
        nome_rua = melhor_aresta.get("name", "Via sem nome")
        if isinstance(nome_rua, list):
            nome_rua = nome_rua[0]

        dist_total += comp
        dist_acumulada += comp
        soma_rms += rms * comp
        max_inc = max(max_inc, inc)

        if 1 < idx < len(caminho) - 1:
            rotulo_ponto = f"Trecho {idx}: {nome_rua} ({round(dist_acumulada)} m)"
            pontos_bloqueaveis[rotulo_ponto] = (G.nodes[u]["y"], G.nodes[u]["x"])

        perfil_trechos.append({
            "Distância (m)": round(dist_acumulada, 0),
            "Inclinação (%)": inc,
            "Rugosidade (m/s²)": rms
        })

        if inc > LIMITE_INCLINACAO_PCT or rms > LIMITE_RUGOSIDADE_ALERTA:
            motivo = (
                f"inclinação de {inc:.1f}% (acima de 8,33% da NBR 9050)"
                if inc > LIMITE_INCLINACAO_PCT
                else f"piso irregular ({rms:.2f} m/s²)"
            )
            alertas.append({
                "coord": (G.nodes[u]["y"], G.nodes[u]["x"]),
                "rua": nome_rua,
                "motivo": motivo
            })

    rms_medio = soma_rms / dist_total if dist_total > 0 else 0.0
    return dist_total, rms_medio, max_inc, alertas, perfil_trechos, pontos_bloqueaveis

def usa_escada(G, caminho):
    """Indica se alguma aresta do caminho corresponde a escada."""
    for u, v in zip(caminho[:-1], caminho[1:]):
        if all(a.get("escada", False) for a in G.get_edge_data(u, v).values()):
            return True
    return False

def itinerario_textual(G, caminho):
    """Gera o itinerário da rota em texto, agrupando trechos consecutivos da mesma via."""
    trechos = []
    for u, v in zip(caminho[:-1], caminho[1:]):
        aresta = min(
            G.get_edge_data(u, v).values(),
            key=lambda a: float(a.get("peso_acessivel", a.get("length", 1.0)))
        )
        nome = aresta.get("name", "via sem nome")
        if isinstance(nome, list):
            nome = nome[0]
        nome = str(nome)
        comp = float(aresta.get("length", 0.0))
        if trechos and trechos[-1][0] == nome:
            trechos[-1][1] += comp
        else:
            trechos.append([nome, comp])
    return [f"{i}. {nome}: {comp:.0f} m" for i, (nome, comp) in enumerate(trechos, start=1)]

def no_mais_proximo(G, coords):
    """Retorna o nó mais próximo da coordenada e a distância até ele em metros."""
    no = min(
        G.nodes,
        key=lambda n: distancia_haversine(coords[0], coords[1], G.nodes[n]["y"], G.nodes[n]["x"])
    )
    distancia = distancia_haversine(coords[0], coords[1], G.nodes[no]["y"], G.nodes[no]["x"])
    return no, distancia

def coordenadas_aresta(G, u, v, dados):
    """Converte a geometria WKT do GraphML para uma sequência latitude/longitude."""
    geometria = dados.get("geometry")
    if isinstance(geometria, str) and geometria.startswith("LINESTRING"):
        try:
            conteudo = geometria.rsplit("(", 1)[1].rsplit(")", 1)[0]
            return [
                (float(par.split()[1]), float(par.split()[0]))
                for par in conteudo.split(",")
            ]
        except (IndexError, ValueError):
            LOGGER.warning("Geometria WKT inválida na aresta %s-%s; usando coordenadas dos nós", u, v)
    return [
        (float(G.nodes[u]["y"]), float(G.nodes[u]["x"])),
        (float(G.nodes[v]["y"]), float(G.nodes[v]["x"]))
    ]

def gerar_mapa_svg(G, rota_curta, rota_acessivel, origem, destino, alertas, bloqueio, rotulo_origem, rotulo_destino):
    """Desenha a malha local e as rotas em SVG, sem tiles ou bibliotecas de mapas externas."""
    nos_rota = rota_curta + rota_acessivel
    latitudes = [float(G.nodes[n]["y"]) for n in nos_rota]
    longitudes = [float(G.nodes[n]["x"]) for n in nos_rota]
    margem = 0.0015
    lat_min, lat_max = min(latitudes) - margem, max(latitudes) + margem
    lon_min, lon_max = min(longitudes) - margem, max(longitudes) + margem
    largura, altura = 1000.0, 560.0
    fator_lon = math.cos(math.radians((lat_min + lat_max) / 2.0))
    escala = min(
        largura / max((lon_max - lon_min) * fator_lon, 1e-9),
        altura / max(lat_max - lat_min, 1e-9)
    )
    desloc_x = (largura - (lon_max - lon_min) * fator_lon * escala) / 2.0
    desloc_y = (altura - (lat_max - lat_min) * escala) / 2.0

    def projetar(ponto):
        lat, lon = ponto
        x = desloc_x + (lon - lon_min) * fator_lon * escala
        y = desloc_y + (lat_max - lat) * escala
        return x, y

    def linha_svg(pontos, cor, espessura, tracejada=False):
        coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in (projetar(p) for p in pontos))
        tracado = ' stroke-dasharray="8 8"' if tracejada else ""
        return (
            f'<polyline points="{coords}" fill="none" stroke="{cor}" '
            f'stroke-width="{espessura}" stroke-linecap="round" stroke-linejoin="round"{tracado}/>'
        )

    ruas_svg = []
    arestas_vistas = set()
    for u, v, _, dados in G.edges(keys=True, data=True):
        chave = (u, v) if u <= v else (v, u)
        if chave in arestas_vistas:
            continue
        arestas_vistas.add(chave)
        pontos = coordenadas_aresta(G, u, v, dados)
        xs = [p[1] for p in pontos]
        ys = [p[0] for p in pontos]
        if max(xs) < lon_min or min(xs) > lon_max or max(ys) < lat_min or min(ys) > lat_max:
            continue
        ruas_svg.append(linha_svg(pontos, "#9AA0A6", 1.5))

    alertas_svg = "".join(
        f'<circle cx="{projetar(alerta["coord"])[0]:.1f}" cy="{projetar(alerta["coord"])[1]:.1f}" '
        f'r="6" fill="{COR_ALERTA}" stroke="#222" stroke-width="1"/>'
        for alerta in alertas[:8]
    )
    bloqueio_svg = ""
    if bloqueio:
        x, y = projetar(bloqueio)
        bloqueio_svg = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" fill="#D62728" stroke="white" stroke-width="2"/>'

    x_origem, y_origem = projetar(origem)
    x_destino, y_destino = projetar(destino)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {largura:.0f} {altura:.0f}" '
        'width="100%" height="500" role="img" aria-label="Malha viária e comparação de rotas no Recife">'
        f'<rect width="{largura:.0f}" height="{altura:.0f}" fill="#F5F7F9"/>'
        f'{"".join(ruas_svg)}'
        f'{linha_svg([(G.nodes[n]["y"], G.nodes[n]["x"]) for n in rota_curta], COR_CONVENCIONAL, 4, True)}'
        f'{linha_svg([(G.nodes[n]["y"], G.nodes[n]["x"]) for n in rota_acessivel], COR_VIA_LIVRE, 6)}'
        f'{alertas_svg}{bloqueio_svg}'
        f'<circle cx="{x_origem:.1f}" cy="{y_origem:.1f}" r="8" fill="#2878B5" stroke="white" stroke-width="2"/>'
        f'<circle cx="{x_destino:.1f}" cy="{y_destino:.1f}" r="8" fill="#2E8B57" stroke="white" stroke-width="2"/>'
        f'<text x="{x_origem + 11:.1f}" y="{y_origem - 10:.1f}" font-size="14" fill="#222">{escape(rotulo_origem)}</text>'
        f'<text x="{x_destino + 11:.1f}" y="{y_destino - 10:.1f}" font-size="14" fill="#222">{escape(rotulo_destino)}</text>'
        "</svg>"
    )
    return svg, len(ruas_svg)

def executar_experimento(G_base, alpha, beta, n_pares, semente):
    """Executa comparação reprodutível entre rota curta e rota acessível, e entre A* e Dijkstra, em pares aleatórios."""
    G = G_base.copy()
    atualizar_pesos_dinamicos(G, alpha, beta)
    rng = np.random.default_rng(int(semente))
    nos = list(G.nodes)
    linhas = []
    sem_rota_acessivel = 0
    tentativas = 0

    while len(linhas) < n_pares and tentativas < n_pares * 40:
        tentativas += 1
        i, j = rng.choice(len(nos), 2, replace=False)
        o, d = nos[int(i)], nos[int(j)]
        linha_reta = distancia_haversine(G.nodes[o]["y"], G.nodes[o]["x"], G.nodes[d]["y"], G.nodes[d]["x"])
        if linha_reta < 300.0:
            continue

        rota_c, _, _, _ = busca_min_heap(G, o, d, "length", True)
        if not rota_c:
            continue
        rota_a, custo_a, nos_a, tempo_a = busca_min_heap(G, o, d, "peso_acessivel", True)
        if not rota_a:
            sem_rota_acessivel += 1
            continue
        rota_d, custo_d, nos_d, tempo_d = busca_min_heap(G, o, d, "peso_acessivel", False)

        dist_c, rms_c, inc_c, _, _, _ = analisar_rota(G, rota_c, "length")
        dist_a, rms_a, inc_a, _, _, _ = analisar_rota(G, rota_a, "peso_acessivel")

        linhas.append({
            "Par": len(linhas) + 1,
            "Linha reta (m)": round(linha_reta, 1),
            "Distância rota curta (m)": round(dist_c, 1),
            "Distância rota acessível (m)": round(dist_a, 1),
            "Acréscimo de distância (%)": round((dist_a - dist_c) / dist_c * 100.0, 2) if dist_c > 0 else 0.0,
            "Inclinação máx. curta (%)": round(inc_c, 2),
            "Inclinação máx. acessível (%)": round(inc_a, 2),
            "RMS médio curta (m/s²)": round(rms_c, 3),
            "RMS médio acessível (m/s²)": round(rms_a, 3),
            "Rota curta usa escada": usa_escada(G, rota_c),
            "Rotas diferem": rota_c != rota_a,
            "Nós expandidos A*": nos_a,
            "Nós expandidos Dijkstra": nos_d,
            "Tempo A* (ms)": round(tempo_a, 3),
            "Tempo Dijkstra (ms)": round(tempo_d, 3),
            "Custos idênticos": math.isclose(custo_a, custo_d, rel_tol=1e-9, abs_tol=1e-6),
        })

    df = pd.DataFrame(linhas)
    if df.empty:
        return df, {}

    reducao_nos = (1.0 - df["Nós expandidos A*"] / df["Nós expandidos Dijkstra"]) * 100.0
    resumo = {
        "Pares avaliados": int(len(df)),
        "Pares sem rota acessível (descartados)": int(sem_rota_acessivel),
        "Rotas curtas que usam escada (%)": round(float(df["Rota curta usa escada"].mean() * 100.0), 1),
        "Pares com rota acessível distinta da curta (%)": round(float(df["Rotas diferem"].mean() * 100.0), 1),
        "Acréscimo médio de distância (%)": round(float(df["Acréscimo de distância (%)"].mean()), 2),
        "Acréscimo mediano de distância (%)": round(float(df["Acréscimo de distância (%)"].median()), 2),
        "Inclinação máx. média, rota curta (%)": round(float(df["Inclinação máx. curta (%)"].mean()), 2),
        "Inclinação máx. média, rota acessível (%)": round(float(df["Inclinação máx. acessível (%)"].mean()), 2),
        "RMS médio, rota curta (m/s²)": round(float(df["RMS médio curta (m/s²)"].mean()), 3),
        "RMS médio, rota acessível (m/s²)": round(float(df["RMS médio acessível (m/s²)"].mean()), 3),
        "Nós expandidos, mediana A*": float(df["Nós expandidos A*"].median()),
        "Nós expandidos, mediana Dijkstra": float(df["Nós expandidos Dijkstra"].median()),
        "Redução média de nós expandidos pelo A* (%)": round(float(reducao_nos.mean()), 1),
        "Tempo mediano A* (ms)": round(float(df["Tempo A* (ms)"].median()), 3),
        "Tempo mediano Dijkstra (ms)": round(float(df["Tempo Dijkstra (ms)"].median()), 3),
        "Pares com custo idêntico entre A* e Dijkstra": f"{int(df['Custos idênticos'].sum())} de {len(df)}",
    }
    return df, resumo

# ==============================================================================
# INTERFACE DE NAVEGAÇÃO E ANÁLISE (STREAMLIT)
# ==============================================================================

def seletor_de_ponto(titulo, chave, cidade_nome, cfg, indice_padrao):
    """Renderiza o seletor de ponto (sugestões ou busca por texto) e retorna rótulo, coordenadas e validade."""
    sufixo = "".join(c if c.isalnum() else "_" for c in cidade_nome.lower())[:20]
    sugestoes = list(cfg["locais_sugeridos"].keys())
    escolha = st.selectbox(titulo, sugestoes + [OPCAO_BUSCA], index=indice_padrao, key=f"sel_{chave}_{sufixo}")

    if escolha != OPCAO_BUSCA:
        return escolha, cfg["locais_sugeridos"][escolha], True

    padrao = sugestoes[indice_padrao]
    consulta = st.text_input(
        "Nome do local ou endereço",
        key=f"txt_{chave}_{sufixo}",
        placeholder="Ex.: Rua da Matriz",
        help="Digite o nome e pressione Enter para listar os resultados próximos."
    ).strip()

    if not consulta:
        st.caption("Aguardando o texto da busca. Enquanto isso, é usado o local sugerido padrão.")
        return padrao, cfg["locais_sugeridos"][padrao], True

    candidatos = buscar_candidatos(consulta, cfg["centro"][0], cfg["centro"][1], cfg["raio_m"] + 500.0)
    if candidatos:
        rotulos = [c[0] for c in candidatos]
        selecionado = st.selectbox("Resultados encontrados", rotulos, key=f"res_{chave}_{sufixo}")
        return selecionado, dict(candidatos)[selecionado], True

    coords, ok = geocodificar_endereco(consulta, cfg["centro"])
    return consulta, coords, ok

st.title("Via Livre — Rotas Acessíveis no Recife")
st.markdown(
    "Rotas urbanas para pessoas que utilizam cadeira de rodas, calculadas a partir da **malha e do tipo de piso do OpenStreetMap**, "
    "de **altimetria sintética parametrizada localmente**, da **norma ABNT NBR 9050** e do **algoritmo A\\* com fila de prioridade (Min-Heap)**."
)

with st.sidebar:
    st.subheader("1. Estudo de caso")
    cidade = "Recife, Pernambuco, Brazil"
    cfg = CIDADES_CONFIG[cidade]
    st.caption("Recife, Pernambuco")
    st.caption(cfg["perfil_desc"])

    st.subheader("2. Trajeto")
    end_origem_label, orig_coords, ok_orig = seletor_de_ponto("Origem", "origem", cidade, cfg, 0)
    end_destino_label, dest_coords, ok_dest = seletor_de_ponto("Destino", "destino", cidade, cfg, 1)

    st.subheader("3. Perfil de mobilidade")
    perfil = st.radio(
        "Tipo de cadeira de rodas",
        ["Manual (evita ladeiras íngremes)", "Motorizada (evita piso irregular)"]
    )
    alpha_def, beta_def = (3.5, 2.0) if "Manual" in perfil else (1.2, 3.5)

    with st.expander("Ajustes avançados"):
        alpha = st.slider(
            "Sensibilidade a ladeiras (α)", 0.5, 5.0, alpha_def, 0.1,
            help="Quanto maior, mais a rota evita inclinações próximas ou acima de 8,33% (limite da NBR 9050)."
        )
        beta = st.slider(
            "Sensibilidade a piso irregular (β)", 0.5, 5.0, beta_def, 0.1,
            help="Quanto maior, mais a rota evita pisos que causam vibração, como paralelepípedo."
        )
        limite_desvio_pct = st.slider(
            "Aviso quando o desvio exceder (%)", 10, 100, 35, 5,
            help="Exibe um aviso quando a rota acessível for mais longa que a rota curta acima deste percentual."
        )

G_base, df_arestas, fonte_dados, qualidade = carregar_grafo_cidade(cidade)
G = G_base.copy()

if not ok_orig or not ok_dest:
    st.warning("O endereço digitado não foi localizado com precisão no OpenStreetMap; foi usada uma referência próxima ao centro da cidade.")

if not qualidade["malha_real"]:
    st.error("O grafo OSM pré-processado não pôde ser carregado. A grade exibida é apenas uma demonstração e não representa ruas reais.")
if not qualidade["elevacao_real"]:
    st.warning("A altimetria é sintética e parametrizada localmente; não representa medições do terreno (SRTM).")

no_origem, dist_no_o = no_mais_proximo(G, orig_coords)
no_destino, dist_no_d = no_mais_proximo(G, dest_coords)

if max(dist_no_o, dist_no_d) > DISTANCIA_MAX_NO_M:
    st.warning(
        f"Um dos pontos está a {max(dist_no_o, dist_no_d):.0f} m da malha viária carregada. "
        "A rota parte do cruzamento mais próximo dentro da área analisada."
    )

if no_origem == no_destino:
    st.info("Origem e destino correspondem ao mesmo ponto da malha. Selecione locais diferentes.")
    st.stop()

rota_curta, _, _, _ = busca_min_heap(G, no_origem, no_destino, atributo_peso="length", usar_heuristica=True)
dist_curta, rms_curta, inc_curta, _, perfil_curta, pontos_rota_curta = analisar_rota(G, rota_curta, "length")

with st.sidebar:
    st.subheader("4. Interdição no trajeto")
    opcoes_bloqueio = ["Nenhuma interdição"] + list(pontos_rota_curta.keys())
    local_bloqueado = st.selectbox(
        "Simular obra ou bloqueio em um trecho da rota",
        opcoes_bloqueio,
        help="Interdita o trecho escolhido e recalcula a rota acessível. A interdição é uma simulação e não é armazenada."
    )

ponto_bloqueio = pontos_rota_curta.get(local_bloqueado)

atualizar_pesos_dinamicos(G, alpha, beta, bloqueio_coords=ponto_bloqueio)
rota_astar, custo_astar, nos_astar, tempo_astar = busca_min_heap(G, no_origem, no_destino, "peso_acessivel", usar_heuristica=True)
rota_dijk, custo_dijk, nos_dijk, tempo_dijk = busca_min_heap(G, no_origem, no_destino, "peso_acessivel", usar_heuristica=False)

if not rota_astar:
    st.error("Não existe caminho contínuo entre os pontos sem atravessar escadas ou o trecho interditado. Escolha outro trecho, outro destino ou remova a interdição.")
    st.stop()

dist_acess, rms_acess, inc_acess, alertas_rota, perfil_acess, _ = analisar_rota(G, rota_astar, "peso_acessivel")

st.caption(
    f"**Base cartográfica:** {fonte_dados} | **Grafo:** |V| = {G.number_of_nodes()} vértices, |E| = {G.number_of_edges()} arestas"
)

if dist_curta > 0 and dist_acess > 0:
    acrescimo_pct = ((dist_acess - dist_curta) / dist_curta) * 100.0
    if acrescimo_pct > limite_desvio_pct:
        st.warning(
            f"**Desvio acima do limite definido:** a rota acessível é **{acrescimo_pct:.1f}% mais longa** "
            f"({dist_acess:.0f} m contra {dist_curta:.0f} m da rota curta). Verifique se o esforço físico ou a autonomia da bateria "
            f"comportam o percurso, ou reduza as sensibilidades α e β nos ajustes avançados."
        )

c1, c2, c3, c4 = st.columns(4)
c1.metric("Distância da rota acessível", f"{dist_acess:.0f} m", f"{dist_acess - dist_curta:+.0f} m vs. rota curta", delta_color="inverse")
c2.metric("Vibração média (RMS)", f"{rms_acess:.2f} m/s²", f"{rms_acess - rms_curta:+.2f} m/s² vs. rota curta", delta_color="inverse")
c3.metric("Inclinação máxima", f"{inc_acess:.1f} %", f"{inc_acess - inc_curta:+.1f} p.p. vs. rota curta", delta_color="inverse")
c4.metric("Trechos com alerta", f"{len(alertas_rota)}", f"{len(alertas_rota)} de {max(len(rota_astar) - 1, 1)} trechos", delta_color="off")

secao_analise = st.selectbox(
    "Seção da análise",
    ["Mapa e rota", "Comparativo", "Algoritmos", "Experimento", "Dados e limitações"]
)

if secao_analise == "Mapa e rota":
    col_mapa, col_dados = st.columns([1.5, 1.0])

    with col_mapa:
        inicio_mapa = time.perf_counter()
        html_mapa, ruas_mapa = gerar_mapa_svg(
            G,
            rota_curta,
            rota_astar,
            orig_coords,
            dest_coords,
            alertas_rota,
            ponto_bloqueio,
            end_origem_label,
            end_destino_label
        )
        registrar_tempo("geracao_mapa", inicio_mapa, ruas_contexto=ruas_mapa)
        st.html(html_mapa)
        st.caption(
            "Linha contínua azul: rota Via Livre (mais acessível). Linha tracejada laranja: rota convencional (menor distância). "
            "Malha viária local e dados: © colaboradores do OpenStreetMap."
        )

    with col_dados:
        st.subheader("Alertas ao longo do percurso")
        if alertas_rota:
            for al in alertas_rota[:5]:
                st.warning(f"**{al['rua']}**: {al['motivo']}")
            if len(alertas_rota) > 5:
                st.caption(f"Outros {len(alertas_rota) - 5} trechos com alerta na rota.")
        else:
            st.success("Nenhum trecho com inclinação ou piso acima dos limites adotados na rota acessível.")

        with st.expander("Itinerário em texto", expanded=False):
            for linha in itinerario_textual(G, rota_astar):
                st.write(linha)

if secao_analise == "Comparativo":
    st.subheader("Rota convencional vs. rota Via Livre")
    colunas_graf = st.columns(3)
    metricas_graf = [
        ("Distância (m)", dist_curta, dist_acess),
        ("Vibração média RMS (m/s²)", rms_curta, rms_acess),
        ("Inclinação máxima (%)", inc_curta, inc_acess),
    ]
    for coluna, (nome_metrica, valor_curta, valor_acess) in zip(colunas_graf, metricas_graf):
        with coluna:
            st.markdown(f"**{nome_metrica}**")
            df_barra = pd.DataFrame(
                {
                    "Rota convencional": [round(valor_curta, 2)],
                    "Rota Via Livre": [round(valor_acess, 2)],
                },
                index=[nome_metrica],
            )
            st.bar_chart(df_barra, stack=False, color=[COR_CONVENCIONAL, COR_VIA_LIVRE], height=260)

    st.subheader("Perfil longitudinal da rota Via Livre")
    if perfil_acess:
        df_perfil = pd.DataFrame(perfil_acess).set_index("Distância (m)")
        col_p1, col_p2 = st.columns(2)
        with col_p1:
            st.markdown("**Inclinação (%) ao longo da rota**")
            st.line_chart(df_perfil[["Inclinação (%)"]], color=[COR_VIA_LIVRE], height=280)
        with col_p2:
            st.markdown("**Rugosidade RMS (m/s²) ao longo da rota**")
            st.line_chart(df_perfil[["Rugosidade (m/s²)"]], color=[COR_CONVENCIONAL], height=280)

if secao_analise == "Algoritmos":
    st.subheader("Função de custo")
    st.latex(r"w(e) = d(e)\,\bigl(1 + \alpha\, I(e) + \beta\, R(e)\bigr), \quad I(e) = \frac{i(e)}{8{,}33}, \quad R(e) = \frac{a_{rms}(e)}{1{,}5}")
    st.markdown(
        "Em que $d(e)$ é o comprimento do trecho em metros, $i(e)$ a inclinação em porcentagem e $a_{rms}(e)$ a aceleração vertical RMS estimada em m/s². "
        "Escadas e trechos interditados recebem custo infinito (restrição rígida). Trechos de classe 3 (inclinação acima de 12% ou RMS acima de 3,1 m/s²) "
        "recebem custo multiplicado por 60. Como $w(e) \\geq d(e)$, a distância geodésica (Haversine) até o destino é uma heurística admissível e consistente para o A\\*."
    )

    st.subheader("Desempenho dos algoritmos de busca (fila de prioridade binária)")
    df_bench = pd.DataFrame([
        {"Algoritmo": "A* (heurística Haversine)", "Nós expandidos": nos_astar, "Tempo (ms)": round(tempo_astar, 3), "Custo da rota": round(custo_astar, 1)},
        {"Algoritmo": "Dijkstra", "Nós expandidos": nos_dijk, "Tempo (ms)": round(tempo_dijk, 3), "Custo da rota": round(custo_dijk, 1)}
    ])
    st.table(df_bench)
    if math.isclose(custo_astar, custo_dijk, rel_tol=1e-9, abs_tol=1e-6):
        st.caption("Os dois algoritmos retornaram o mesmo custo, o que confirma a otimalidade do A* com a heurística adotada. O A* expandiu menos nós por direcionar a busca ao destino.")
    else:
        st.caption("Os custos retornados diferem; verifique os pesos e a heurística.")

if secao_analise == "Experimento":
    st.subheader("Experimento reprodutível")
    st.markdown(
        "Sorteia pares de origem e destino na malha do Recife (semente fixa, distância mínima em linha reta de 300 m) "
        "e compara a rota curta com a rota acessível, e o A* com o Dijkstra, usando os pesos α e β atuais."
    )
    col_e1, col_e2 = st.columns(2)
    n_pares = col_e1.slider("Número de pares", 10, 100, 30, 10)
    semente = col_e2.number_input("Semente aleatória", min_value=0, value=42, step=1)

    if st.button("Executar experimento"):
        with st.spinner("Executando experimento..."):
            df_exp, resumo_exp = executar_experimento(G_base, alpha, beta, n_pares, semente)
        st.session_state["experimento"] = {
            "cidade": cidade, "alpha": alpha, "beta": beta,
            "n_pares": n_pares, "semente": int(semente),
            "df": df_exp, "resumo": resumo_exp
        }

    exp = st.session_state.get("experimento")
    if exp and exp["cidade"] == cidade:
        if exp["df"].empty:
            st.warning("Nenhum par válido foi encontrado com os parâmetros atuais.")
        else:
            st.caption(
                f"Cidade: {exp['cidade']} | α = {exp['alpha']} | β = {exp['beta']} | "
                f"pares = {exp['n_pares']} | semente = {exp['semente']}"
            )
            df_resumo = pd.DataFrame(
                [{"Indicador": k, "Valor": str(v)} for k, v in exp["resumo"].items()]
            )
            st.table(df_resumo)
            st.download_button(
                "Baixar resultados por par (CSV)",
                exp["df"].to_csv(index=False).encode("utf-8"),
                file_name="via_livre_experimento.csv",
                mime="text/csv"
            )
            with st.expander("Resultados por par"):
                st.dataframe(exp["df"])

if secao_analise == "Dados e limitações":
    st.subheader("Qualidade dos dados desta cidade")
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Vértices", f"{G.number_of_nodes()}")
    d2.metric("Arestas", f"{G.number_of_edges()}")
    d3.metric("Arestas com tipo de piso no OSM", f"{qualidade['pct_superficie_osm']:.1f} %")
    d4.metric("Arestas que são escadas", f"{qualidade['pct_escadas']:.1f} %")

    df_resumo_si = pd.DataFrame({
        "Parâmetro (SI)": ["Rugosidade RMS (m/s²)", "Inclinação (rad)", "Inclinação (%)"],
        "Média": [
            round(df_arestas["rms_az_ms2"].mean(), 3),
            round(df_arestas["inclinacao_rad"].mean(), 4),
            round(df_arestas["inclinacao_pct"].mean(), 2)
        ],
        "Máximo": [
            round(df_arestas["rms_az_ms2"].max(), 3),
            round(df_arestas["inclinacao_rad"].max(), 4),
            round(df_arestas["inclinacao_pct"].max(), 2)
        ]
    })
    st.table(df_resumo_si)

    st.subheader("Fontes")
    st.markdown(
        "- Malha viária e tipo de piso: © colaboradores do OpenStreetMap (licença ODbL).\n"
        "- Altimetria: modelo sintético parametrizado localmente; não representa medições do terreno ou SRTM.\n"
        "- Limite de inclinação: ABNT NBR 9050 (8,33%)."
    )

    st.subheader("Limitações")
    st.markdown(
        "- A rugosidade (vibração RMS) não é medida. É estimada por distribuições parametrizadas associadas à classe de superfície, sem calibração experimental.\n"
        "- Quando o trecho não possui a tag de superfície no OpenStreetMap, o tipo de piso é atribuído de forma pseudoaleatória (semente fixa) segundo a incidência de paralelepípedo definida para a cidade.\n"
        "- A inclinação é calculada pela diferença de altitude entre os nós, em valor absoluto, sem distinguir subida de descida. Como a altitude é sintética, os valores não descrevem inclinações reais do terreno.\n"
        "- A interdição de trechos é uma simulação e não há armazenamento, autenticação ou agregação de relatos de usuários.\n"
        "- O sistema não foi validado em campo nem com usuários, e não substitui a avaliação presencial do percurso."
    )

registrar_tempo("execucao_aplicacao", INICIO_APP)