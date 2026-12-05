# Via Livre — Sistema Inteligente de Rotas Acessíveis

O **Via Livre** é um protótipo de aplicativo web gratuito e de código aberto, desenvolvido na disciplina de **Projeto de Algoritmos II** do curso de **Bacharelado em Sistemas de Informação** (UFRB). O objetivo é apoiar pessoas que utilizam cadeira de rodas na escolha de percursos urbanos mais seguros e confortáveis, evitando escadas, ladeiras íngremes, pisos irregulares (como o paralelepípedo) e trechos interditados.

> **Aplicação:** [https://vialivre.streamlit.app/](https://vialivre.streamlit.app/)
>
> **Repositório:** [https://github.com/Priscila-Santos/Via-Livre](https://github.com/Priscila-Santos/Via-Livre)

## Como o projeto funciona

Aplicativos de mapas convencionais indicam o caminho mais curto ou mais rápido, mas não avaliam se a via é adequada para uma cadeira de rodas. O Via Livre combina quatro etapas:

1. **Leitura do mapa e do relevo.** O estudo de caso desta versão é o Recife (PE). A malha viária de pedestres e as tags de superfície vêm do **OpenStreetMap** e são carregadas de um grafo pré-processado em `cache_mapas/recife.graphml`. A aplicação não consulta serviços de mapa ou elevação durante a inicialização; o mapa desenha as ruas com as geometrias locais, sem tiles externos. A altitude é sintética e parametrizada localmente, apenas para demonstrar o cálculo de inclinação; não é uma medição SRTM.
2. **Avaliação de acessibilidade (ABNT NBR 9050).** A norma estabelece, entre outros requisitos, inclinação máxima de **8,33%** em rampas. Cada trecho recebe inclinação, rugosidade estimada do piso (vibração RMS) e uma classe de acessibilidade. Escadas e trechos interditados são tratados como restrição rígida, com custo infinito.
3. **Perfil de mobilidade.** O usuário escolhe entre **cadeira manual**, que penaliza mais as ladeiras, e **cadeira motorizada**, que penaliza mais o piso irregular. Os pesos podem ser ajustados.
4. **Cálculo da rota.** A malha é modelada como grafo ponderado, em que cada esquina é um vértice e cada trecho de via é uma aresta com custo

   `w(e) = d(e) · (1 + α · I(e) + β · R(e))`

   em que `d` é o comprimento em metros, `I` a inclinação normalizada por 8,33% e `R` a rugosidade normalizada por 1,5 m/s². A rota é obtida pelo algoritmo **A\*** com fila de prioridade binária (Min-Heap) e heurística geodésica (Haversine), comparado ao **algoritmo de Dijkstra**. Como `w(e) ≥ d(e)`, a heurística é admissível e consistente, e os dois algoritmos retornam o mesmo custo, com o A\* expandindo menos vértices.

## Dados e limitações

- A **rugosidade não é medida**: é estimada por distribuições parametrizadas associadas à classe de superfície, sem calibração experimental.
- Quando o trecho não possui a tag `surface` no OpenStreetMap, o tipo de piso é atribuído de forma pseudoaleatória (semente fixa), segundo a incidência parametrizada para Recife.
- A inclinação é calculada pela diferença de altitude entre os vértices, em valor absoluto. Como a altitude é sintética, os valores não descrevem inclinações reais do terreno.
- A interdição de trechos é uma **simulação**; não há armazenamento nem agregação de relatos de usuários.
- O protótipo não foi validado em campo nem com usuários.
- As buscas opcionais por endereço usam Photon e Nominatim/OpenStreetMap; elas dependem de serviços externos, mas não bloqueiam o carregamento inicial.

A aba **Dados e limitações** da aplicação exibe a proporção de trechos com tipo de piso informado no OpenStreetMap e identifica a altimetria sintética.

O grafo e as altitudes são carregados localmente. Os tempos de carregamento do grafo, elevação, rotas, geocodificação, mapa e execução total são registrados no console do Streamlit.

## Requisitos

- **Python 3.10 ou superior**
- **Git**

## Instalação e execução

```bash
git clone https://github.com/Priscila-Santos/Via-Livre.git
cd Via-Livre
```

Crie e ative um ambiente virtual.

No Windows:

```bash
python -m venv venv
.\venv\Scripts\activate
```

No Linux ou macOS:

```bash
python3 -m venv venv
source venv/bin/activate
```

Instale as dependências e inicie a aplicação:

```bash
pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

A aplicação abre no navegador, geralmente em `http://localhost:8501`.

## Como usar

No menu lateral:

1. **Estudo de caso:** Recife (PE), foco geográfico desta versão e do artigo.
2. **Trajeto:** escolha origem e destino entre os locais sugeridos ou selecione *Buscar outro local ou endereço...*, digite o nome e pressione Enter para listar os resultados próximos.
3. **Perfil de mobilidade:** cadeira manual ou motorizada. Em *Ajustes avançados* é possível alterar a sensibilidade a ladeiras (α), a sensibilidade a piso irregular (β) e o limite de desvio que dispara o aviso de trade-off.
4. **Interdição no trajeto:** simula uma obra ou bloqueio em um trecho da rota e recalcula o caminho.

Nas abas da página principal:

- **Mapa e rota:** rota convencional (tracejada, laranja) e rota Via Livre (contínua, azul), alertas por trecho e itinerário em texto.
- **Comparativo:** distância, vibração e inclinação máxima das duas rotas, e perfil longitudinal da rota acessível.
- **Algoritmos:** função de custo e desempenho do A\* frente ao Dijkstra.
- **Experimento:** sorteio reprodutível de pares de origem e destino (semente fixa), com indicadores agregados e exportação dos resultados em CSV.
- **Dados e limitações:** qualidade dos dados da cidade, fontes e limitações do modelo.

## Estrutura do repositório

```text
Via-Livre/
├── cache_mapas/
│   └── recife.graphml # Grafo OSM pré-processado com altimetria sintética
├── app.py              # Cálculo de rotas, regras de acessibilidade e interface
├── requirements.txt    # Bibliotecas Python necessárias
├── .gitignore
├── LICENSE
└── README.md
```

## Equipe do projeto

* **Arthur Campos** — Universidade Federal do Recôncavo da Bahia (Feira de Santana – BA)
* **Guilherme Dias** — Universidade Federal do Recôncavo da Bahia (Feira de Santana – BA)
* **Priscila Silva dos Santos** — Universidade Federal do Recôncavo da Bahia (Santo Amaro – BA)

## Fontes de dados

Dados de mapa © colaboradores do OpenStreetMap (licença ODbL; extrato pré-processado em 26/11/2026). A altimetria é sintética e parametrizada localmente; não vem do SRTM/Open-Elevation.

## Licença

Distribuído sob a licença **MIT**. Qualquer pessoa ou instituição pode copiar, estudar, adaptar e utilizar o código, desde que mantenha os créditos aos autores.