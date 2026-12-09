# photo2game

Turns a photo of a real place into a walkable 3D environment, with a generic character (walk, run, jump), collision physics and a live test viewer. The photo decides the environment type, and the environment type decides which 3D objects are placed around the character.

Este projeto transforma a foto de um lugar real em um ambiente 3D que pode ser percorrido, com um personagem genérico (andar, correr, pular), física de colisão e um visualizador de teste ao vivo. A foto define o tipo de ambiente, e o tipo de ambiente define quais objetos 3D são colocados ao redor do personagem.

- [English](#english)
- [Português](#português)

---

## English

### How to run

```bash
pip install -r requirements.txt
python server.py
```

Then open the viewer in the browser, upload a photo, and test the environment live. Export to GLB, OBJ, FBX or `.blend` is only offered after the live test is approved.

### Environment types

The classifier reads a photo and returns one of 11 contexts. It uses only colour, texture and the position of each region in the image (top third, middle, bottom half). It does not understand what objects are in the scene.

| Context | Recognized scenes | 3D objects placed |
|---|---|---|
| `indoor` | Rooms, studios, lounges, showrooms | Sofa, armchair, coffee table, rug, floor lamp, shelf, indoor plant |
| `cave` | Caves, lava tubes, grottoes | Rocks, stone markers, a few lamps. No trees. |
| `snow` | Snowy landscapes, mountain cabins | Log cabins, snowy pines, snowmen, rocks, fences, benches, lamps |
| `forest` | Forest trails, boardwalks, dirt paths under dense canopy | Trees, pines, bushes, rocks, fences, bench |
| `tropical` | Dense tropical vegetation, pools, leisure houses | Houses, pool, pergola, loungers, palms, banana plants, trees, bushes |
| `beach` | Sand, sea, palms, umbrellas, beach bars | Palms, rocks, umbrellas, loungers, beach hut, boat, life ring, benches, lamps, bushes |
| `alpine` | Stone and rock, mountain huts | A-frame hut, rocks, cairns, pines, bushes, bench |
| `suburban` | Terracotta roofs and little vegetation | Row houses, concrete poles, cars, hedges, trees, palms, fences, bench |
| `urban` | Streets, facades, asphalt, paved sidewalks | Buildings, cars, lamps, benches, hedges, trees, rocks, fences |
| `rural` | Fields, farms, gardens with grass | Houses, barn, trees, pines, bushes and other rural objects |
| `mixed` | Scenes without a clear signal (fallback) | Same as `rural` |

### Analysis criteria

Values are fractions of pixels that match each condition. "Top" means the upper third of the image, "bottom" the lower third, and "lower half" the bottom 50%. Photos are reduced to 320 px before analysis.

The rules run in this order. The first rule that matches decides the context.

1. **`snow`** (early check): more than 40% of the bottom third is cool white (bottom mean of blue minus red ≥ −10). This runs before `indoor` so an overcast sky over snow is not taken for a ceiling.
2. **`indoor`**: more than 25% of the top third is smooth and light (texture ≤ 6, brightness > 0.45), less than 10% is blue sky, less than 5% of the bottom third is green, total green is below 10%, and the floor is warm (bottom mean of blue minus red < −12).
3. **`cave`**: more than 35% of the top third is dark (brightness < 0.35), less than 12% is blue sky, total green is below 10%, and more than 35% of the lower half has rock texture.
4. **`snow`** (general): more than 35% of the lower half is snow-coloured.
5. **`forest`**: (more than 35% green in the top third, OR more than 30% dark green or dark brown along the left and right edges above 67% of the height) AND total green above 20% AND green in the bottom third below 50% AND water below 4% AND brown (soil or wood) in the bottom third above 2%.
6. **`tropical`**: vivid green above 25% in the middle band, OR total green above 32% with water above 4% or terracotta above 2%.
7. **`suburban`**: terracotta (red roofs or red soil) above 5% in the middle band AND total green below 18%.
8. **`alpine`**: textured grey rock above 30% in the lower half, dark below 25%, green below 10%, water below 8%.
9. **`beach`**: any of these, AND total green below 25%:
   - water in the lower half above 10%;
   - sand above 25% with water above 2%, or sand above 20% with water above 3%;
   - sand above 8% with water above 3%, green below 15% and rock below 20%;
   - pale sea (blue-grey, low saturation) above 15% with sand above 12% or pale sand above 12%;
   - sand above 30% in the lower half with dark below 15% and total green below 10% (sea farther from the camera).
10. **`urban`**: dark or grey above 30% in the lower half, green below 12%, water below 8%, AND one of: smooth asphalt above 15%, textured stone above 15%, or paved sidewalk above 20%.
11. **`rural`**: green in the lower half above 8%, OR total green above 15%.
12. **`mixed`**: anything left over.

Colour masks, in HSV space: green covers hue 65–170° with saturation above 0.18, including dark greens (pines). Water covers hue 155–225° with saturation 0.20–0.65 (the upper limit excludes tents and cars). Terracotta covers hue below 20° or above 350° with saturation above 0.45. Sand covers hue 25–55° with saturation 0.18–0.55 and brightness above 0.60.

### Ground line

`detect_ground_row` finds the row where the open ground starts. It counts green, dark pixels (below luminance 75) and brown soil or wood in the lower 40% of the image. If the ground does not cover at least 15% of the image or sits above the horizon, it returns no ground line, and the scene uses a generic floor cut from the bottom of the photo.

### Known limitations

- Night photos with blue shadows on snow are classified as `beach`, because blue shadows look like sea.
- Bright, pale sand under a strong overcast sky is sometimes classified as `mixed`.
- Caves with an opening to the sky can be classified as `mixed` or `rural`.
- Warm sunset photos can drop into `urban`, because the warm light makes the sand dark.
- Interiors with a green wall of plants may be classified as `alpine` or `tropical`.
- The classifier has no semantic understanding: a painted scene or a poster can be classified as the environment it depicts.

### Project structure

- `server.py`: Flask server. Receives the photo, classifies the environment, generates depth and the 3D files.
- `scene_assets.py`: environment classifier (`sample_context`) and ground detection (`detect_ground_row`).
- `depth.py`, `mesh_builder.py`, `panorama.py`, `photo_enhance.py`: depth estimation and mesh generation.
- `viewer/js/library.js`: procedural 3D objects and the `scatter()` function that places them per context.
- `viewer/js/`: scene, physics (Rapier), character and UI.

---


### Optional manual brushes for masks and textures

Six selectable brushes are available in **Manual brush / tool**:
- **Smooth edges**: local majority voting across adjacent faces to reduce jagged mask boundaries.
- **Refine edges**: removes isolated selected faces and includes neighboring faces only when the selected region provides sufficient support.
- **Clone areas**: use `Alt+click` to set a source point, then drag over the destination to stamp UV texture from the same mesh.
- **Smooth areas**: applies localized blur inside the brush radius on the UV texture.
- **Paint areas**: fills the hit triangle's UV polygon using the configured color and opacity.
- **Paint edges**: strokes the hit triangle's UV perimeter using the configured color and opacity.

Mask-edge brushes operate on face selection and respect geometric adjacency and the dihedral-angle threshold. Texture brushes require valid UV coordinates. Cloning is restricted to the same mesh to avoid invalid transfers between unrelated UV spaces. Every brush gesture uses the existing Undo/Redo history. These brushes edit the viewer's in-memory texture layer; verify GLB export to confirm persistence.
 
### Manual mask and texture editing (undo/redo)

The viewer editor provides a non-destructive history for manual changes:
- **Undo/redo** buttons and Ctrl+Z, Ctrl+Y, or Ctrl+Shift+Z shortcuts (when focus is outside text-entry controls). The history retains up to 40 operations.
- **UV texture painting**: choose “Paint UV texture”, a color, and opacity. Brush strokes are projected through the hit triangle's UV coordinates onto an editable CanvasTexture layer. Meshes without UV coordinates cannot be painted. Existing maps are copied into the editable layer; source geometry is not modified.
- **Edge smoothing**: iterative majority filtering over adjacent faces, constrained by a configurable maximum dihedral angle so smoothing does not freely cross hard creases.
- **Geometric contour refinement**: expand/contract operations traverse edge-sharing neighbors and respect the face-normal angle threshold.
- Each brush gesture is one history action. Clear, expand, contract, and smooth are also reversible. Mask and texture states are restored together.

Painting modifies the loaded viewer material's UV texture layer. It is not automatically written back to a server-side hybrid version or Rapier collider asset. Verify the exported GLB to confirm texture persistence and appearance.
 
### Multi-view semantic surface segmentation and localized mesh editing

Photo2Game3D now includes face-level semantic surface segmentation for details that are part of a continuous mesh, such as a door or window modeled in the same geometry as a wall. The workflow projects image masks onto triangle IDs rendered from six deterministic perspective cameras, groups the selected faces into connected regions, and applies a localized deformation without splitting the surface into a separate mesh piece.

#### Workflow

1. Open a hybrid asset version in the viewer and generate the six face-ID views.
2. For each view, create a binary PNG semantic mask with SAM, SAM 2, Grounded-SAM, or a manual annotation tool. White (pixel value 128–255) marks the target; black marks everything else.
3. Keep each mask aligned pixel-for-pixel with its corresponding face-ID image. The required resolution is **768 × 768**. Do not crop, resize, rotate, or change the camera framing after generating the face-ID views.
4. Upload the six masks and enter a semantic label such as `door`, `window`, or `roof`.
5. Set the minimum number of camera votes, inspect the connected regions returned by the projection, select a region, and apply a local scale, translation, or rotation.
6. Review the new immutable GLB version, render it again, and run the visual evaluation before approving it.

The six views are `front`, `back`, `left`, `right`, `top`, and `front_three_quarter`. Each view produces a PNG face-ID image and a compressed NPZ containing the per-pixel triangle IDs and depth buffer. The face-ID PNG encodes the 24-bit triangle ID in its RGB channels; black is the background.

#### API

- `POST /api/hybrid/segmentation/<project_id>/<version>/views`: builds the six camera-aligned face-ID/depth maps and the face manifest.
- `POST /api/hybrid/segmentation/<project_id>/<version>/project`: accepts multipart form data with `label`, `min_votes`, and six PNG files: `mask_front`, `mask_back`, `mask_left`, `mask_right`, `mask_top`, and `mask_front_three_quarter`.
- `POST /api/hybrid/segmentation/<project_id>/<version>/refine`: accepts JSON with `region_id`, `operation`, and optional `falloff_rings`.

Example refinement payloads:

```json
{
  "region_id": "region_001",
  "operation": { "operation": "scale", "axis": "x", "factor": 1.05 },
  "falloff_rings": 3
}
```

For translation, use `"operation": "translate"` and `"amount"` (−0.25 to 0.25). For rotation, use `"operation": "rotate"` and `"angle_degrees"` (−15° to 15°). Scale factors are limited to 0.8–1.2. The axis can be `x`, `y`, `z`, or `all`.

#### Geometry and preservation

- A CPU triangle-ID rasterizer uses perspective projection and a depth buffer to map visible pixels to the front-most triangle.
- Mask evidence is accumulated by face across the submitted camera views. `min_votes` controls how many distinct views must select a face (1–6).
- Selected faces are grouped by mesh node, geometry, and face adjacency. A continuous surface can therefore yield one or more connected semantic regions.
- Local editing works on a copy of the source mesh. It preserves face indices and topology, UV coordinates, PBR material data, and per-face colors. The source GLB is not overwritten.
- Boundary vertices receive zero displacement; a smooth falloff over 1–12 vertex-adjacency rings transitions the deformation into the selected region. The edit does not cut a hole or create a separate door/window mesh.
- Each edit creates a new hybrid version. It must be rendered and reviewed again; visual approval remains separate from Rapier collider generation and physical approval.

#### Requirements and limitations

- The mask generator is **not bundled or run automatically** by this feature. SAM/SAM 2, Grounded-SAM, or a human annotator must produce the six aligned PNG masks.
- Only faces visible in at least one camera and selected by its mask can be identified. Hidden or unobserved surfaces are not inferred.
- The face-ID pipeline currently limits the source mesh to 300,000 faces per run.
- The smooth falloff is a mesh-vertex deformation, not a physical deformation solver. Large edits can introduce self-intersections and require visual inspection.
- A successful unit test does not establish that a real-world reconstruction has been visually or physically validated. Inspect the output GLB and test Rapier colliders separately.

#### Automated validation

The GitHub Actions reconstruction validation workflow passed with **40 Python tests**, including tests for six-view face-ID buffers, mask-to-face projection, connected-region creation, and localized editing with topology, UV, and material preservation. JavaScript syntax and Python compilation checks also passed. This CI result is not a substitute for an end-to-end test on a real reconstructed scene.

Related implementation: `semantic_surface_segmentation.py`, `server.py`, `viewer/index.html`, `viewer/js/main.js`, and `tests/test_semantic_surface_segmentation.py`.

### Semantic component-level refinement

The VLM review also receives an inventory of GLB geometry nodes and their bounds, dimensions, face/vertex counts, visual type, UV availability, and node/geometry identifiers. Component-scoped corrections must reference a validated `component_id`, `target_node`, and `target_geometry`. Supported local operations include component scale, translation, and rotation. Disconnected face islands can be isolated within a node; connected semantic regions on a continuous surface are handled by the face-level workflow described above. Each refinement is versioned and requires a new review.


## Português

### Pipeline híbrido de ativos 3D

O módulo hybrid_asset_pipeline.py cria versões isoladas de ativos procedurais e, quando uma imagem é enviada, chama o dispatcher Image-to-3D existente. A composição inicial preserva a malha IA e adiciona uma base procedural proporcional; não é uma fusão semântica completa.

- GET /api/hybrid/status: disponibilidade do gerador, renderer e configuração VLM.
- POST /api/hybrid/generate/<project_id>: multipart com category, parameters (JSON) e reference opcional.
- POST /api/hybrid/review/<project_id>/<version>: valida integridade, tenta renderizar seis vistas e chama o avaliador visual configurado.
- POST /api/hybrid/refine/<project_id>/<version>: cria nova versão e preserva a anterior.
- POST /api/hybrid/approve/<project_id>/<version>: só aprova quando geometria, seis vistas e crítica VLM real atendem ao limite.

Configure PHOTO2GAME_VISION_API_URL, PHOTO2GAME_VISION_API_KEY e PHOTO2GAME_VISION_MODEL para um endpoint multimodal compatível com Chat Completions. O renderer off-screen depende de pyglet compatível. Sem essas dependências, a indisponibilidade é declarada, sem imagens ou scores fictícios.

Os artefatos ficam em projects/<id>/hybrid/<version>/. A aprovação visual não aprova colliders Rapier nem substitui a aprovação física.

### Pincéis manuais opcionais para máscaras e texturas

O editor oferece seis pincéis selecionáveis no menu **Ferramenta / pincel manual**:
- **Suavizar bordas**: aplica votação local entre faces adjacentes para reduzir serrilhado da máscara.
- **Refinar bordas**: remove faces selecionadas isoladas e incorpora faces vizinhas quando há suporte suficiente da região selecionada.
- **Clonar áreas**: `Alt+clique` define a origem; depois arraste para copiar a textura UV para a área de destino na mesma malha.
- **Suavizar áreas**: aplica desfoque localizado dentro do raio do pincel na textura UV.
- **Pintar áreas**: preenche o triângulo UV atingido com a cor e opacidade configuradas.
- **Pintar bordas**: traça o perímetro UV do triângulo atingido com a cor e opacidade configuradas.

Os pincéis de borda operam na seleção de faces e respeitam a vizinhança geométrica/limite angular. Os pincéis de textura exigem UVs válidas. A clonagem é limitada à mesma malha para evitar transferências incorretas entre espaços UV distintos. Todos os gestos são registrados no Undo/Redo existente. Esses pincéis alteram a camada de textura em memória do viewer; confira a exportação GLB para validar a persistência.
 
### Edição manual de máscaras e texturas (undo/redo)

O editor integrado ao viewer oferece histórico não destrutivo para alterações manuais:
- **Desfazer/refazer** pelos botões e atalhos Ctrl+Z, Ctrl+Y ou Ctrl+Shift+Z (fora de campos de texto). O histórico é limitado às 40 últimas operações.
- **Pintura de textura UV**: escolha o modo “Pintar textura UV”, cor e opacidade; o pincel escreve na textura do material usando as coordenadas UV do hit-test. Se a malha não possuir mapa UV, a pintura é desabilitada para aquela face. Texturas existentes são copiadas para uma camada CanvasTexture editável; materiais e geometria de origem não são sobrescritos no arquivo fonte.
- **Suavização de bordas**: filtro iterativo por maioria entre faces adjacentes, com limite de ângulo diedro para não atravessar arestas duras. O número de iterações e o ângulo máximo são configuráveis.
- **Refinamento geométrico de contornos**: expansão/contração percorre vizinhos que compartilham arestas e respeita o limite de ângulo entre normais, evitando propagar a seleção indiscriminadamente entre superfícies com quinas acentuadas.
- Cada gesto de pincel é uma única ação no histórico; limpar, expandir, contrair e suavizar também são ações reversíveis. Texturas e máscaras são restauradas em conjunto.

A pintura atua no mapa UV da malha carregada no viewer. Para persistir a textura editada no ativo exportado, o material deve ser exportado pelo fluxo GLB; a camada editada não altera automaticamente versões híbridas armazenadas no servidor nem seus mapas de colisão Rapier. Inspecione o GLB exportado para confirmar o resultado visual.
 
## Segmentação semântica face-level em superfícies contínuas

O módulo `semantic_surface_segmentation.py` permite localizar portas, janelas, painéis e outras regiões mesmo quando estão fundidos topologicamente à mesma malha da parede.

### Fluxo

1. Na seção **Segmentação semântica de superfícies contínuas**, informe uma versão híbrida e gere os seis mapas de IDs de triângulos/depth buffer: frontal, traseira, esquerda, direita, superior e frontal 3/4.
2. Gere uma máscara binária PNG para cada vista usando SAM/SAM2, Grounded-SAM ou anotação manual. A máscara deve usar exatamente o enquadramento e a resolução de 768×768 do mapa correspondente: branco = região semântica; preto = restante.
3. Envie as seis máscaras e o rótulo semântico. A API projeta os pixels positivos para os IDs de face visíveis, combina evidências por câmera e agrupa faces selecionadas em regiões conectadas.
4. Selecione uma região e aplique escala, translação ou rotação local. A nova versão é imutável e requer nova renderização, avaliação e aprovação visual.

### Endpoints

- `POST /api/hybrid/segmentation/<pid>/<version>/views`: cria os seis mapas de ID/depth e o manifesto de câmeras.
- `POST /api/hybrid/segmentation/<pid>/<version>/project`: recebe `label`, `min_votes` e `mask_front`, `mask_back`, `mask_left`, `mask_right`, `mask_top`, `mask_front_three_quarter` (PNG).
- `POST /api/hybrid/segmentation/<pid>/<version>/refine`: recebe `region_id`, `operation`, `falloff_rings` e cria uma nova versão GLB.

### Detalhes técnicos, preservação e limites

- O rasterizador CPU usa projeção em perspectiva e depth buffer para associar cada pixel visível ao triângulo mais próximo. O ID-buffer PNG codifica o ID de face em 24 bits RGB; o arquivo NPZ guarda os IDs por pixel e a profundidade.
- As seis vistas são `front`, `back`, `left`, `right`, `top` e `front_three_quarter`. Cada máscara deve ser PNG de exatamente 768×768 pixels, alinhada ao mapa de IDs correspondente. Não recorte, redimensione ou altere o enquadramento depois de gerar os mapas.
- O valor branco (128–255) seleciona a região; preto é o restante. `min_votes` define quantas vistas distintas precisam selecionar uma face (1–6). A evidência de cada câmera fica em `semantic_regions.json`.
- As faces selecionadas são agrupadas por nó, geometria e adjacência de faces. Uma superfície contínua pode produzir uma ou mais regiões conectadas.
- A edição opera em uma cópia da malha, sem cortar a superfície ou criar uma peça separada. Vértices na borda recebem deslocamento zero; a transição suave é distribuída por 1–12 anéis de adjacência.
- Topologia, índices de faces, UVs, materiais PBR e cores por face são preservados no novo GLB. A versão fonte não é modificada.
- Escala: fator de 0,8 a 1,2. Translação: −0,25 a 0,25 unidades. Rotação: −15° a 15°. Eixos aceitos: X, Y, Z ou todos.
- O pipeline de ID-buffer limita a malha de origem a 300.000 faces por execução.
- Faces ocultas não são inferidas. O sistema recebe máscaras prontas; ele não instala nem executa automaticamente SAM/SAM2 ou Grounded-SAM.
- A suavização por anéis é uma deformação de vértices, não um solver físico. Alterações grandes podem causar auto-interseções e exigem inspeção visual.
- Cada refinamento cria uma nova versão híbrida e exige nova renderização e avaliação. A aprovação visual continua separada da aprovação física/Rapier.

### Testes automatizados

O workflow de validação do GitHub Actions passou com 40 testes Python, incluindo geração dos mapas de seis câmeras, projeção das máscaras nas faces, agrupamento de regiões conectadas e edição localizada com preservação de topologia, UVs e materiais. Também passaram a compilação Python e a verificação sintática do JavaScript. Esses testes não substituem a inspeção visual e física de uma reconstrução real.

## Como rodar

```bash
pip install -r requirements.txt
python server.py
```

Depois abra o visualizador no navegador, envie uma foto e teste o ambiente ao vivo. A exportação para GLB, OBJ, FBX ou `.blend` só é oferecida depois que o teste ao vivo for aprovado.

### Tipos de ambiente

O classificador lê a foto e devolve um de 11 contextos. Ele usa só cor, textura e a posição de cada região na imagem (terço superior, meio, metade de baixo). Não entende quais objetos existem na cena.

| Contexto | Cenas reconhecidas | Objetos 3D colocados |
|---|---|---|
| `indoor` | Salas, ateliês, lounges, showrooms | Sofá, poltrona, mesa de centro, tapete, luminária de piso, estante, planta de interior |
| `cave` | Cavernas, tubos de lava, grutas | Pedras, marcos de pedra, algumas luzes. Sem árvores. |
| `snow` | Paisagens nevadas, cabanas de montanha | Cabanas de tronco, pinheiros nevados, bonecos de neve, pedras, cercas, bancos, postes |
| `forest` | Trilhas de floresta, passarelas de madeira, caminhos de terra sob copa densa | Árvores, pinheiros, arbustos, pedras, cerca, banco |
| `tropical` | Vegetação tropical densa, piscinas, casas de lazer | Casa, piscina, pérgola, espreguiçadeiras, palmeiras, bananeiras, árvores, arbustos |
| `beach` | Areia, mar, palmeiras, guarda-sóis, quiosques de praia | Palmeiras, pedras, guarda-sóis, espreguiçadeiras, quiosque, barco, boia salva-vidas, bancos, postes, arbustos |
| `alpine` | Pedra e rocha, refúgios de montanha | Refúgio A-frame, pedras, marcos de pedra, pinheiros, arbustos, banco |
| `suburban` | Telhados de telha e pouca vegetação | Casinhas de loteamento, postes de concreto, carros, sebes, árvores, palmeiras, cercas, banco |
| `urban` | Ruas, fachadas, asfalto, calçadas | Prédios, carros, postes, bancos, sebes, árvores, pedras, cercas |
| `rural` | Campos, fazendas, jardins com gramado | Casas, celeiro, árvores, pinheiros, arbustos e outros objetos rurais |
| `mixed` | Cenas sem sinal claro (contexto padrão) | Igual a `rural` |

### Critérios de análise

Os valores são frações de pixels que atendem a cada condição. "Topo" é o terço superior da imagem, "embaixo" é o terço inferior, e "metade de baixo" são os 50% de baixo. A foto é reduzida para 320 px antes da análise.

As regras são avaliadas nesta ordem. A primeira que bater decide o contexto.

1. **`snow`** (verificação antecipada): mais de 40% do terço de baixo é branco frio (média de azul menos vermelho ≥ −10). Roda antes de `indoor` para que um céu nublado sobre neve não seja confundido com teto.
2. **`indoor`**: mais de 25% do topo é liso e claro (textura ≤ 6, brilho > 0,45), menos de 10% é céu azul, menos de 5% do chão é verde, verde total abaixo de 10%, e o chão é quente (média de azul menos vermelho < −12).
3. **`cave`**: mais de 35% do topo é escuro (brilho < 0,35), menos de 12% é céu azul, verde total abaixo de 10%, e mais de 35% da metade de baixo tem textura de rocha.
4. **`snow`** (geral): mais de 35% da metade de baixo tem cor de neve.
5. **`forest`**: (mais de 35% de verde no topo, OU mais de 30% de verde escuro ou marrom escuro nas laterais, acima de 67% da altura) E verde total acima de 20% E verde embaixo abaixo de 50% E água abaixo de 4% E marrom (terra ou madeira) embaixo acima de 2%.
6. **`tropical`**: verde vivo acima de 25% na faixa do meio, OU verde total acima de 32% com água acima de 4% ou terracota acima de 2%.
7. **`suburban`**: terracota (telhado vermelho ou terra vermelha) acima de 5% na faixa do meio E verde total abaixo de 18%.
8. **`alpine`**: rocha cinza texturizada acima de 30% na metade de baixo, escuro abaixo de 25%, verde abaixo de 10%, água abaixo de 8%.
9. **`beach`**: qualquer uma destas, E verde total abaixo de 25%:
   - água na metade de baixo acima de 10%;
   - areia acima de 25% com água acima de 2%, ou areia acima de 20% com água acima de 3%;
   - areia acima de 8% com água acima de 3%, verde abaixo de 15% e rocha abaixo de 20%;
   - mar pálido (cinza-azulado, pouca saturação) acima de 15% com areia acima de 12% ou areia clara acima de 12%;
   - areia acima de 30% na metade de baixo, com escuro abaixo de 15% e verde total abaixo de 10% (mar mais longe da câmera).
10. **`urban`**: escuro ou cinza acima de 30% na metade de baixo, verde abaixo de 12%, água abaixo de 8%, E um destes: asfalto liso acima de 15%, pedra texturizada acima de 15%, ou calçada acima de 20%.
11. **`rural`**: verde na metade de baixo acima de 8%, OU verde total acima de 15%.
12. **`mixed`**: o que sobrar.

Máscaras de cor, no espaço HSV: o verde cobre matiz de 65° a 170° com saturação acima de 0,18, incluindo verdes escuros (pinheiros). A água cobre matiz de 155° a 225° com saturação de 0,20 a 0,65 (o limite superior exclui tendas e carros). A terracota cobre matiz abaixo de 20° ou acima de 350° com saturação acima de 0,45. A areia cobre matiz de 25° a 55° com saturação de 0,18 a 0,55 e brilho acima de 0,60.

### Linha do chão

`detect_ground_row` encontra a linha onde começa o chão aberto. Ela conta pixels verdes, pixels escuros (luminância abaixo de 75) e terra ou madeira marrom nos 40% de baixo da foto. Se o chão não cobrir pelo menos 15% da imagem ou estiver acima do horizonte, não há linha do chão, e a cena usa um piso genérico recortado da parte de baixo da foto.

### Limitações conhecidas

- Fotos noturnas com sombra azul na neve são classificadas como `beach`, porque a sombra azul parece mar.
- Areia clara sob céu nublado forte às vezes sai como `mixed`.
- Cavernas com abertura para o céu podem sair como `mixed` ou `rural`.
- Fotos de pôr do sol quente podem cair em `urban`, porque a luz quente escurece a areia.
- Interiores com parede verde de plantas podem sair como `alpine` ou `tropical`.
- O classificador não tem entendimento semântico: uma pintura ou um pôster pode ser classificado pelo ambiente que retrata.

### Estrutura do projeto

- `server.py`: servidor Flask. Recebe a foto, classifica o ambiente e gera a profundidade e os arquivos 3D.
- `scene_assets.py`: classificador de ambiente (`sample_context`) e detecção do chão (`detect_ground_row`).
- `depth.py`, `mesh_builder.py`, `panorama.py`, `photo_enhance.py`: estimativa de profundidade e geração da malha.
- `viewer/js/library.js`: objetos 3D procedurais e a função `scatter()` que os coloca por contexto.
- `viewer/js/`: cena, física (Rapier), personagem e interface.


## Reconstrução semântica avançada (local e nuvem)

A geração agora possui uma etapa opcional de segmentação semântica com **Mask2Former**. Ela identifica regiões como edifícios, árvores, vegetação, caminhos e céu, grava máscaras PNG por classe e usa a máscara de edifício para produzir o recorte da fachada. Se o modelo ou o serviço remoto falhar, a geração continua pelo método OpenCV anterior.

### Modos de execução

Configure as variáveis de ambiente antes de iniciar `python server.py`:

| Variável | Valores | Função |
|---|---|---|
| `PHOTO2GAME_AI_MODE` | `auto`, `local`, `cloud` | Seleciona o backend semântico. |
| `PHOTO2GAME_SEGMENTATION_MODEL` | ID de modelo Hugging Face | Permite substituir o modelo padrão. |
| `HF_TOKEN` | token Hugging Face | Autenticação para inferência na nuvem. |

**Local (padrão sem token):**

```powershell
$env:PHOTO2GAME_AI_MODE = "local"
pip install -r requirements.txt
python server.py
```

Na primeira execução, Transformers baixa o modelo e mantém os pesos no cache local. O modelo padrão é `facebook/mask2former-swin-large-coco-panoptic`; recomenda-se GPU NVIDIA para reduzir o tempo de inferência. Em CPU, a primeira execução e imagens grandes podem demorar.

**Nuvem (Hugging Face Inference):**

```powershell
$env:PHOTO2GAME_AI_MODE = "cloud"
$env:HF_TOKEN = "hf_seu_token"
python server.py
```

O token deve ter permissão para usar os modelos de inferência. O provedor/modelo precisa oferecer a tarefa de segmentação de imagem. O conteúdo da foto é enviado ao serviço remoto nesse modo.

**Automático:**

```powershell
$env:PHOTO2GAME_AI_MODE = "auto"
$env:HF_TOKEN = "hf_seu_token" # opcional; com token, prioriza nuvem
python server.py
```

Consulte `GET /api/status` para verificar o backend selecionado, disponibilidade local/remota e modelo configurado.

### O que muda no pipeline

- A segmentação semântica é executada após o pré-processamento da fotografia.
- Máscaras são armazenadas em `projects/<id>/semantica/` e descritas em `meta.json` no campo `ai_scene`.
- A fachada usa o recorte da máscara de edifício, preservando a silhueta segmentada; quando não existe máscara adequada, o recorte OpenCV continua como fallback.
- A textura de chão não é mais repetida em ladrilhos pelo mapa.
- Árvores detectadas não são clonadas para preencher artificialmente o perímetro.
- O proxy de fachada tem profundidade reduzida, evitando uma caixa exagerada com uma única fotografia aplicada na face frontal.

> Limitação geométrica: uma única foto não revela as laterais, o fundo ou a geometria oculta da construção. A segmentação melhora a separação dos objetos, mas não substitui fotogrametria multi-view nem garante uma reconstrução volumétrica exata. O viewer, a física Rapier e a exportação continuam usando o pipeline Three.js/GLB existente.


## Reconstrução volumétrica de edificações

Quando a segmentação semântica encontra uma máscara de edifício, o backend também executa `building_reconstruction.py` e gera `semantica/edificacao_volumetrica.glb`. O GLB contém componentes geométricos separados:

- paredes laterais e traseira, laje/fundação;
- duas águas de telhado, cumeeira e beiral;
- fachada frontal com material derivado da fotografia;
- volumes de porta, batentes e maçaneta quando a análise de contornos identifica uma entrada;
- volumes de vidro, caixilhos e divisórias quando são identificadas regiões semelhantes a janelas.

O visualizador carrega esse GLB como uma edificação, aplica sombras e cria colisores com o sistema Rapier. A exportação da cena continua usando o GLB completo do viewer.

**Importante:** em uma única fotografia, as faces laterais e traseiras, o interior e as superfícies ocultas não podem ser observados diretamente. O sistema estima essas partes proceduralmente a partir da fachada e da escala projetada. A detecção de portas e janelas é heurística e deve ser validada em fotografias variadas; ela não equivale a um levantamento arquitetônico ou a uma reconstrução fotogramétrica multi-view.

## Inicialização pelo Windows

Execute `iniciar_photo2game3d.bat` com duplo clique. O menu permite selecionar:

1. **Local:** define `PHOTO2GAME_AI_MODE=local`, instala/verifica as dependências e executa o servidor. Os modelos são baixados no primeiro uso.
2. **Nuvem:** solicita um token Hugging Face, define `PHOTO2GAME_AI_MODE=cloud` e executa o servidor. O token fica apenas no ambiente do processo e não é gravado no arquivo BAT.

Também é possível configurar manualmente as variáveis de ambiente e executar `python server.py`.


## Motores Image-to-3D: InstantMesh + Hunyuan3D

O Photo2Game3D pode usar motores especializados para substituir billboards e proxies por malhas 3D reais:

- **InstantMesh**: árvores e objetos isolados (mobiliário, veículos, animais e outros elementos detectados) extraídos pela segmentação semântica. Processa até quatro árvores e quatro objetos por fotografia por padrão (`PHOTO2GAME_MAX_INSTANTMESH_TREES` e `PHOTO2GAME_MAX_INSTANTMESH_OBJECTS`); se o modelo falhar, mantém o billboard segmentado.
- **Hunyuan3D**: fachada isolada da edificação enviada ao serviço Image-to-3D com geração de textura habilitada. O GLB gerado é dimensionado e posicionado no viewer. Se a API falhar, a reconstrução procedural e o recorte OpenCV continuam disponíveis.
- **Viewer**: carrega os GLBs gerados, mantém o sistema Three.js/Rapier e inclui as malhas na exportação da cena.

### Dependências separadas

Os dois projetos têm pilhas de ML grandes e versões de PyTorch/CUDA próprias. Por isso, o Photo2Game3D não instala todos os pacotes deles no ambiente Flask principal. Os motores são chamados por subprocesso ou API HTTP.

#### InstantMesh local

1. Clone o repositório oficial em uma pasta separada: `https://github.com/TencentARC/InstantMesh`.
2. Prepare o ambiente recomendado pelo projeto (Python 3.10, PyTorch 2.1, CUDA 12.1 e xformers compatível).
3. Configure:

```powershell
$env:PHOTO2GAME_3D_MODE = "local"
$env:INSTANTMESH_DIR = "D:\AI\InstantMesh"
$env:INSTANTMESH_PYTHON = "D:\AI\envs\instantmesh\python.exe"
$env:INSTANTMESH_CONFIG = "configs/instant-mesh-large.yaml"
```

O adaptador chama `run.py` com `--no_rembg --export_texmap`, converte o OBJ texturizado para GLB e guarda o resultado dentro do projeto gerado.

#### Hunyuan3D local

1. Clone o repositório oficial: `https://github.com/Tencent-Hunyuan/Hunyuan3D-2`.
2. Instale suas dependências em um ambiente Python próprio, seguindo a documentação oficial.
3. Inicie a API local. O BAT pode fazer isso se você informar a pasta do repositório e o executável Python:

```powershell
python api_server.py --host 127.0.0.1 --port 8081 --enable_tex
```

4. O Photo2Game3D chama `http://127.0.0.1:8081/generate`, envia a imagem em base64 com `texture=true` e recebe o GLB.

A documentação do Hunyuan3D indica aproximadamente 6 GB de VRAM para geração de forma e 16 GB para geração de forma + textura. A disponibilidade real depende do modelo, resolução e configuração.

#### Modo nuvem

Defina endpoints acessíveis por HTTPS:

```powershell
$env:PHOTO2GAME_3D_MODE = "cloud"
$env:HUNYUAN3D_API_URL = "https://seu-servidor-hunyuan/generate"
$env:HUNYUAN3D_API_TOKEN = "token-opcional"
$env:INSTANTMESH_API_URL = "https://seu-servidor-instantmesh/generate"
$env:INSTANTMESH_API_TOKEN = "token-opcional"
```

O endpoint Hunyuan3D deve seguir a API oficial: POST JSON com `image` em base64 e parâmetros como `type: "glb"` e `texture: true`; resposta deve ser um GLB binário ou JSON com `model_base64`/`glb_base64`.

**InstantMesh não possui um provedor oficial de inferência hospedada publicado no model card.** Para o modo nuvem, é necessário hospedar um pequeno adaptador HTTP próprio que aceite `multipart/form-data` no campo `image` e retorne um GLB binário (ou JSON com `glb_base64`). Não há endpoint de nuvem da Tencent configurado automaticamente.

### Variáveis e diagnóstico

| Variável | Finalidade |
|---|---|
| `PHOTO2GAME_3D_MODE` | `local`, `cloud` ou `off` para motores 3D |
| `INSTANTMESH_DIR` | Checkout local do InstantMesh |
| `INSTANTMESH_PYTHON` | Python do ambiente InstantMesh |
| `INSTANTMESH_API_URL` | Endpoint HTTP de InstantMesh na nuvem |
| `HUNYUAN3D_API_URL` | Endpoint `/generate` do Hunyuan3D |
| `HUNYUAN3D_API_TOKEN` | Token Bearer opcional |
| `PHOTO2GAME_MAX_INSTANTMESH_TREES` | Limite de árvores processadas por imagem (padrão 4) |
| `PHOTO2GAME_MAX_INSTANTMESH_OBJECTS` | Limite de objetos não arbóreos processados por imagem (padrão 4) |

`GET /api/status` expõe configuração e disponibilidade declarada dos motores. Uma API remota configurada não significa que o serviço esteja saudável; confirme também o endpoint do modelo.

### Limitações, licenças e fidelidade

InstantMesh é um reconstrutor de objetos de imagem única, não um segmentador de árvores: a segmentação do Photo2Game3D fornece o recorte de cada árvore antes da reconstrução. Hunyuan3D gera uma malha condicionada pela imagem e textura, mas não garante fidelidade arquitetônica exata nem recupera faces ocultas. Para edifícios, o resultado deve ser tratado como uma hipótese 3D inferida; fachadas, aberturas, telhado e escala precisam de validação.

Consulte os termos oficiais antes de distribuir ou usar comercialmente os pesos e serviços. Em particular, o Hunyuan3D é distribuído sob a Tencent Hunyuan Community License, com condições próprias e restrições de uso comercial. A licença Apache-2.0 do InstantMesh não altera os termos dos pesos/dados de terceiros que ele utiliza.


## Gerenciador de modelos (download e importação manual)

No painel do visualizador, abra **Gerenciar modelos de IA**. Selecione InstantMesh ou Hunyuan3D-2:

- **Baixar automaticamente:** clona o código oficial do GitHub e baixa os pesos do repositório Hugging Face correspondente para `models/InstantMesh` ou `models/Hunyuan3D-2`.
- **Importar pasta selecionada:** escolha a pasta do repositório/modelo que já baixou manualmente. O navegador envia os arquivos ao servidor e eles são gravados na pasta correspondente dentro de `models/`.
- **Verificar modelos:** mostra se há arquivos nas pastas e o tamanho armazenado.

O download exige Git instalado. A etapa de pesos usa `huggingface_hub` (incluído nas dependências). Alguns repositórios podem exigir login, aceite da licença ou autorização prévia na página do Hugging Face. Os pesos ocupam vários GB; confira espaço em disco e conexão. Não feche o servidor durante o download ou importação.

**Importante:** baixar/importar os arquivos não instala automaticamente as dependências CUDA/PyTorch específicas nem garante que os motores estejam prontos para inferência. InstantMesh e Hunyuan3D precisam de ambientes Python próprios, compatíveis com suas versões oficiais, e GPU compatível. Configure `INSTANTMESH_PYTHON`, `INSTANTMESH_DIR`, o ambiente/API do Hunyuan3D e as demais variáveis descritas acima. A opção de importação manual recebe a pasta selecionada pelo navegador; para arquivos muito grandes, o envio pode demorar. O modo nuvem continua dispensando os pesos locais: basta configurar os endpoints remotos.


## Motores de reconstrução IA (múltiplos modelos)

O painel **Gerenciar IA** reconhece seis motores. O download de código/pesos é opcional e pode exigir dezenas de GB, CUDA compatível e ambientes Python separados.

| Motor | Função no Photo2Game3D | Integração atual |
|---|---|---|
| TripoSR | Objetos isolados | Runner local via TRIPOSR_DIR / TRIPOSR_PYTHON, ou HTTP |
| InstantMesh | Alternativa para os mesmos objetos | Runner local existente, ou HTTP |
| Tencent Hunyuan3D-2.1 | Edificações | Runner local isolado ou serviço HTTP dedicado 2.1 |
| Microsoft TRELLIS.2-4B | Alternativa para edificações | Runner local isolado ou serviço HTTP |
| NVIDIA Lyra 2.0 | Mundo 3D explorável | Serviço HTTP de cena; não é candidato de malha GLB |
| Meta VGGT-1B | Câmeras, profundidade e geometria da cena | Serviço HTTP de geometria; não é candidato de malha GLB |

### Configuração dos motores

Defina estas variáveis no terminal antes de iniciar o servidor ou no arquivo de inicialização do Windows:

- TRIPOSR_DIR=models/TripoSR, TRIPOSR_PYTHON, opcional TRIPOSR_API_URL, TRIPOSR_API_TOKEN
- INSTANTMESH_DIR=models/InstantMesh, INSTANTMESH_PYTHON, opcional INSTANTMESH_API_URL
- HUNYUAN3D21_API_URL, HUNYUAN3D21_API_TOKEN
- TRELLIS2_API_URL, TRELLIS2_API_TOKEN
- LYRA2_API_URL, LYRA2_API_TOKEN
- VGGT_API_URL, VGGT_API_TOKEN

Cada motor pode ser desligado com PHOTO2GAME_ENABLE_TRIPOSR=0, PHOTO2GAME_ENABLE_INSTANTMESH=0, PHOTO2GAME_ENABLE_HUNYUAN3D21=0, PHOTO2GAME_ENABLE_TRELLIS2=0, PHOTO2GAME_ENABLE_LYRA2=0 ou PHOTO2GAME_ENABLE_VGGT=0.

TRELLIS.2 e Hunyuan3D-2.1 podem executar em ambientes Python locais separados (TRELLIS2_PYTHON / HUNYUAN3D21_PYTHON e diretórios *_DIR) ou por serviço remoto. Os serviços HTTP de malha recebem multipart/form-data com o campo image e retornam GLB binário ou JSON contendo glb_base64 (ou model_base64). O adaptador de Lyra/VGGT recebe o mesmo campo e espera um manifesto JSON com artifact_base64 ou artifact_url, além de artifact_format, preview_url e metadata quando disponíveis. Isso mantém as dependências CUDA de cada projeto isoladas do servidor Flask.

### Comparação e seleção manual

Objetos são processados por TripoSR e InstantMesh; edificações por Hunyuan3D-2.1 e TRELLIS.2. As malhas GLB válidas são avaliadas por integridade geométrica, topologia, número de faces e complexidade. O painel permite abrir cada GLB em um visualizador orbital e substituir manualmente a escolha.

**A nota é heurística geométrica, não uma medida de semelhança visual com a fotografia.** Uma única vista não revela as faces ocultas; a pontuação também não afirma que a forma gerada é fiel à realidade. Lyra e VGGT produzem tipos de artefato de cena distintos e, por isso, não são ranqueados junto com GLBs de objetos.

### Requisitos e licenças

- TRELLIS.2-4B: repositório oficial informa Linux testado e GPU NVIDIA com pelo menos 24 GB de VRAM.
- Hunyuan3D-2.1: o repositório informa cerca de 10 GB VRAM para shape, 21 GB para textura e 29 GB para shape + textura.
- TripoSR: o README informa aproximadamente 6 GB VRAM para uma imagem em sua configuração padrão.
- VGGT-1B original tem restrição não comercial conforme o README oficial; para uso comercial, consulte VGGT-1B-Commercial e suas condições de acesso.
- Hunyuan3D está sujeito à Tencent Hunyuan Community License. Lyra tem licença de código Apache-2.0, mas os pesos têm termos próprios. Confira os termos de cada checkpoint antes de redistribuir ou usar comercialmente.

Fontes oficiais: https://github.com/VAST-AI-Research/TripoSR · https://github.com/TencentARC/InstantMesh · https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1 · https://github.com/microsoft/TRELLIS.2 · https://github.com/nv-tlabs/lyra · https://github.com/facebookresearch/vggt.


## Controle de uso e desempenho dos modelos de IA

No modal **Gerenciar IA**, cada modelo tem a opção **Usar este modelo nas reconstruções**. Desmarque-a para impedir que o motor seja executado nas próximas gerações. As escolhas ficam salvas em `data/ai_model_settings.json` e persistem entre reinicializações do servidor.

Os motores InstantMesh, Hunyuan3D-2.1, TRELLIS.2-4B, Lyra 2.0 e VGGT-1B exibem o aviso: **“Este modelo de IA é lento e precisa de grande poder computacional.”** TripoSR também pode exigir GPU dedicada, mas tende a ser uma opção comparativamente mais leve.

As configurações são independentes: desativar um motor não desativa seu concorrente. Se todos os motores de uma categoria forem desativados, o pipeline segue com os fallbacks já existentes (billboard/proxy procedural). As alterações passam a valer nas próximas reconstruções; uma geração que já está em andamento não é interrompida.

A API `GET /api/models/settings` consulta as escolhas e `POST /api/models/settings` salva um objeto `{"settings":{"triposr":true,"instantmesh":false}}`. Antes de qualquer configuração ser salva pelo modal, as antigas variáveis `PHOTO2GAME_ENABLE_...` continuam sendo respeitadas. Depois que o usuário salva suas escolhas, elas passam a prevalecer.


## Processamento geométrico opcional com Open3D

O Open3D é uma dependência opcional e não é instalado junto com o ambiente principal. Ele complementa o pipeline existente com limpeza topológica, cálculo de normais e simplificação de malhas para gerar um proxy geométrico separado, destinado a colisões e processamento posterior.

Instale-o no ambiente Python compatível com sua instalação:

```bash
pip install open3d
```

O GLB visual original nunca é sobrescrito: o resultado é gravado em `projects/<id>/geometry/open3d/collider_simplificado.glb`, sem texturas/UVs, pois seu uso é geométrico. A malha visual texturizada continua sendo a fonte de renderização.

Verifique a disponibilidade em `GET /api/status` (campo `geometry.open3d`) ou `GET /api/dependencies`. Para gerar o proxy de um projeto existente:

```http
POST /api/geometry/process/<project_id>
Content-Type: application/json

{"path":"cenario.glb","target_triangles":50000}
```

O campo `path` deve apontar para um arquivo de malha dentro da pasta do próprio projeto. `target_triangles` aceita valores entre 100 e 500000. A resposta informa a quantidade de faces, dimensões, caminho do artefato e uso pretendido. O endpoint rejeita caminhos fora do projeto e formatos não suportados.

**Limite desta etapa:** simplificação e limpeza não reconstroem superfícies ausentes nem recuperam a geometria oculta na fotografia. Fusão TSDF/ICP exige imagens de múltiplas vistas, poses e calibração consistentes; por isso não é executada sobre uma foto única nem é simulada com dados inventados.


### Fusão multivista: MapAnything + Meshroom/AliceVision

A etapa adicional open3d_fusion.py combina os dois GLBs candidatos concluídos em uma geometria independente. Ela não altera cenario.glb, os GLBs originais, o projeto .mg nem os arquivos intermediários dos motores.

1. Execute MapAnything e Meshroom/AliceVision no mesmo projeto e aguarde ambas as tarefas concluírem.
2. No painel **Gerenciar IA**, use **Alinhar e fundir os dois candidatos**.
3. O pipeline estima a razão de escala inicial pelos diagonais das caixas delimitadoras, centraliza as malhas, executa registro global FPFH/RANSAC e refinamento ICP ponto-a-plano.
4. Os pontos alinhados são combinados, reduzidos por voxel, filtrados por outliers e reconstruídos como uma única superfície Poisson. A malha recebe limpeza topológica e simplificação.
5. O resultado fica em projects/<id>/geometry/fusion/geometria_unificada_open3d.glb e os indicadores de alinhamento/fusão são registrados em meta.json.

API: POST /api/geometry/fuse/<project_id> com JSON contendo mapanything_job_id, alicevision_job_id, voxel_size (0.002–0.25) e target_triangles (1.000–500.000). O GLB é um candidato sem textura para inspeção; a prévia do viewer não cria colliders Rapier e não substitui automaticamente a cena editável ou a exportação.

**Confiabilidade e limites:** a escala SfM do Meshroom pode ser arbitrária. A normalização inicial por bounding box é uma estimativa, não calibração métrica; FPFH/RANSAC e ICP precisam convergir e o endpoint rejeita registros com fitness baixo. As superfícies duplicadas são consolidadas por voxelização e uma reconstrução Poisson, não por uma operação booleana exata entre sólidos. Poisson pode suavizar estruturas finas ou fechar pequenas aberturas. Áreas não observadas continuam ausentes. Valide visualmente o candidato e confira ransac_fitness, icp_fitness, icp_inlier_rmse e o fator de escala antes de utilizá-lo.


### Toolchain geométrica complementar: Trimesh, PCL, MeshLab e CloudCompare

A etapa de fusão Open3D agora é acompanhada por adaptadores opcionais para inspeção, limpeza e validação. Cada ferramenta tem uma responsabilidade explícita; nenhuma é considerada instalada apenas por existir no código.

| Ferramenta | Responsabilidade implementada |
|---|---|
| **Open3D** | Registro FPFH/RANSAC, refinamento ICP, fusão voxel/Poisson e limpeza da superfície. |
| **Trimesh** | Carregamento de GLB/GLTF/OBJ/PLY/STL, inspeção de faces, componentes, normais, dimensões, watertight e volume; limpeza básica e exportação de candidato separado. |
| **MeshLab Server** | Filtros de remoção de faces/vértices duplicados, faces nulas, vértices não referenciados, reparo de arestas não manifold e simplificação quadric. Executado apenas quando solicitado e quando meshlabserver está no PATH. |
| **CloudCompare** | Amostragem de malha para nuvem de pontos PLY, útil para inspeção e como entrada de filtros de nuvem. Executado apenas quando solicitado e quando CloudCompare está no PATH. |
| **PCL** | Filtro StatisticalOutlierRemoval sobre nuvem PLY/PCD/XYZ/PTS, usando bindings Python PCL instalados no mesmo ambiente do servidor. |

#### Diagnóstico e endpoints

- GET /api/geometry/toolchain/status: informa disponibilidade detectada de cada ferramenta.
- GET /api/status: inclui o diagnóstico em geometry.toolchain.
- POST /api/geometry/validate/<project_id>: valida uma malha Trimesh e aceita meshlab=true e/ou cloudcompare=true para gerar artefatos adicionais.
- POST /api/geometry/clean/<project_id>: engine=trimesh ou engine=meshlab gera uma malha limpa separada.
- POST /api/geometry/pcl-filter/<project_id>: filtra uma nuvem de pontos com PCL.

Exemplo de validação:

```json
{
  "path": "geometry/fusion/geometria_unificada_open3d.glb",
  "meshlab": false,
  "cloudcompare": false
}
```

Exemplo de limpeza Trimesh:

```json
{
  "path": "geometry/fusion/geometria_unificada_open3d.glb",
  "engine": "trimesh",
  "target_triangles": 180000
}
```

Os resultados são armazenados em geometry/cleaning, geometry/validation e geometry/pcl. A malha de entrada nunca é sobrescrita. O relatório Trimesh da fusão Open3D também é gravado automaticamente em meta.json. A propriedade valid_for_physics só é verdadeira quando a malha é fechada, possui orientação consistente e representa um volume; mesmo assim, a escala, a concavidade e a decomposição em colliders ainda precisam ser avaliadas antes de usar a malha na física Rapier.

#### Instalação opcional

O pacote principal continua leve. Instale as ferramentas separadamente no mesmo host do servidor:

```bash
pip install open3d trimesh
```

- **MeshLab:** instale a distribuição desktop que inclui MeshLab Server/meshlabserver e adicione o executável ao PATH.
- **CloudCompare:** instale o aplicativo e disponibilize CloudCompare/CloudCompare.exe no PATH.
- **PCL:** instale PCL e os bindings Python compatíveis com a versão do Python e do compilador do ambiente; o módulo usado pelo adaptador é pcl. O projeto não baixa nem compila PCL automaticamente.

A ausência de MeshLab, CloudCompare ou PCL não bloqueia o pipeline Open3D/Trimesh. Os endpoints retornam erro explícito quando uma ferramenta solicitada não está instalada. O workflow Open3D fusion safety tests verifica compilação, validação Trimesh e testes dos adaptadores sem exigir a instalação dos três aplicativos externos.

**Limitações:** os adaptadores de MeshLab e CloudCompare chamam os executáveis locais; o CI de sintaxe não substitui teste com esses programas instalados. PCL está integrado para StatisticalOutlierRemoval, não para registro ICP nesta etapa. CloudCompare gera uma nuvem amostrada; não é tratado como motor de fusão de malhas. A validação geométrica não garante que um collider seja seguro ou adequado para o jogo.


## Reconstrução métrica multivista com MapAnything

O MapAnything é integrado como um motor opcional e isolado. O servidor Flask não importa PyTorch nem MapAnything diretamente: ele verifica um executável Python dedicado, recebe de 2 a 30 fotografias do mesmo ambiente, cria uma tarefa assíncrona e inicia `mapanything_worker.py` nesse ambiente.

### Ambiente Python separado

O projeto oficial recomenda Python 3.12 e permite instalar PyTorch de acordo com a versão de CUDA/CPU do equipamento. Crie um ambiente separado, instale primeiro a combinação correta de PyTorch e depois o pacote oficial:

```bash
python3.12 -m venv .venv-mapanything
# Linux/macOS:
source .venv-mapanything/bin/activate
# Windows PowerShell:
# .venv-mapanything\\Scripts\\Activate.ps1

python -m pip install --upgrade pip
# Instale torch/torchvision conforme a matriz oficial PyTorch para sua CPU/CUDA.
python -m pip install torch torchvision
python -m pip install "git+https://github.com/facebookresearch/map-anything.git"
```

Configure o servidor Photo2Game3D para apontar para o Python desse ambiente:

```bash
# Linux/macOS
export PHOTO2GAME_MAPANYTHING_PYTHON="/caminho/photo2game3D/.venv-mapanything/bin/python"

# Windows PowerShell
$env:PHOTO2GAME_MAPANYTHING_PYTHON = "C:\\caminho\\photo2game3D\\.venv-mapanything\\Scripts\\python.exe"

# Opcional: substituir o checkpoint padrão
export PHOTO2GAME_MAPANYTHING_MODEL="facebook/map-anything-apache"
```

Reinicie o servidor Flask após configurar a variável. O token `HF_TOKEN` pode ser fornecido no ambiente do servidor se a política de acesso do Hugging Face exigir autenticação; não coloque tokens no código ou no navegador. O checkpoint padrão é `facebook/map-anything-apache`, variante Apache 2.0. O repositório de código também é Apache 2.0, mas a licença do checkpoint deve ser verificada separadamente.

### Utilização no aplicativo

1. Gere ou abra um projeto Photo2Game3D.
2. Abra **Gerenciar IA** e confira o indicador **MapAnything**.
3. Selecione de 2 a 30 fotografias do mesmo ambiente, preferencialmente com sobreposição visual e deslocamento entre posições.
4. Inicie **Reconstruir ambiente com MapAnything**.
5. A interface acompanha o progresso da tarefa sem bloquear a requisição inicial e apresenta links para o GLB e o relatório JSON ao concluir.

A API de diagnóstico é `GET /api/mapanything/status`. O início é `POST /api/mapanything/reconstruct/<project_id>` com múltiplos arquivos no campo `images`; a resposta HTTP 202 contém `job_id`. Consulte `GET /api/mapanything/jobs/<project_id>/<job_id>` para acompanhar a tarefa.

Os arquivos ficam isolados em `projects/<id>/mapanything/<job_id>/`; os uploads são normalizados para JPEG antes da inferência. O resultado é `output/mapanything_scene.glb`, acompanhado de `output/mapanything_metadata.json`. O relatório registra quantidade de vistas, vértices, triângulos, confiança, poses de câmera, intrínsecos e fatores de escala quando retornados pelo modelo.

### Geometria, coordenadas e limites

O worker usa `MapAnything.from_pretrained`, `load_images` e `model.infer` com resolução de entrada 518, inferência memory-efficient e minibatch 1. A saída densa `pts3d` é convertida em superfícies coloridas por vértice, com filtragem pela máscara e confiança. As coordenadas OpenCV são convertidas para o referencial Y-up do Three.js.

**Limites desta primeira integração:**
- As superfícies das diferentes vistas são mantidas como componentes separados no GLB. Ainda não há fusão TSDF/ICP nem remoção de sobreposições entre vistas.
- Uma área ocluída e não observada não é recuperada apenas por executar MapAnything.
- O GLB é um candidato de reconstrução independente. O botão **Visualizar no palco (sem colisão)** carrega uma prévia isolada no visualizador Three.js e permite removê-la; essa prévia não cria colliders Rapier e não entra na exportação normal da cena. O resultado não substitui automaticamente `cenario.glb` nem altera o estado editável do projeto.
- A inferência em CPU pode ser muito lenta. A disponibilidade de CUDA é detectada e exibida, mas a memória/VRAM necessária depende da quantidade e resolução das imagens.
- O pipeline principal, o Open3D e os demais motores continuam utilizáveis mesmo quando MapAnything não está instalado.

Fonte técnica e instruções oficiais: https://github.com/facebookresearch/map-anything

## Fotogrametria multivista com AliceVision / Meshroom

O Photo2Game3D integra AliceVision por meio do executável de lote do Meshroom (meshroom_batch). O aplicativo não importa módulos nativos AliceVision no servidor Flask: executa o Meshroom em subprocesso, em ambiente separado, e acompanha uma tarefa assíncrona.

### Instalação e configuração

1. Baixe e instale uma distribuição oficial do Meshroom que inclua meshroom_batch e os binários AliceVision.
2. Verifique o executável no terminal com meshroom_batch --help.
3. Configure o caminho absoluto antes de iniciar o servidor:

```powershell
$env:PHOTO2GAME_MESHROOM_BATCH = "C:\Program Files\Meshroom\meshroom_batch.exe"
python server.py
```

Se meshroom_batch estiver no PATH, a variável é opcional. O status é exposto em GET /api/alicevision/status. O executável precisa ter acesso aos binários e bibliotecas da própria distribuição Meshroom; copiar apenas meshroom_batch isoladamente não é suficiente.

### Utilização

1. Gere ou abra um projeto e acesse Gerenciar IA.
2. Verifique o indicador AliceVision / Meshroom.
3. Selecione de 2 a 100 fotografias do mesmo ambiente, com sobreposição consistente e variação de posição.
4. Inicie a reconstrução. A API responde com HTTP 202 e a interface consulta o progresso até a conclusão.
5. Abra o GLB candidato, o relatório ou carregue a prévia isolada no palco.

Endpoints:
- GET /api/alicevision/status
- POST /api/alicevision/reconstruct/<project_id> com arquivos multipart no campo images
- GET /api/alicevision/jobs/<project_id>/<job_id>

Arquivos ficam em projects/<id>/alicevision/<job_id>/, incluindo fotografias normalizadas, projeto Meshroom, cache gerado pelo próprio Meshroom, log e saída. O worker procura primeiro texturedMesh.obj e depois outras malhas OBJ/PLY; converte para alicevision_scene.glb com Trimesh e grava alicevision_metadata.json.

### Limitações e validação

- A barra de progresso é estimada pelo tempo decorrido: Meshroom batch não fornece nesta integração uma API estável de progresso por nó. O log é a fonte de diagnóstico.
- O sucesso depende de textura, foco, exposição, sobreposição, baseline, calibração e recursos de hardware. Fotografias sem correspondências suficientes podem não produzir nuvem densa ou malha.
- A escala SfM pode ser arbitrária sem referência métrica; não assuma que as dimensões do GLB estejam em metros.
- O GLB é um candidato isolado, não substitui cenario.glb, não cria colliders Rapier e não entra automaticamente na exportação principal do viewer.
- Meshroom/AliceVision tem dependências e requisitos de hardware próprios. Confira a documentação e a licença da versão distribuída, incluindo componentes e codecs de terceiros.

Documentação oficial: https://github.com/alicevision/meshroom · https://github.com/alicevision/AliceVision

## Integração do Meshroom Desktop e projetos nativos

O processamento Meshroom já é executado pelo Photo2Game3D em modo batch. Esta camada adicional preserva o projeto nativo `photogrammetry.mg` e disponibiliza os artefatos necessários para continuar a edição e a inspeção no Meshroom Desktop.

- O processamento padrão usa o pipeline `photogrammetry` oficial.
- A API está disponível com os nomes `/api/meshroom/*`; os caminhos antigos `/api/alicevision/*` continuam ativos por compatibilidade.
- Ao concluir, a interface oferece o GLB candidato, o relatório JSON, o projeto `.mg` e o log.
- Para continuar o trabalho, baixe o arquivo `.mg`, abra o Meshroom Desktop da mesma versão compatível e carregue o projeto. Mantenha o diretório de cache da tarefa junto ao projeto; o projeto Meshroom depende dos resultados intermediários armazenados no cache.
- O projeto nativo é a fonte editável do grafo Meshroom. O GLB é apenas uma exportação de visualização/intercâmbio e não preserva o grafo de nós.
- A integração não tenta iniciar uma aplicação desktop na máquina do navegador: o servidor pode estar remoto, portanto a abertura é feita pelo usuário no Meshroom instalado localmente.

O comando batch segue a CLI oficial: `meshroom_batch --pipeline photogrammetry --input <pasta> --output <saída> --save <projeto.mg> --forceCompute`. Consulte a documentação de [meshroom_batch](https://meshroom-manual.readthedocs.io/en/latest/command-line/batch.html) e [instalação do Meshroom](https://meshroom-manual.readthedocs.io/en/latest/getting-started/install/index.html).



## Decomposição convexa e integração controlada com Rapier

A etapa de colisão usa **CoACD** como dependência opcional para decompor uma malha em hulls convexos. Instale no mesmo ambiente Python do servidor:

```bash
pip install coacd
```

O GLB visual não é simplificado nem sobrescrito. A decomposição grava `geometry/rapier/colliders_rapier.json` (vértices dos hulls no espaço local da cena GLB) e `colliders_preview.glb` para inspeção. Limites: 64 hulls, 256 vértices por hull, 8.192 vértices totais e 1,5 milhão de triângulos na origem.

- `POST /api/geometry/rapier/decompose/<project_id>`: gera candidato CoACD.
- `POST /api/geometry/rapier/approve/<project_id>`: registra aprovação explícita; requer `approved: true` e candidato correspondente.
- `GET /api/geometry/rapier/approved/<project_id>`: retorna o manifesto aprovado.

No viewer, gere o candidato, inspecione a prévia e marque a confirmação antes de **Aprovar e integrar na cena principal**. O viewer carrega a malha visual original e cria colliders convexos estáticos com `Rapier.ColliderDesc.convexHull`. Ao reabrir o projeto, um manifesto aprovado é reaplicado automaticamente. A exportação da cena leva a malha visual; colliders são dados físicos runtime e não são exportados como geometria visível.

**Limites:** CoACD é uma aproximação e pode preencher cavidades ou lacunas pequenas. A aprovação é uma ação manual, não uma certificação automática de fidelidade física. A decomposição não corrige escala arbitrária de SfM nem recupera áreas não observadas. O CI valida parâmetros, status e sintaxe, mas não executa CoACD real nem mede estabilidade/performance do Rapier em dispositivo-alvo.


## Avaliação visual multimodal (VLM) do pipeline híbrido

O avaliador VLM é desacoplado do gerador de ativos. A seleção e configuração por projeto é feita no painel **Pipeline híbrido de ativos 3D**.

- Provedores registrados: Qwen-VL-Chat, Moondream2, DeepSeek-VL-Chat, LLaVA 1.6 34B, Kosmos-2 e endpoint OpenAI-compatible.
- Qwen-VL-Chat e Moondream2 podem executar localmente via Transformers. Os outros modelos podem ser usados por endpoint remoto compatível; Qwen/Moondream também aceitam endpoint remoto.
- Chaves de API não são gravadas no projeto. Configure `PHOTO2GAME_VLM_API_KEY` (ou a variável legada `PHOTO2GAME_VISION_API_KEY`) no ambiente do servidor.
- Endpoint/modelo podem ser definidos no painel ou por `PHOTO2GAME_VLM_API_URL` e `PHOTO2GAME_VLM_MODEL`.
- Para Moondream local: instale `accelerate` e informe o ID do Hugging Face ou o caminho local em **Caminho ou ID do modelo local**. O modelo pode ser baixado pelo Transformers na primeira execução.
- Para Qwen local: informe `Qwen/Qwen-VL-Chat` ou o diretório local; a compatibilidade depende das versões de Transformers e dos requisitos do checkpoint.
- Endpoints remotos precisam aceitar Chat Completions com imagens base64 e resposta JSON. O endpoint deve apontar para a rota completa de chat completions.
- A crítica exige seis PNGs realmente renderizados. O backend tenta primeiro pyrender/EGL e usa o renderer Trimesh/pyglet como fallback. Instalação opcional: `pip install pyrender PyOpenGL pyglet`; o ambiente gráfico/headless também precisa oferecer EGL ou backend OpenGL compatível.
- O modo **Somente métricas geométricas** funciona sem VLM. Ele não cria scores perceptuais.
- A validação combina Trimesh com verificações Open3D opcionais. As métricas geométricas não equivalem à fidelidade visual e não substituem testes de colisão.
- Operações de refinamento são limitadas a escala por eixo, escala uniforme e translação por eixo, com limites de magnitude. A resposta do VLM é validada antes de ser aplicada.
- Aprovação visual publica `hybrid/approved_visual.glb` e permite carregá-lo no viewer. A decomposição e aprovação dos colliders Rapier continuam independentes.

Variáveis de ambiente:

```bash
PHOTO2GAME_VLM_PROVIDER=qwen_vl_chat
PHOTO2GAME_VLM_API_URL=http://127.0.0.1:8000/v1/chat/completions
PHOTO2GAME_VLM_MODEL=Qwen/Qwen-VL-Chat
PHOTO2GAME_VLM_API_KEY=...
PHOTO2GAME_VLM_LOCAL_MODEL_PATH=
PHOTO2GAME_VLM_DEVICE=auto
PHOTO2GAME_VLM_TIMEOUT=180
```

Não configure uma chave real no repositório, README ou arquivos de projeto.


## Refinamento geométrico semântico por componente

A revisão VLM agora recebe um inventário dos nós geométricos reais do GLB: identificador estável `component_id`, nó, geometria, bounds, dimensões, contagem de faces/vértices, tipo visual e presença de UV. Esse inventário é incluído no prompt multimodal.

Para correções locais, o VLM deve retornar `scale_component`, `translate_component` ou `rotate_component`, incluindo `component_id` e `target_node` copiados do inventário. O backend valida a associação contra o GLB da versão revisada e descarta alvos inexistentes ou inconsistentes.

As operações locais alteram somente a transformação do nó selecionado na cena Trimesh. Não reescrevem vértices, faces, índices UV ou materiais do componente; os demais nós permanecem inalterados. A versão de origem é imutável e cada refinamento cria outro GLB versionado. A UI mostra o inventário e os componentes modificados.

**Limite explícito:** o escopo de edição atual é o nó geométrico GLB e, quando existem, suas ilhas de faces desconectadas (connected components). Essas ilhas podem ser separadas com submesh e transformadas individualmente. Se uma porta, janela ou detalhe estiver topologicamente conectado ao restante da superfície dentro da mesma ilha, ainda não é isolado como região semântica de faces; nesse caso é necessária segmentação semântica/face-level antes de editar essa região. As operações globais antigas permanecem disponíveis apenas como escopo global separado, não podem ser misturadas com operações locais numa mesma revisão.



## Geometry and visual processing modules

The repository now includes seven focused processing modules, connected to the Flask API where applicable:

- uv_mapping.py: UV inspection, deterministic planar/box UV generation, and normalization. It does not claim automatic seam-aware atlas packing.
- texture_projection.py: calibrated camera projection to vertex colors and per-triangle barycentric baking into a UV atlas. Camera convention: +Z forward, top-left image origin, 4x4 world-to-camera and 3x3 intrinsics.
- mask_editor.py: non-destructive raster mask painting, add/subtract/intersect/replace, dilation, erosion and feathering.
- semantic_surface_segmentation.py: existing six-view face-ID/depth projection and connected face-region association.
- mesh_repair.py: conservative vertex merge, degenerate/duplicate face removal, unreferenced vertex cleanup, optional hole filling and normal repair.
- mesh_optimization.py: optional quadric decimation, voxel remeshing and LOD generation. Decimation depends on a compatible Trimesh simplification backend.
- glb_validator.py: GLB header/reimport checks, finite geometry, face indices, UVs, node/mesh presence and material/texture reporting.

### Processing API

All endpoints require an existing project ID and accept multipart form data:

- POST /api/processing/<project_id>/uv — field glb; optional method=auto|planar|box|preserve.
- POST /api/processing/<project_id>/texture-bake — fields glb plus image and camera matrices for one view, or repeated images fields plus cameras (JSON list with one world_to_camera 4x4 and intrinsics 3x3 per image); optional resolution (64–8192). Composites covered texels from multiple calibrated views into one base-color UV atlas.
- POST /api/processing/<project_id>/texture-project — vertex-color projection alternative; this is not a UV atlas bake.
- POST /api/processing/<project_id>/mask — field mask; optional operation=paint|combine|dilate|erode|feather, plus mask2, mode, points, radius and value as required.
- POST /api/processing/<project_id>/repair — field glb; optional fill_holes=true|false.
- POST /api/processing/<project_id>/optimize — field glb; mode=decimate (optional target_faces) or mode=voxel_remesh (optional pitch).
- POST /api/processing/<project_id>/validate-glb — field glb; optional strict=true|false; returns HTTP 422 when validation fails.
- Semantic face-mask APIs remain under /api/hybrid/segmentation/...

Outputs are stored under projects/<project_id>/processing/ and returned as project URLs. Source uploads are not overwritten. UV baking requires calibrated camera matrices; inaccurate calibration or mismatched image/mesh coordinates will produce incorrect projection. Multiple photographs can be composited in one bake using a calibrated camera record per image. Current blending is a per-texel average; exposure compensation, advanced seam blending and automatic multi-camera calibration remain future improvements.

### Current technical boundaries

- UV generation currently offers planar and dominant-axis box projections. It is not a full seam-aware unwrap/packing solver.
- UV atlas baking uses triangle rasterization and barycentric interpolation. Occluded geometry is rejected by the atlas-space depth buffer only where UVs overlap; it is not a substitute for a complete multi-camera visibility solution.
- The mask editor backend provides editing primitives and an API. A fully interactive brush/overlay workflow in the 3D viewer is still a UI task.
- Mesh repair is conservative. Hole filling can close intentional openings; inspect the report and candidate before approval.
- Voxel remeshing can close gaps and remove thin details. Quadric decimation requires a compatible backend and is not silently replaced by a fake simplifier.
- LOD generation can fail if the simplification backend is absent. This is reported as an error.
- GLB validation checks structural and asset properties after reimport; it does not guarantee pixel-identical rendering across engines or prove Rapier collision behavior.
- No SAM/SAM2, GroundingDINO, automatic camera calibration, or real-world reconstruction inference is introduced by these modules.

## Módulos de processamento geométrico e visual

O repositório agora contém sete módulos especializados, conectados à API Flask quando aplicável:

- uv_mapping.py: inspeção, geração determinística de UVs planares/por caixa e normalização. Ainda não é um empacotador automático de ilhas com costuras inteligentes.
- texture_projection.py: projeção calibrada para cores por vértice e bake por interpolação baricêntrica de triângulos em atlas UV. Convenção: câmera +Z para frente, origem da imagem no canto superior esquerdo, matriz world-to-camera 4x4 e intrínsecos 3x3.
- mask_editor.py: pintura não destrutiva de máscaras, união/subtração/interseção/substituição, dilatação, erosão e suavização.
- semantic_surface_segmentation.py: projeção existente de IDs/depth nas seis vistas e associação de regiões conectadas de faces.
- mesh_repair.py: união conservadora de vértices, remoção de faces degeneradas/duplicadas, limpeza de vértices não referenciados, preenchimento opcional de buracos e correção de normais.
- mesh_optimization.py: decimação quadric, remesh por voxel e geração de LOD. A decimação depende de backend compatível com a versão do Trimesh.
- glb_validator.py: validação do cabeçalho GLB, reimportação, geometria finita, índices de faces, UVs, nós/malhas e relatório de materiais/texturas.

### API de processamento

Todos os endpoints exigem um ID de projeto existente e recebem dados multipart:

- POST /api/processing/<project_id>/uv — campo glb; opcional method=auto|planar|box|preserve.
- POST /api/processing/<project_id>/texture-bake — campos glb e image com matrizes de câmera para uma vista, ou múltiplos campos images e cameras (lista JSON com world_to_camera 4x4 e intrinsics 3x3 por imagem); resolution opcional (64–8192). Combina texels visíveis de várias vistas calibradas em um atlas UV base-color.
- POST /api/processing/<project_id>/texture-project — alternativa de projeção por cores de vértices; não é bake de atlas UV.
- POST /api/processing/<project_id>/mask — campo mask; opcional operation=paint|combine|dilate|erode|feather, além de mask2, mode, points, radius e value, conforme a operação.
- POST /api/processing/<project_id>/repair — campo glb; opcional fill_holes=true|false.
- POST /api/processing/<project_id>/optimize — campo glb; mode=decimate (target_faces opcional) ou mode=voxel_remesh (pitch opcional).
- POST /api/processing/<project_id>/validate-glb — campo glb; opcional strict=true|false; retorna HTTP 422 quando a validação falha.
- As APIs de segmentação semântica por faces continuam em /api/hybrid/segmentation/...

Os resultados ficam em projects/<project_id>/processing/ e são retornados como URLs do projeto. Os arquivos de origem não são sobrescritos. O bake UV exige matrizes de câmera calibradas; calibração incorreta ou coordenadas incompatíveis entre imagem e malha produzem projeção incorreta. É possível combinar várias fotografias em um único bake, fornecendo um registro de câmera calibrada por imagem. A mistura atual usa média por texel; compensação de exposição, mistura avançada de costuras e calibração multivista automática ainda são melhorias futuras.

### Limites técnicos atuais

- A geração UV oferece projeção planar e por eixos dominantes. Não é um algoritmo completo de unwrap/packing com otimização de costuras.
- O bake UV usa rasterização de triângulos e interpolação baricêntrica. A rejeição de oclusão pelo depth buffer ocorre no espaço do atlas apenas quando UVs se sobrepõem; isso não substitui uma solução completa de visibilidade multivista.
- O editor de máscaras possui primitivas e API de edição. Uma experiência totalmente interativa de pincel/overlay no viewer 3D ainda é uma tarefa de interface.
- O reparo de malha é conservador. Preencher buracos pode fechar aberturas intencionais; inspecione o relatório e o candidato antes de aprovar.
- Remesh por voxel pode fechar vãos e eliminar detalhes finos. Decimação quadric exige backend compatível e não é substituída silenciosamente por um simplificador fictício.
- A geração de LOD pode falhar quando o backend de simplificação não está instalado. O erro é informado.
- A validação GLB verifica estrutura e recursos após reimportação; não garante renderização pixel a pixel idêntica em todas as engines nem comprova o comportamento de colisão Rapier.
- Estes módulos não integram SAM/SAM2, GroundingDINO, calibração automática de câmeras nem inferência real de reconstrução.


## Interactive 3D mask editor and GroundingDINO + SAM2

The viewer now provides an interactive face-level mask editor:

- Raycast selection of individual mesh faces by mouse click.
- Add/remove selection with Shift/Alt and Select/Paint/Erase modes.
- Screen-space brush radius for painting and erasing visible triangles.
- One-ring contour expansion and contraction.
- Translucent face overlay in the Three.js viewport; original geometry, UVs and materials are not mutated by the editor.
- Save a manual selection as semantic face regions against the active hybrid version. Selected mesh node names must correspond to the node names in that hybrid GLB.
- Text prompt selection (for example, "door", "window", or "roof") using GroundingDINO box detection followed by SAM2 segmentation on six calibrated viewer snapshots. The generated masks are projected through the existing face-ID/depth maps; the user can then correct the region manually.

### AI setup

GroundingDINO and SAM2 are optional local dependencies. Their model weights/configurations are not bundled with the repository. Install the official upstream projects and configure:

- PHOTO2GAME_GROUNDINGDINO_CONFIG
- PHOTO2GAME_GROUNDINGDINO_CHECKPOINT
- PHOTO2GAME_SAM2_CONFIG
- PHOTO2GAME_SAM2_CHECKPOINT

The adapter uses CUDA when PyTorch reports CUDA availability, otherwise CPU. GET /api/hybrid/segmentation/status reports package/configuration readiness. The text-selection endpoint is POST /api/hybrid/segmentation/<pid>/<version>/text-prompt, with prompt, label, min_votes and six PNG fields named image_front, image_back, image_left, image_right, image_top, and image_front_three_quarter.

The viewer captures 768×768 images using camera pose/focal metadata from the semantic face-ID manifest. The same hybrid GLB version must be loaded in the viewer for camera alignment and manual node/face mapping to be valid. Text selection is an initial proposal, not ground truth: inspect the overlay and use the manual brush/contour tools before refining or approving the region. Hidden surfaces are not inferred.

## Editor visual de máscaras 3D e GroundingDINO + SAM2

O viewer agora oferece um editor interativo de máscaras no nível das faces:

- Seleção de faces individuais por raycast com clique do mouse.
- Adição/remoção com Shift/Alt e modos Selecionar/Pintar/Apagar.
- Raio de pincel em espaço de tela para pintar e apagar triângulos visíveis.
- Expansão e contração do contorno por um anel de adjacência.
- Overlay translúcido das faces selecionadas no viewport Three.js; o editor não altera diretamente a geometria, UVs ou materiais originais.
- Salvar uma seleção manual como região semântica da versão híbrida ativa. Os nomes dos nós da malha selecionada precisam corresponder aos nomes de nós do GLB híbrido.
- Seleção por comando de texto (por exemplo, "porta", "janela" ou "telhado"), usando GroundingDINO para detectar caixas e SAM2 para segmentar cada caixa em seis capturas calibradas do viewer. As seis máscaras geradas são projetadas pelos mapas existentes de IDs/profundidade; depois o usuário pode corrigir manualmente a região.

### Configuração da IA

GroundingDINO e SAM2 são dependências locais opcionais; os pesos e arquivos de configuração dos modelos não são incluídos no repositório. Instale os projetos oficiais e configure:

- PHOTO2GAME_GROUNDINGDINO_CONFIG
- PHOTO2GAME_GROUNDINGDINO_CHECKPOINT
- PHOTO2GAME_SAM2_CONFIG
- PHOTO2GAME_SAM2_CHECKPOINT

O adaptador usa CUDA quando o PyTorch detecta CUDA; caso contrário, usa CPU. GET /api/hybrid/segmentation/status informa se os pacotes e configurações estão disponíveis. O endpoint de seleção textual é POST /api/hybrid/segmentation/<pid>/<version>/text-prompt, com prompt, label, min_votes e seis arquivos PNG: image_front, image_back, image_left, image_right, image_top e image_front_three_quarter.

O viewer captura imagens 768×768 usando a posição/focal das câmeras do manifesto de IDs semânticos. A mesma versão do GLB híbrido precisa estar carregada no viewer para que o alinhamento de câmeras e o mapeamento manual de nós/faces sejam válidos. A seleção textual é uma proposta inicial, não uma verdade absoluta: confira o overlay e use o pincel/contorno manual antes de refinar ou aprovar a região. Superfícies ocultas não são inferidas.
