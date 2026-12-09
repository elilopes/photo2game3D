// Ponto de entrada do viewer.
//
// Fluxo: foto -> /api/generate (relevo + sugestão de cores) -> o ambiente aparece no teste ao vivo ->
// o usuário anda, pula e ajusta no painel -> "Exportar" monta o GLB a partir da CENA AO VIVO e manda para
// /api/export, que converte para FBX, OBJ e .blend. Teste e arquivo saem do mesmo estado (S).
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { createPhysics, groundY, RAPIER } from './physics.js';
import { Character } from './character.js';
import { Input } from './input.js';
import { Stage } from './stage.js';
import { newState, migrate, History } from './state.js';
import { scatter } from './library.js';
import { mountPanel } from './panel.js';
import { clamp } from './util.js';

const $ = id => document.getElementById(id);
const $status = $('status'), $warn = $('warn'), $fps = $('fps'), $links = $('links'), $photoName = $('photo-name');
const $photo = $('photo'), $glb = $('glb');
const $modeTest = $('mode-test'), $modeEdit = $('mode-edit');

const FIXED = 1 / 60;               // passo de física (s)
const SCENE_SAVE_DELAY = 400;       // ms

// ---------- estado global ----------------------------------------------------------------------
let S = newState();                 // única fonte da verdade do projeto
let pid = null;                     // id do projeto no servidor ('novo' = GLB de teste ainda não exportado)
let mode = 'test';                  // 'test' | 'edit'
const hist = new History();

// ---------- renderer, cena, câmera ------------------------------------------------------------
const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
document.body.prepend(renderer.domElement);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(60, window.innerWidth / window.innerHeight, 0.1, 700);
const gltfLoader = new GLTFLoader();
let mapAnythingPreview = null;
let completedMapAnythingJobId = null;
let completedAliceVisionJobId = null;

// ---------- física, palco, personagem, entrada -----------------------------------------------
const world = await createPhysics();
const stage = new Stage(scene, world);
const input = new Input(renderer.domElement);
const character = new Character(world, S.character);
scene.add(character.root);

const orbit = new OrbitControls(camera, renderer.domElement);
orbit.enabled = false;
orbit.enableDamping = true;

// ---------- painel de ajustes ------------------------------------------------------------------
const panel = mountPanel({
  getS: () => S,
  commit: (next, { live }) => apply(next, live),
  history: hist,
  stage,
  onExport: () => exportScene(),
});

// Aplica uma versão do estado no palco e no personagem. live = só visual (arrastando um controle).
function apply(next, live = false) {
  S = next;
  stage.sync(S, live);
  character.applyConfig(S.character);
  if (!live) queueSave();
}

// Troca de projeto: monta tudo, zera o histórico e posiciona o personagem.
function setProject(next, id) {
  clearMapAnythingPreview();
  // Never allow undo/redo to restore objects or texture canvases from a previous project.
  if (typeof maskOverlays !== "undefined") {
    for (const [mesh, overlay] of maskOverlays) { scene.remove(overlay); overlay.geometry.dispose(); }
    maskOverlays.clear(); maskSelection.clear();
    for (const [mesh, layer] of textureLayers) {
      const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      materials.forEach((mat, index) => { if (mat) { mat.map = layer.originalMaps[index] ?? null; mat.needsUpdate = true; } });
      layer.texture.dispose();
    }
    textureLayers.clear(); cloneBrushSource=null; maskUndoStack.length = 0; maskRedoStack.length = 0;
    updateMaskHistoryButtons();
  }
  completedMapAnythingJobId = null;
  completedAliceVisionJobId = null;
  pid = id;
  S = next;
  stage.sync(S, false);
  character.applyConfig(S.character);
  resetCharacter();
  hist.reset(JSON.stringify(S));
  panel.render();
  queueSave();
}

function resetCharacter() {
  const x = S.spawn[0], z = S.spawn[2];
  const y = groundY(world, x, z, character.collider) ?? 0;
  character.reset({ x, y, z }, S.spawnYaw || 0);
}

// ---------- salvar (scene.json) ----------------------------------------------------------------
let saveTimer = 0;
function queueSave() {
  clearTimeout(saveTimer);
  if (!pid || pid === 'novo') return;
  saveTimer = setTimeout(() => {
    fetch(`/api/scene/${pid}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(S),
    }).catch(() => setStatus('Não consegui salvar os ajustes (servidor offline?).'));
  }, SCENE_SAVE_DELAY);
}

// ---------- utilidades de interface ------------------------------------------------------------
function setStatus(text) { $status.textContent = text; }
function setWarn(list = []) { $warn.innerHTML = list.map(t => `<div>⚠ ${t}</div>`).join(''); }

function replaceUrl(id) {
  window.history.replaceState(null, '', `?projeto=${id}`);
}

async function api(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    const text = await r.text();
    let msg = text;
    try { msg = JSON.parse(text).error || text; } catch { /* não era JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

async function guard(fn) {
  try { await fn(); }
  catch (e) { setStatus('Erro: ' + e.message); }
}

// ---------- carregamento -----------------------------------------------------------------------
// Relevo da foto: GLB com os nós "relevo" (visual) e "relevo_col" (colisão).
async function loadRelief(url, info) {
  if (!info) throw new Error('Projeto sem informações do relevo (meta.json).');
  stage.setExternal(null);
  const gltf = await gltfLoader.loadAsync(url);
  stage.setReliefAsset(gltf.scene, info);
}

// Panorama 360° gerado pelo servidor (panorama.jpg). Sem ele, o céu usa o degradê de cores.
async function loadPanorama(url) {
  if (!url) { stage.setPanorama(null); return; }
  const tex = await new THREE.TextureLoader().loadAsync(url);
  tex.colorSpace = THREE.SRGBColorSpace;
  stage.setPanorama(tex);
}

// Piso retificado + árvores extraídas da foto. Chama setSquare() no stage.
// meta.floor  = { url, width_m, depth_m }  (só presente se a foto tem chão)
// meta.trees  = [ { url, width_m, height_m }, ... ] (pode ser [] ou ausente)
async function loadPhotoAssets(meta, squareSize = 60) {
  const loader = new THREE.TextureLoader();
  let floorTex = null;
  if (meta?.floor?.url) {
    floorTex = await loader.loadAsync(meta.floor.url);
    floorTex.colorSpace = THREE.SRGBColorSpace;
  }

  const photoMeshes = [...(meta?.trees || []), ...(meta?.photo_objects || [])];
  const trees = await Promise.all(photoMeshes.map(async info => {
    if (!info.model_url) return info;
    try {
      const gltf = await gltfLoader.loadAsync(info.model_url);
      return { ...info, model: gltf.scene };
    } catch (error) {
      console.warn('Falha ao carregar malha InstantMesh; usando fallback:', error);
      return info;
    }
  }));

  if (!floorTex && trees.length === 0) {
    stage.setSquare(null);
    return;
  }
  stage.setSquare({
    floorTex,
    widthM: meta?.floor?.width_m || 0,
    depthM: meta?.floor?.depth_m || 0,
    squareSize,
    trees,
  });
}

async function loadHouse(meta) {
  const info = meta?.house;
  if (!info) { stage.setHouse(null); return; }
  if (info.model_url) {
    const gltf = await gltfLoader.loadAsync(info.model_url);
    stage.setHouse({ ...info, model: gltf.scene });
  } else {
    stage.setHouse(info); // compatibilidade com projetos antigos
  }
}

// Envia a foto com progresso de upload (XHR, porque fetch não expõe progresso de envio).
function postWithProgress(url, fd, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let j = null;
      try { j = JSON.parse(xhr.responseText); } catch { /* resposta não é JSON */ }
      if (xhr.status >= 200 && xhr.status < 300 && j) resolve(j);
      else reject(new Error(j?.error || xhr.responseText || `HTTP ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error('Falha de conexão com o servidor'));
    xhr.send(fd);
  });
}

async function uploadPhoto(file) {
  setWarn([]);
  const fd = new FormData();
  fd.append('image', file);
  const t0 = performance.now();
  let timer = null;
  // Upload: mostra a porcentagem enviada. Depois do envio, o servidor processa e não informa progresso,
  // então mostramos o tempo decorrido.
  const data = await postWithProgress('/api/generate', fd, frac => {
    if (frac < 1) {
      setStatus(`Enviando a foto "${file.name}"... ${Math.round(frac * 100)}%`);
    } else if (!timer) {
      timer = setInterval(() => {
        const s = Math.round((performance.now() - t0) / 1000);
        setStatus(`Gerando o ambiente de "${file.name}"... ${s}s (a primeira vez pode demorar)`);
      }, 1000);
      setStatus(`Gerando o ambiente de "${file.name}"... 0s (a primeira vez pode demorar)`);
    }
  }).finally(() => { if (timer) clearInterval(timer); });
  await loadRelief(data.relief_url, data.meta.relief);
  stage.setPanorama(null);   // céu só com degradê; panorama da foto removido
  await loadPhotoAssets(data.meta);
  await loadHouse(data.meta);   // GLB volumétrico ou fallback legado
  renderReconstructionReview(data.meta, data.id);

  const next = newState(data.meta.suggest);
  // Quando há chão quadrado, desliga o terreno procedural e o relevo (evita "parede de foto")
  if (data.meta.floor) {
    next.env.ground = false;
    next.env.terrain = false;
    next.env.hills = false;
    next.env.square = true;
    next.env.squareSize = 60;
    next.relief.enabled = false;   // o piso da foto substitui o relevo; relevo ficaria como parede
  }
  next.objects = scatter(next, 7, data.meta.context || 'mixed');
  if (data.meta.house) next.objects = next.objects.filter(o => o.type !== 'house' && o.type !== 'rowhouse');   // a casa da foto substitui as genéricas
  setProject(next, data.id);
  replaceUrl(data.id);
  setStatus(`Ambiente pronto · ${S.objects.length} objetos · profundidade: ${data.meta.depth_backend} · segmentação: ${data.meta.ai_scene?.provider || 'OpenCV (fallback)'}`);
  $links.innerHTML = '';
}

async function openProject(id) {
  setStatus('Abrindo projeto...');
  const { scene: saved, meta } = await api(`/api/scene/${id}`);
  await loadRelief(`/projects/${id}/cenario.glb`, meta?.relief);
  stage.setPanorama(null);   // céu só com degradê
  await loadPhotoAssets(meta);
  await loadHouse(meta);
  renderReconstructionReview(meta, id);
  const next = saved ? migrate(saved) : newState(meta?.suggest);
  if (!saved) {
    if (meta?.floor) {
      next.env.ground = false;
      next.env.terrain = false;
      next.env.hills = false;
      next.env.square = true;
      next.relief.enabled = false;   // piso da foto substitui o relevo
    } else if (meta?.trees?.length || meta?.photo_objects?.length) {
      // Mesmo sem piso retificado, mantém os modelos de árvores/objetos da foto.
      next.env.square = true;
    }
    next.objects = scatter(next, 7, meta?.context || 'mixed');
    if (meta?.house) next.objects = next.objects.filter(o => o.type !== 'house' && o.type !== 'rowhouse');
  }
  setProject(next, id);
  let hybridVisualLoaded = false;
  try {
    const approvedHybrid = await api('/api/hybrid/approved/' + id);
    if (approvedHybrid.approved && approvedHybrid.model_url) {
      const gltf = await gltfLoader.loadAsync(approvedHybrid.model_url);
      stage.setExternal(gltf.scene);
      hybridVisualLoaded = true;
    }
  } catch (error) { console.warn('Malha híbrida aprovada não carregada:', error); }
  const approvedGeometryLoaded = await loadApprovedRapierGeometry(id).catch(error => { console.warn('Geometria Rapier aprovada não carregada:', error); return false; });
  replaceUrl(id);
  refreshHybridVlmConfig();
  setStatus(`Projeto ${id} aberto · ${S.objects.length} objetos` + (hybridVisualLoaded ? ' · malha híbrida visual aprovada ativa' : '') + (approvedGeometryLoaded ? ' · geometria Rapier aprovada ativa' : ''));
}

// GLB que já existe (teste secundário): não é uma foto, então não há relevo nem chão procedural.
async function loadTestGlb(url, label) {
  setStatus('Carregando GLB de teste...');
  const gltf = await gltfLoader.loadAsync(url);
  stage.setReliefAsset(null);
  stage.setPanorama(null);
  stage.setSquare(null);    // limpa piso/paredes de foto anterior
  stage._squareAssets = null; // descarta assets da foto anterior (GLB de teste não tem foto)
  stage.setExternal(gltf.scene);
  const next = newState();
  next.env.ground = false;
  next.env.terrain = false;
  next.env.hills = false;
  next.relief.enabled = false;
  next.objects = [];
  setProject(next, 'novo');
  replaceUrl('novo');
  setStatus(`${label} · GLB de teste (vira arquivo ao clicar em Exportar)`);
}

// Mostra se a IA de profundidade e o Blender estão disponíveis.
async function checkServer() {
  try {
    const s = await api('/api/status');
    const warn = [];
    if (s.depth === 'missing') warn.push('Modelo de profundidade não instalado: pip install torch transformers.');
    if (s.ai && !s.ai.available) warn.push('Segmentação semântica indisponível no modo ' + s.ai.mode + '. Configure o modelo local ou HF_TOKEN para nuvem; o sistema usará o recorte OpenCV.');
    if (s.image_to_3d?.mode === 'local' && !s.image_to_3d?.instantmesh?.local_configured) warn.push('InstantMesh local não configurado: defina INSTANTMESH_DIR e INSTANTMESH_PYTHON; árvores e objetos usarão billboards.');
    if (s.image_to_3d?.mode === 'cloud' && !s.image_to_3d?.instantmesh?.remote_configured) warn.push('InstantMesh na nuvem requer INSTANTMESH_API_URL; sem endpoint, objetos usarão billboards.');
    if (!s.converter) warn.push('Blender não encontrado: o export gera só GLB e OBJ. Defina BLENDER=/caminho/blender.');
    setWarn(warn);
  } catch {
    setWarn(['Servidor não respondeu. Rode: python server.py']);
  }
}

// ---------- exportação --------------------------------------------------------------------------
// O GLB sai da CENA AO VIVO: mesmos nós, mesmas posições, mesmos colisores invisíveis de fora.
function buildGlb() {
  return new Promise((resolve, reject) => {
    const { x, z } = { x: S.spawn[0], z: S.spawn[2] };
    const feet = { x, y: groundY(world, x, z, character.collider) ?? 0, z };
    const restore = character.prepareExport(feet, S.spawnYaw || 0);     // pose de repouso no início

    const nodes = [...stage.exportNodes(), character.root];
    const homes = nodes.map(n => n.parent);
    const holder = new THREE.Scene();
    holder.name = 'photo2game';
    nodes.forEach(n => holder.add(n));

    const hidden = [];                                                   // linhas de depuração não entram no arquivo
    holder.traverse(o => { if (o.userData.debug && o.visible) { o.visible = false; hidden.push(o); } });

    const done = () => {
      hidden.forEach(o => { o.visible = true; });
      nodes.forEach((n, i) => homes[i]?.add(n));
      restore();
    };

    new GLTFExporter().parse(holder,
      result => { done(); resolve(new Blob([result], { type: 'model/gltf-binary' })); },
      err => { done(); reject(err); },
      { binary: true, onlyVisible: true, animations: character.clips, maxTextureSize: 2048 });
  });
}

async function exportScene() {
  if (!S) return;
  try {
    setStatus('Montando o GLB a partir da cena ao vivo...');
    const glb = await buildGlb();
    const fd = new FormData();
    fd.append('glb', glb, 'cenario_completo.glb');
    fd.append('scene', JSON.stringify(S));
    setStatus('Convertendo para FBX, OBJ e .blend (pode levar um minuto)...');
    const data = await api(`/api/export/${pid || 'novo'}`, { method: 'POST', body: fd });
    if (!pid || pid === 'novo') { pid = data.id; replaceUrl(pid); }
    showExports(data);
  } catch (e) {
    setStatus('Erro ao exportar: ' + e.message);
  }
}

function showExports(data) {
  $links.innerHTML = '';
  for (const f of data.files) {
    const a = document.createElement('a');
    a.href = f.url;
    a.download = f.name;
    a.textContent = `${f.name} (${(f.size / 1024).toFixed(0)} KB)`;
    $links.append(a, document.createElement('br'));
  }
  setWarn(data.warnings || []);
  setStatus('Exportação pronta. Os arquivos são gerados a partir da cena que você testou.');
}

// ---------- modo teste / câmera livre ----------------------------------------------------------
function setMode(m) {
  mode = m;
  input.enabled = m === 'test';
  orbit.enabled = m === 'edit';
  if (m === 'edit') orbit.target.copy(character.center(1));
  $modeTest.classList.toggle('on', m === 'test');
  $modeEdit.classList.toggle('on', m === 'edit');
}

// ---------- câmera em terceira pessoa ----------------------------------------------------------
const cam = { yaw: 0, pitch: 0.35, zoom: 0 };
const camTarget = new THREE.Vector3(), camDir = new THREE.Vector3(), centerNow = new THREE.Vector3();

function updateChaseCamera(dt, alpha) {
  character.center(alpha, centerNow);
  camTarget.set(centerNow.x, centerNow.y + 0.35 * character.scale, centerNow.z);
  camDir.set(
    Math.sin(cam.yaw) * Math.cos(cam.pitch),
    Math.sin(cam.pitch),
    Math.cos(cam.yaw) * Math.cos(cam.pitch));

  // Se algo bloquear o raio, aproxima a câmera para não atravessar paredes
  const maxDist = clamp(S.character.cameraDistance + cam.zoom, 2, 14);
  let dist = maxDist;
  const hit = world.castRay(new RAPIER.Ray(camTarget, camDir), maxDist, true, undefined, undefined, character.collider);
  if (hit) dist = Math.max(0.4, hit.toi - 0.15);

  const desired = camTarget.clone().addScaledVector(camDir, dist);
  camera.position.lerp(desired, 1 - Math.exp(-dt * 14));
  camera.lookAt(camTarget);
}

// ---------- loop: física em passo fixo, render interpolado -------------------------------------
let acc = 0, last = performance.now(), fpsFrames = 0, fpsTime = 0;
const focus = new THREE.Vector3();

function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.min((now - last) / 1000, 0.1);
  last = now;

  if (mode === 'test') {
    const look = input.consumeLook();
    cam.yaw -= look.dx * 0.006;
    cam.pitch = clamp(cam.pitch + look.dy * 0.004, -0.3, 1.3);
    cam.zoom = clamp(cam.zoom + input.consumeZoom(), -3, 9);
    if (input.consumeReset()) resetCharacter();

    acc += dt;
    while (acc >= FIXED) {
      character.step(FIXED, { ...input.move(), jump: input.consumeJump() }, cam.yaw);
      world.step();
      acc -= FIXED;
    }
    // Respawn de segurança: se o personagem cair para fora do mundo, volta ao ponto inicial
    if (character.curr && character.curr.y < -10) resetCharacter();
    const alpha = acc / FIXED;
    character.render(alpha, dt);
    updateChaseCamera(dt, alpha);
    focus.copy(camTarget);
  } else {
    input.consumeLook();
    input.consumeZoom();
    character.render(1, dt);
    orbit.update();
    focus.copy(orbit.target);
  }

  stage.update(focus);
  renderer.render(scene, camera);

  fpsFrames++;
  fpsTime += dt;
  if (fpsTime >= 0.5) {
    $fps.textContent = Math.round(fpsFrames / fpsTime) + ' fps';
    fpsFrames = 0;
    fpsTime = 0;
  }
}


// ---------- comparação e escolha manual dos motores -------------------------------------------
const $review = $('reconstruction-review'), $reviewContent = $('reconstruction-review-content');
$('reconstruction-review-close')?.addEventListener('click', () => $review?.classList.remove('open'));
function renderReconstructionReview(meta, projectId) {
  if (!$review || !$reviewContent) return;
  const groups = [];
  if (meta?.house?.candidates?.length) groups.push({kind:'house',index:null,label:'Edificação',item:meta.house});
  for (const kind of ['photo_objects','trees']) {
    (meta?.[kind] || []).forEach((item,index) => {
      if (item.candidates?.length) groups.push({kind,index,label:(item.label || (kind==='trees'?'Árvore':'Objeto'))+' '+(index+1),item});
    });
  }
  if (!groups.length) { $review.classList.remove('open'); return; }
  $reviewContent.replaceChildren();
  for (const group of groups) {
    const heading=document.createElement('h3'); heading.textContent=group.label; $reviewContent.appendChild(heading);
    const note=document.createElement('p'); note.className='muted'; note.textContent='Escolhido automaticamente: '+(group.item.reconstruction || '—')+' · pontuação geométrica (não mede semelhança visual)'; $reviewContent.appendChild(note);
    for (const candidate of group.item.candidates) {
      const row=document.createElement('div'); row.className='candidate-row';
      const info=document.createElement('div');
      const name=document.createElement('strong'); name.textContent=candidate.engine;
      const detail=document.createElement('small'); const ev=candidate.evaluation || {};
      detail.textContent=ev.valid ? ('Nota '+ev.score+'/100 · '+(ev.faces || 0)+' faces · watertight '+Math.round((ev.watertight_ratio || 0)*100)+'%') : 'Malha inválida ou não avaliada';
      info.append(name,detail);
      const preview=document.createElement('a'); preview.href='/preview.html?url='+encodeURIComponent(candidate.url); preview.target='_blank'; preview.rel='noopener'; preview.textContent='Visualizar';
      const choose=document.createElement('button'); choose.textContent=group.item.reconstruction===candidate.engine?'Selecionado':'Usar este';
      choose.disabled=!ev.valid || group.item.reconstruction===candidate.engine;
      choose.addEventListener('click',async()=>{
        choose.disabled=true;
        try {
          await api('/api/reconstruction/select/'+projectId,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:group.kind,index:group.index,engine:candidate.engine})});
          await openProject(projectId);
          setStatus('Reconstrução substituída por '+candidate.engine+'.');
        } catch(error) { setStatus('Não foi possível substituir: '+error.message); choose.disabled=false; }
      });
      row.append(info,preview,choose); $reviewContent.appendChild(row);
    }
  }
  $review.classList.add('open');
}

// ---------- gerenciamento dos modelos de IA ---------------------------------------------------
const $aiModal = $('ai-modal'), $aiModalStatus = $('ai-modal-status');
const modelKeys = ['sf3d', 'triposr', 'instantmesh', 'spar3d', 'hunyuan3d21', 'trellis2', 'hunyuan3d2mv', 'lyra2', 'vggt', 'hunyuanworld1'];
function setAiModal(open) {
  $aiModal.classList.toggle('open', open);
  if (open) { refreshModelStatus(); refreshIntegratedAiStatus(); }
}
$('manage-ai-open')?.addEventListener('click', () => setAiModal(true));
$('ai-modal-close')?.addEventListener('click', () => setAiModal(false));
$aiModal?.addEventListener('click', event => { if (event.target === $aiModal) setAiModal(false); });
document.addEventListener('keydown', event => { if (event.key === 'Escape') setAiModal(false); });
async function refreshIntegratedAiStatus() {
  const setIndicator = (id, available, label) => {
    const element = $(id);
    if (!element) return;
    element.textContent = (available ? '✓ ' : '○ ') + label;
    element.className = available ? 'ai-recognized' : 'ai-missing';
  };
  try {
    const status = await api('/api/status');
    const depthAvailable = status.depth === 'ai';
    setIndicator('depth-ai-check', depthAvailable,
      depthAvailable ? 'Backend de IA disponível' : 'Backend de IA indisponível');
    $('depth-ai-info').textContent = depthAvailable
      ? 'Depth Anything V2 Small · PyTorch e Transformers detectados; os pesos são carregados pelo Transformers na primeira inferência.'
      : (status.depth === 'heuristic'
        ? 'Modo heurístico ativo; o modelo de IA não está sendo usado.'
        : 'Instale PyTorch e Transformers para habilitar a inferência de profundidade por IA.');
    const segmentation = status.ai || {};
    setIndicator('segmentation-ai-check', Boolean(segmentation.available),
      segmentation.available ? 'Backend configurado' : 'Backend indisponível');
    $('segmentation-ai-info').textContent = segmentation.available
      ? 'facebook/mask2former-swin-large-coco-panoptic · ' +
        (segmentation.provider === 'huggingface-inference'
          ? 'API Hugging Face configurada; requer token válido e disponibilidade do provedor.'
          : 'Transformers local disponível; os pesos podem ser baixados/carregados na primeira inferência.')
      : 'Configure o ambiente local (PyTorch + Transformers) ou HF_TOKEN para usar a API do Hugging Face.';
    const mapStatus = await api('/api/mapanything/status');
    setIndicator('mapanything-check', Boolean(mapStatus.available),
      mapStatus.available ? 'Ambiente isolado disponível' : 'Ambiente não configurado');
    $('mapanything-info').textContent = mapStatus.model_id + ' · Checkpoint Apache 2.0 · ' +
      (mapStatus.torch ? ('PyTorch ' + mapStatus.torch.torch + (mapStatus.torch.cuda ? ' · CUDA disponível' : ' · CPU')) : mapStatus.detail);
    const mapToggle = $('enable-mapanything');
    if (mapToggle) mapToggle.checked = mapStatus.enabled !== false;
    const aliceStatus = await api('/api/meshroom/status');
    setIndicator('alicevision-check', Boolean(aliceStatus.available),
      aliceStatus.available ? 'Meshroom/AliceVision disponível' : 'Não configurado');
    $('alicevision-info').textContent = (aliceStatus.version ? aliceStatus.version + ' · ' : '') + aliceStatus.detail;
    const aliceToggle = $('enable-alicevision');
    if (aliceToggle) aliceToggle.checked = aliceStatus.enabled !== false;
  } catch (error) {
    setIndicator('depth-ai-check', false, 'Não foi possível verificar');
    setIndicator('segmentation-ai-check', false, 'Não foi possível verificar');
    $('depth-ai-info').textContent = error.message;
    $('segmentation-ai-info').textContent = error.message;
    if ($('mapanything-info')) $('mapanything-info').textContent = error.message;
    if ($('mapanything-check')) setIndicator('mapanything-check', false, 'Não foi possível verificar');
    if ($('alicevision-info')) $('alicevision-info').textContent = error.message;
    if ($('alicevision-check')) setIndicator('alicevision-check', false, 'Não foi possível verificar');
  }
}
async function refreshModelStatus(key = null) {
  try {
    const data = await api('/api/models');
    for (const k of (key ? [key] : modelKeys)) {
      const model = data.models[k], recognized = Boolean(model?.recognized), check = $(k + '-check');
      check.textContent = recognized ? '✓ Modelo reconhecido' : '○ Não reconhecido';
      check.className = recognized ? 'ai-recognized' : 'ai-missing';
      $(k + '-info').textContent = 'Pasta: ' + model.path + '\n' + (model.size_bytes ? 'Tamanho: ' + (model.size_bytes / 1024 ** 3).toFixed(2) + ' GB' : 'Nenhum arquivo detectado');
      const toggle = $('enable-' + k); if (toggle) toggle.checked = data.settings?.[k] !== false;
    }
    $aiModalStatus.textContent = 'Verificação concluída.';
  } catch (error) { $aiModalStatus.textContent = 'Erro ao consultar modelos: ' + error.message; }
}
$('enable-mapanything')?.addEventListener('change', async event => {
  const toggle = event.currentTarget;
  toggle.disabled = true;
  try {
    const result = await api('/api/models/settings', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({settings:{mapanything:toggle.checked}})
    });
    $aiModalStatus.textContent = result.settings.mapanything
      ? 'MapAnything habilitado para as próximas reconstruções.'
      : 'MapAnything desativado.';
  } catch (error) {
    toggle.checked = !toggle.checked;
    $aiModalStatus.textContent = 'Não foi possível salvar MapAnything: ' + error.message;
  } finally { toggle.disabled = false; }
});

for (const k of modelKeys) {
  const toggle = $('enable-' + k);
  toggle?.addEventListener('change', async () => {
    toggle.disabled = true;
    try {
      const result = await api('/api/models/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({settings:{[k]:toggle.checked}})});
      $aiModalStatus.textContent = (result.settings[k] ? 'Modelo habilitado: ' : 'Modelo desativado: ') + k + '. A alteração será aplicada às próximas reconstruções.';
    } catch (error) {
      toggle.checked = !toggle.checked;
      $aiModalStatus.textContent = 'Não foi possível salvar a configuração de ' + k + ': ' + error.message;
    } finally { toggle.disabled = false; }
  });
}
for (const k of modelKeys) {
  const downloadButton = $(k + '-download'), importButton = $(k + '-import'), folderInput = $(k + '-folder');
  $(k + '-refresh')?.addEventListener('click', () => refreshModelStatus(k));
  downloadButton?.addEventListener('click', async () => {
    downloadButton.disabled = true; $aiModalStatus.textContent = 'Baixando ' + k + ' do GitHub/Hugging Face...';
    try { const result = await api('/api/models/download', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({model:k})});
      $aiModalStatus.textContent = 'Download concluído: ' + result.model.label + '\n' + result.model.path; await refreshModelStatus(k);
    } catch (error) { $aiModalStatus.textContent = 'Falha no download: ' + error.message + '\nVerifique Git, conexão e licença/autenticação Hugging Face.'; }
    finally { downloadButton.disabled = false; }
  });
  importButton?.addEventListener('click', async () => {
    const files = [...(folderInput.files || [])]; if (!files.length) { $aiModalStatus.textContent = 'Selecione a pasta do modelo.'; return; }
    const fd = new FormData(); fd.append('model', k); for (const file of files) fd.append('files', file, file.webkitRelativePath || file.name);
    importButton.disabled = true; $aiModalStatus.textContent = 'Importando ' + files.length + ' arquivo(s)...';
    try { const result = await api('/api/models/import', {method:'POST', body:fd});
      $aiModalStatus.textContent = 'Importação concluída: ' + result.files_imported + ' arquivo(s)\n' + result.path; folderInput.value = ''; await refreshModelStatus(k);
    } catch (error) { $aiModalStatus.textContent = 'Falha na importação: ' + error.message; }
    finally { importButton.disabled = false; }
  });
}
refreshModelStatus();


async function loadApprovedRapierGeometry(projectId) {
  const manifest = await api('/api/geometry/rapier/approved/' + projectId);
  if (!manifest.approved) return false;
  const [gltf, colliderData] = await Promise.all([
    gltfLoader.loadAsync(manifest.model_url), api(manifest.colliders_url),
  ]);
  if (!Array.isArray(colliderData.parts) || !colliderData.parts.length) {
    throw new Error('Manifesto aprovado sem partes convexas válidas.');
  }
  stage.setExternal(gltf.scene, colliderData.parts);
  return true;
}

$('rapier-approve-confirm')?.addEventListener('change', event => {
  $('rapier-approve-apply').disabled = !event.currentTarget.checked;
});

$('rapier-decompose-run')?.addEventListener('click', async () => {
  const target=$('rapier-decompose-result'), button=$('rapier-decompose-run');
  if (!pid || pid==='novo') { target.textContent='Abra um projeto antes de gerar colliders.'; return; }
  const path=$('rapier-collider-path')?.value.trim();
  button.disabled=true; target.textContent='Executando decomposição convexa CoACD...';
  try {
    const response=await api('/api/geometry/rapier/decompose/'+pid,{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({path,max_hulls:Number($('rapier-max-hulls')?.value||32),
        threshold:Number($('rapier-threshold')?.value||0.05)})});
    const result=response.result; target.replaceChildren();
    const summary=document.createElement('p');
    summary.textContent=result.hull_count+' hulls convexos · '+result.total_vertices+
      ' vértices · origem preservada. '+result.warning;
    target.appendChild(summary);
    for (const [label,url] of [['Prévia dos colliders',result.preview_url],['JSON Rapier',result.url]]) {
      const a=document.createElement('a'); a.href=url; a.target='_blank'; a.rel='noopener'; a.textContent=label;
      target.appendChild(a); target.appendChild(document.createElement('br'));
    }
    $('rapier-approve-confirm').checked=false; $('rapier-approve-apply').disabled=true;
  } catch(error) { target.textContent='Decomposição não concluída: '+error.message; }
  finally { button.disabled=false; }
});

$('rapier-approve-apply')?.addEventListener('click', async () => {
  const target=$('rapier-approve-result'), button=$('rapier-approve-apply');
  if (!pid || pid==='novo') { target.textContent='Abra um projeto antes de aprovar.'; return; }
  if (!$('rapier-approve-confirm')?.checked) { target.textContent='Marque a aprovação explícita após revisar os colliders.'; return; }
  button.disabled=true; target.textContent='Registrando aprovação e integrando geometria...';
  try {
    const path=$('rapier-collider-path')?.value.trim();
    await api('/api/geometry/rapier/approve/'+pid,{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({path,approved:true})});
    await loadApprovedRapierGeometry(pid);
    target.textContent='Geometria aprovada integrada à cena principal. Colliders convexos ativos no Rapier; a malha visual original foi preservada.';
    setStatus('Geometria aprovada e integrada à cena principal.');
  } catch(error) { target.textContent='Integração não concluída: '+error.message; }
  finally { button.disabled=false; }
});

function clearMapAnythingPreview() {
  if (!mapAnythingPreview) return;
  scene.remove(mapAnythingPreview);
  mapAnythingPreview.traverse(object => {
    object.geometry?.dispose();
    if (object.material) for (const material of [].concat(object.material)) material.dispose();
  });
  mapAnythingPreview = null;
}

async function showMapAnythingPreview(url, previewName = "MapAnything candidate preview (no colliders)") {
  const gltf = await gltfLoader.loadAsync(url);
  clearMapAnythingPreview();
  mapAnythingPreview = gltf.scene;
  mapAnythingPreview.name = previewName;
  mapAnythingPreview.traverse(object => {
    if (object.isMesh) { object.castShadow = false; object.receiveShadow = true; }
  });
  scene.add(mapAnythingPreview);
  const bounds = new THREE.Box3().setFromObject(mapAnythingPreview);
  const center = bounds.getCenter(new THREE.Vector3());
  const size = bounds.getSize(new THREE.Vector3());
  const radius = Math.max(size.length() * 0.5, 2);
  setMode('edit');
  orbit.target.copy(center);
  camera.position.set(center.x + radius * 1.5, center.y + radius * 0.9, center.z + radius * 1.5);
  camera.near = Math.max(radius / 1000, 0.01);
  camera.far = Math.max(radius * 20, 1000);
  camera.updateProjectionMatrix();
  orbit.update();
}

$('enable-alicevision')?.addEventListener('change', async event => {
  const toggle = event.currentTarget;
  toggle.disabled = true;
  try {
    const result = await api('/api/models/settings', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({settings:{alicevision:toggle.checked}})});
    $aiModalStatus.textContent = result.settings.alicevision
      ? 'AliceVision habilitado para as próximas reconstruções.'
      : 'AliceVision desativado.';
  } catch (error) {
    toggle.checked = !toggle.checked;
    $aiModalStatus.textContent = 'Não foi possível salvar AliceVision: ' + error.message;
  } finally { toggle.disabled = false; }
});

$('mapanything-generate')?.addEventListener('click', async () => {
  const files = [...($('mapanything-photos')?.files || [])];
  const target = $('mapanything-result');
  if (!pid || pid === 'novo') { target.textContent = 'Gere primeiro um projeto enviando uma foto.'; return; }
  if (files.length < 2 || files.length > 30) {
    target.textContent = 'Selecione de 2 a 30 fotografias do mesmo ambiente.'; return;
  }
  const button = $('mapanything-generate');
  button.disabled = true;
  target.textContent = 'Enviando fotografias e iniciando o worker MapAnything...';
  try {
    const form = new FormData();
    files.forEach(file => form.append('images', file, file.name));
    const started = await api('/api/mapanything/reconstruct/' + pid, {method:'POST', body:form});
    target.textContent = 'Tarefa ' + started.job_id + ' iniciada. Aguardando inferência...';
    let completed = false;
    while (!completed) {
      await new Promise(resolve => setTimeout(resolve, 2500));
      const job = await api('/api/mapanything/jobs/' + pid + '/' + started.job_id);
      target.textContent = (job.message || job.stage || job.status) +
        (Number.isFinite(job.progress) ? ' · ' + job.progress + '%' : '');
      if (job.status === 'completed') {
        completed = true;
        completedMapAnythingJobId = started.job_id;
        const glb = document.createElement('a');
        glb.href = job.artifact_url; glb.target = '_blank'; glb.rel = 'noopener';
        glb.textContent = 'Abrir reconstrução GLB';
        const metadata = document.createElement('a');
        metadata.href = job.metadata_url; metadata.target = '_blank'; metadata.rel = 'noopener';
        metadata.textContent = 'Ver relatório de geometria';
        const preview = document.createElement('button');
        preview.type = 'button';
        preview.textContent = 'Visualizar no palco (sem colisão)';
        preview.addEventListener('click', async () => {
          preview.disabled = true;
          try { await showMapAnythingPreview(job.artifact_url); }
          catch (error) { target.appendChild(document.createTextNode(' · Falha na prévia: ' + error.message)); }
          finally { preview.disabled = false; }
        });
        const clearPreview = document.createElement('button');
        clearPreview.type = 'button';
        clearPreview.textContent = 'Remover prévia';
        clearPreview.addEventListener('click', clearMapAnythingPreview);
        target.replaceChildren(document.createTextNode('MapAnything concluído · '), glb,
          document.createTextNode(' · '), metadata, document.createTextNode(' · '), preview,
          document.createTextNode(' '), clearPreview);
        const summary = job.report || {};
        const detail = document.createElement('p');
        detail.textContent = (summary.total_vertices || 0).toLocaleString() + ' vértices · ' +
          (summary.total_triangles || 0).toLocaleString() + ' triângulos · ' +
          (summary.input_count || files.length) + ' vistas';
        target.appendChild(detail);
      } else if (job.status === 'failed') {
        completed = true;
        target.textContent = 'Falha no MapAnything: ' + (job.message || 'erro não especificado');
      }
    }
  } catch (error) {
    target.textContent = 'Falha na reconstrução MapAnything: ' + error.message;
  } finally {
    button.disabled = false;
    refreshIntegratedAiStatus();
  }
});

$('alicevision-generate')?.addEventListener('click', async () => {
  const files = [...($('alicevision-photos')?.files || [])];
  const target = $('alicevision-result');
  if (!pid || pid === 'novo') { target.textContent = 'Gere primeiro um projeto enviando uma foto.'; return; }
  if (files.length < 2 || files.length > 100) {
    target.textContent = 'Selecione de 2 a 100 fotografias do mesmo ambiente.'; return;
  }
  const button = $('alicevision-generate');
  button.disabled = true;
  target.textContent = 'Enviando fotografias e iniciando o pipeline Meshroom/AliceVision...';
  try {
    const form = new FormData();
    files.forEach(file => form.append('images', file, file.name));
    const started = await api('/api/alicevision/reconstruct/' + pid, {method:'POST', body:form});
    target.textContent = 'Tarefa ' + started.job_id + ' iniciada. Acompanhando fotogrametria...';
    let completed = false;
    while (!completed) {
      await new Promise(resolve => setTimeout(resolve, 4000));
      const job = await api('/api/meshroom/jobs/' + pid + '/' + started.job_id);
      target.textContent = (job.message || job.stage || job.status) +
        (Number.isFinite(job.progress) ? ' · ' + job.progress + '%' : '');
      if (job.status === 'completed') {
        completed = true;
        completedAliceVisionJobId = started.job_id;
        const glb = document.createElement('a');
        glb.href = job.artifact_url; glb.target = '_blank'; glb.rel = 'noopener';
        glb.textContent = 'Abrir reconstrução GLB';
        const metadata = document.createElement('a');
        metadata.href = job.metadata_url; metadata.target = '_blank'; metadata.rel = 'noopener';
        metadata.textContent = 'Ver relatório de fotogrametria';
        const meshroomProject = document.createElement('a');
        meshroomProject.href = job.meshroom_project_url || '#';
        meshroomProject.textContent = 'Baixar projeto Meshroom (.mg)';
        meshroomProject.download = 'photogrammetry.mg';
        meshroomProject.style.display = job.meshroom_project_url ? '' : 'none';
        const meshroomLog = document.createElement('a');
        meshroomLog.href = job.meshroom_log_url || '#';
        meshroomLog.target = '_blank'; meshroomLog.rel = 'noopener';
        meshroomLog.textContent = 'Consultar log Meshroom';
        meshroomLog.style.display = job.meshroom_log_url ? '' : 'none';
        const meshroomWorkspace = document.createElement('a');
        meshroomWorkspace.href = job.meshroom_workspace_url || '#';
        meshroomWorkspace.download = 'meshroom_workspace.zip';
        meshroomWorkspace.textContent = 'Baixar workspace completo (ZIP)';
        meshroomWorkspace.style.display = job.meshroom_workspace_url ? '' : 'none';
        const preview = document.createElement('button');
        preview.type = 'button';
        preview.textContent = 'Visualizar no palco (sem colisão)';
        preview.addEventListener('click', async () => {
          preview.disabled = true;
          try { await showMapAnythingPreview(job.artifact_url, "AliceVision candidate preview (no colliders)"); }
          catch (error) { target.appendChild(document.createTextNode(' · Falha na prévia: ' + error.message)); }
          finally { preview.disabled = false; }
        });
        const clearPreview = document.createElement('button');
        clearPreview.type = 'button';
        clearPreview.textContent = 'Remover prévia';
        clearPreview.addEventListener('click', clearMapAnythingPreview);
        target.replaceChildren(document.createTextNode('Meshroom concluído · '), glb,
          document.createTextNode(' · '), metadata, document.createTextNode(' · '), meshroomProject,
          document.createTextNode(' · '), meshroomLog, document.createTextNode(' · '), meshroomWorkspace, document.createTextNode(' · '), preview,
          document.createTextNode(' '), clearPreview);
        const report = job.report || {};
        const detail = document.createElement('p');
        detail.textContent = (report.total_vertices || 0).toLocaleString() + ' vértices · ' +
          (report.total_triangles || 0).toLocaleString() + ' triângulos · ' +
          (report.input_count || files.length) + ' fotos · ' +
          (report.textured_source ? 'malha texturizada' : 'malha sem textura confirmada');
        target.appendChild(detail);
      } else if (job.status === 'failed') {
        completed = true;
        target.textContent = 'Falha no Meshroom/AliceVision: ' + (job.message || 'erro não especificado');
      }
    }
  } catch (error) {
    target.textContent = 'Falha na reconstrução Meshroom: ' + error.message;
  } finally {
    button.disabled = false;
    refreshIntegratedAiStatus();
  }
});


$('geometry-fusion-run')?.addEventListener('click', async () => {
  const target = $('geometry-fusion-result');
  const button = $('geometry-fusion-run');
  if (!pid || pid === 'novo') { target.textContent = 'Gere primeiro um projeto Photo2Game3D.'; return; }
  if (!completedMapAnythingJobId || !completedAliceVisionJobId) {
    target.textContent = 'Conclua uma reconstrução MapAnything e outra Meshroom/AliceVision neste mesmo projeto antes da fusão.';
    return;
  }
  const voxel = Number($('geometry-fusion-voxel')?.value || 0.025);
  if (!Number.isFinite(voxel) || voxel < 0.002 || voxel > 0.25) {
    target.textContent = 'Voxel inválido. Use um valor entre 0.002 e 0.25.';
    return;
  }
  button.disabled = true;
  target.textContent = 'Alinhando malhas (FPFH/RANSAC + ICP) e consolidando superfícies com Open3D...';
  try {
    const response = await api('/api/geometry/fuse/' + pid, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mapanything_job_id: completedMapAnythingJobId,
        alicevision_job_id: completedAliceVisionJobId,
        voxel_size: voxel,
        target_triangles: 180000,
      }),
    });
    const result = response.result;
    const glb = document.createElement('a');
    glb.href = result.url; glb.target = '_blank'; glb.rel = 'noopener';
    glb.textContent = 'Abrir GLB unificado';
    const metadata = document.createElement('a');
    metadata.href = '/projects/' + pid + '/meta.json';
    metadata.target = '_blank'; metadata.rel = 'noopener';
    metadata.textContent = 'Consultar metadados do projeto';
    const preview = document.createElement('button');
    preview.type = 'button'; preview.textContent = 'Visualizar candidato no palco (sem colisão)';
    preview.addEventListener('click', async () => {
      preview.disabled = true;
      try { await showMapAnythingPreview(result.url, 'Open3D unified candidate (no colliders)'); }
      catch (error) { target.appendChild(document.createTextNode(' · Falha na prévia: ' + error.message)); }
      finally { preview.disabled = false; }
    });
    target.replaceChildren(document.createTextNode('Fusão concluída · '), glb,
      document.createTextNode(' · '), metadata, document.createTextNode(' · '), preview);
    const alignment = result.alignment || {}, fusion = result.fusion || {};
    const validation = result.mesh_validation || {}, metrics = validation.metrics || {};
    const detail = document.createElement('p');
    detail.textContent = 'ICP fitness: ' + Number(alignment.icp_fitness || 0).toFixed(3) +
      ' · RMSE: ' + Number(alignment.icp_inlier_rmse || 0).toFixed(4) +
      ' · ' + Number(fusion.vertices || 0).toLocaleString() + ' vértices · ' +
      Number(fusion.triangles || 0).toLocaleString() + ' triângulos · ' +
      (metrics.watertight ? 'malha fechada' : 'malha aberta') + ' · ' +
      (validation.valid_for_physics ? 'volume validado estruturalmente' : 'não validada como volume físico') +
      '. A escala foi estimada; revise o relatório antes de usar na física.';
    target.appendChild(detail);
  } catch (error) {
    target.textContent = 'Fusão Open3D não concluída: ' + error.message;
  } finally {
    button.disabled = false;
  }
});


async function refreshGeometryToolchainStatus() {
  const target = $('geometry-toolchain-status');
  if (!target) return;
  target.textContent = 'Consultando ferramentas instaladas no servidor...';
  try {
    const response = await api('/api/geometry/toolchain/status');
    const tools = response.geometry || {};
    target.replaceChildren();
    for (const [name, info] of Object.entries(tools)) {
      if (typeof info !== 'object' || info === null) continue;
      const line = document.createElement('p');
      const pclCliNote = name === 'pcl' && info.cli_available ? ' (executáveis PCL detectados; bindings Python não detectados)' : '';
      line.textContent = name + ': ' + (info.available ? 'disponível' : 'não detectado') + pclCliNote +
        (info.role ? ' — ' + info.role : '');
      target.appendChild(line);
    }
    const policy = document.createElement('p');
    policy.textContent = tools.policy || 'As ferramentas opcionais não são instaladas automaticamente.';
    target.appendChild(policy);
  } catch (error) {
    target.textContent = 'Não foi possível consultar as ferramentas: ' + error.message;
  }
}

$('geometry-tools-refresh')?.addEventListener('click', refreshGeometryToolchainStatus);
refreshGeometryToolchainStatus();
$('geometry-validate-run')?.addEventListener('click', async () => {
  const target = $('geometry-validation-result');
  const button = $('geometry-validate-run');
  if (!pid || pid === 'novo') { target.textContent = 'Gere ou abra um projeto primeiro.'; return; }
  const path = $('geometry-validation-path')?.value.trim();
  if (!path) { target.textContent = 'Informe o caminho da malha dentro do projeto.'; return; }
  button.disabled = true;
  target.textContent = 'Validando topologia e métricas com Trimesh...';
  try {
    const response = await api('/api/geometry/validate/' + pid, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path,
        meshlab: Boolean($('geometry-use-meshlab')?.checked),
        cloudcompare: Boolean($('geometry-use-cloudcompare')?.checked),
      }),
    });
    const result = response.result, metrics = result.metrics || {};
    target.replaceChildren();
    const summary = document.createElement('p');
    summary.textContent = 'Trimesh: ' + metrics.vertices + ' vértices · ' +
      metrics.triangles + ' triângulos · ' + metrics.connected_components +
      ' componente(s) · ' + (metrics.watertight ? 'fechada' : 'aberta') +
      ' · ' + (metrics.winding_consistent ? 'normais/orientação consistentes' : 'orientação inconsistente') +
      ' · ' + (result.valid_for_physics ? 'candidata sólida para física' : 'não aprovada como sólido físico');
    target.appendChild(summary);
    for (const warning of result.warnings || []) {
      const line = document.createElement('p'); line.textContent = 'Aviso: ' + warning; target.appendChild(line);
    }
    for (const artifact of result.artifacts || []) {
      if (artifact.engine === 'CloudCompare') {
        $('geometry-pcl-path').value = 'geometry/validation/' + artifact.artifact_file;
      }
      const line = document.createElement('p');
      const link = document.createElement('a'); link.href = artifact.url; link.target = '_blank';
      link.rel = 'noopener'; link.textContent = artifact.engine + ': ' + artifact.artifact_file;
      line.appendChild(link); target.appendChild(line);
    }
    const report = document.createElement('p');
    report.textContent = 'Relatório salvo em meta.json. Arquivo original preservado.';
    target.appendChild(report);
  } catch (error) {
    target.textContent = 'Validação não concluída: ' + error.message;
  } finally {
    button.disabled = false;
    refreshGeometryToolchainStatus();
  }
});

$('geometry-clean-run')?.addEventListener('click', async () => {
  const target = $('geometry-clean-result');
  const button = $('geometry-clean-run');
  if (!pid || pid === 'novo') { target.textContent = 'Gere ou abra um projeto primeiro.'; return; }
  const path = $('geometry-validation-path')?.value.trim();
  const engine = $('geometry-clean-engine')?.value || 'trimesh';
  if (!path) { target.textContent = 'Informe o caminho da malha de origem.'; return; }
  button.disabled = true; target.textContent = 'Executando limpeza ' + engine + '...';
  try {
    const response = await api('/api/geometry/clean/' + pid, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, engine, target_triangles: 180000 }),
    });
    const result = response.result;
    const link = document.createElement('a'); link.href = result.url; link.target = '_blank';
    link.rel = 'noopener'; link.textContent = 'Abrir ' + result.artifact_file;
    target.replaceChildren(document.createTextNode('Candidato limpo gerado sem sobrescrever a origem · '), link);
  } catch (error) {
    target.textContent = 'Limpeza não concluída: ' + error.message;
  } finally {
    button.disabled = false;
    refreshGeometryToolchainStatus();
  }
});

$('geometry-pcl-run')?.addEventListener('click', async () => {
  const target = $('geometry-clean-result');
  const button = $('geometry-pcl-run');
  if (!pid || pid === 'novo') { target.textContent = 'Gere ou abra um projeto primeiro.'; return; }
  const path = $('geometry-pcl-path')?.value.trim();
  if (!path) { target.textContent = 'Informe o caminho da nuvem de pontos.'; return; }
  button.disabled = true; target.textContent = 'Filtrando outliers com StatisticalOutlierRemoval (PCL)...';
  try {
    const response = await api('/api/geometry/pcl-filter/' + pid, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, mean_k: 30, std_ratio: 1.5 }),
    });
    const result = response.result;
    const link = document.createElement('a'); link.href = result.url; link.target = '_blank';
    link.rel = 'noopener'; link.textContent = 'Abrir nuvem filtrada PCL';
    target.replaceChildren(document.createTextNode(result.points_before + ' → ' +
      result.points_after + ' pontos · '), link);
  } catch (error) {
    target.textContent = 'PCL não executou: ' + error.message;
  } finally {
    button.disabled = false;
    refreshGeometryToolchainStatus();
  }
});

async function refreshHybridVlmConfig(){
 const target=$("hybrid-vlm-status");if(!target)return;
 if(!pid||pid==="novo"){target.textContent="Abra um projeto para configurar";return;}
 try{const r=await api("/api/hybrid/vlm/providers/"+pid);window.hybridVlmRegistry=r;$("hybrid-vlm-provider").value=r.selected;$("hybrid-vlm-mode").value=r.mode;
 const selected=(r.provider_configs||{})[r.selected]||r.config||{};
 $("hybrid-vlm-endpoint").value=selected.endpoint||"";$("hybrid-vlm-model").value=selected.model||r.providers.find(x=>x.id===r.selected)?.default_model||"";$("hybrid-vlm-local-path").value=selected.local_model_path||"";
 target.textContent="Provedores: "+r.providers.length+" · Selecionado: "+(r.providers.find(x=>x.id===r.selected)?.label||r.selected);
 $("hybrid-vlm-config-result").textContent=r.secret_policy;
 }catch(e){target.textContent="Registro VLM indisponível: "+e.message;}
}
$("hybrid-vlm-provider")?.addEventListener("change",()=>{
 const registry=window.hybridVlmRegistry;if(!registry)return;
 const id=$("hybrid-vlm-provider").value;
 const selected=(registry.provider_configs||{})[id]||{};
 const spec=registry.providers.find(x=>x.id===id)||{};
 $("hybrid-vlm-endpoint").value=selected.endpoint||"";
 $("hybrid-vlm-model").value=selected.model||spec.default_model||"";
 $("hybrid-vlm-local-path").value=selected.local_model_path||"";
});
$("hybrid-vlm-save")?.addEventListener("click",async()=>{
 const target=$("hybrid-vlm-config-result"),button=$("hybrid-vlm-save");if(!pid||pid==="novo"){target.textContent="Abra um projeto primeiro.";return;}
 button.disabled=true;target.textContent="Salvando configuração...";
 try{const r=await api("/api/hybrid/vlm/config/"+pid,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({
 provider_id:$("hybrid-vlm-provider").value,mode:$("hybrid-vlm-mode").value,endpoint:$("hybrid-vlm-endpoint").value,
 model:$("hybrid-vlm-model").value,local_model_path:$("hybrid-vlm-local-path").value})});
 target.textContent="Configuração salva. Chaves permanecem somente no ambiente do servidor.";refreshHybridVlmConfig();refreshHybridStatus();
 }catch(e){target.textContent="Falha ao salvar: "+e.message;}finally{button.disabled=false;}
});
async function refreshHybridStatus() {
 const target=$("hybrid-status"); if(!target) return;
 try { const s=await api("/api/hybrid/status"); target.textContent="Procedural: disponível · Renderer: "+(s.multi_view_renderer?"disponível":"instale pyrender/EGL ou pyglet")+" · VLM: configuração por projeto no avaliador multimodal"; }
 catch(e) { target.textContent="Status indisponível: "+e.message; }
}
$("hybrid-generate")?.addEventListener("click", async () => {
 const target=$("hybrid-result"), button=$("hybrid-generate"); if(!pid||pid==="novo"){target.textContent="Gere ou abra um projeto primeiro.";return;}
 let parameters; try{parameters=JSON.parse($("hybrid-parameters").value||"{}");}catch{target.textContent="Parâmetros JSON inválidos.";return;}
 const fd=new FormData(); fd.append("category",$("hybrid-category").value); fd.append("parameters",JSON.stringify(parameters)); const ref=$("hybrid-reference").files[0]; if(ref) fd.append("reference",ref,ref.name);
 button.disabled=true; target.textContent="Gerando candidatos...";
 try{const response=await api("/api/hybrid/generate/"+pid,{method:"POST",body:fd}); const r=response.result; $("hybrid-version").value=r.version; target.replaceChildren(document.createTextNode("Versão "+r.version+" · "));
 for(const [label,url] of [["Procedural",r.procedural_url],["Híbrido",r.hybrid_url]]){const a=document.createElement("a");a.href=url;a.target="_blank";a.rel="noopener";a.textContent="Abrir GLB "+label;target.append(a,document.createTextNode(" · "));}
 if(r.ai_error) target.append(document.createTextNode("IA: "+r.ai_error+" · ")); target.append(document.createTextNode(r.note));
 }catch(e){target.textContent="Geração falhou: "+e.message;}finally{button.disabled=false;refreshHybridStatus();}
});
$("hybrid-review")?.addEventListener("click", async()=>{
 const target=$("hybrid-review-result"),version=$("hybrid-version").value.trim(),button=$("hybrid-review"); if(!pid||pid==="novo"||!version){target.textContent="Abra um projeto e informe uma versão.";return;} button.disabled=true;target.textContent="Renderizando e avaliando...";
 try{
 const fd=new FormData(); const reference=$("hybrid-reference")?.files?.[0]; if(reference)fd.append("reference",reference,reference.name);
 const r=(await api("/api/hybrid/review/"+pid+"/"+version,{method:"POST",body:fd})).result;
 window.hybridLastReview=r;
 const componentPanel=$("hybrid-components");
 if(componentPanel){
  componentPanel.replaceChildren();
  const heading=document.createElement("strong");heading.textContent="Componentes geométricos endereçáveis";componentPanel.append(heading);
  for(const component of (r.component_inventory||[])){
   const line=document.createElement("div");
   line.textContent=component.target_node+" · "+component.target_geometry+" · dimensões "+component.dimensions.map(x=>Number(x).toFixed(3)).join(" × ")+" · "+component.faces+" faces"+(component.has_uv?" · UV":"");
   componentPanel.append(line);
  }
  if(!(r.component_inventory||[]).length)componentPanel.append(document.createTextNode("Nenhum nó de malha endereçável foi identificado."));
 }
 const scores=r.visual_critic.scores;
 target.textContent="Modo: "+r.mode+" · Geometria: "+(r.geometry.valid?"válida":"inválida")+" ("+(r.geometry.score??"n/d")+") · Vistas: "+(r.rendering.available?"6 geradas":"indisponíveis")+" · VLM: "+r.visual_critic.status+(scores?" · geral "+scores.overall+"/100":"")+" · Elegível: "+r.approval_ready+(r.comparison?" · Δ geom. "+(r.comparison.geometry_score_delta??"n/d")+" · Δ visual "+(r.comparison.visual_score_delta??"n/d"):"");
 if(r.visual_critic.corrections?.length){$("hybrid-operations").value=JSON.stringify(r.visual_critic.corrections,null,2);}
 if(r.visual_critic.issues?.length){target.append(document.createTextNode(" · Problemas: "+r.visual_critic.issues.map(x=>x.description||x.issue).join("; ")));}
 for(const name of r.rendering.views||[]){const a=document.createElement("a");a.href="/projects/"+pid+"/hybrid/"+version+"/views/"+name;a.target="_blank";a.rel="noopener";a.textContent=name;target.append(" · ",a);}
 if(r.rendering.error)target.append(document.createTextNode(" · "+r.rendering.error));if(r.visual_critic.error)target.append(document.createTextNode(" · "+r.visual_critic.error));
 }catch(e){target.textContent="Avaliação falhou: "+e.message;}finally{button.disabled=false;}
});

const semanticViews = ["front","back","left","right","top","front_three_quarter"];
let semanticCameraViews = null;

// Interactive face-level mask editor. Selected triangles are kept per mesh and rendered as a
// separate translucent overlay; source geometry/material/UVs are never mutated.
const maskSelection = new Map();
const maskOverlays = new Map();
let maskEditorEnabled = false;
let maskActive = false;
const maskRaycaster = new THREE.Raycaster();
const maskPointer = new THREE.Vector2();
const maskStatus = $("mask-editor-status");
const maskUndoStack = [];
const maskRedoStack = [];
const MASK_HISTORY_LIMIT = 20;
const textureLayers = new Map();
let editorGestureBefore = null;
let editorGestureChanged = false;
function captureEditorState() {
  const masks = new Map([...maskSelection].map(([mesh,faces])=>[mesh,new Set(faces)]));
  const textures = new Map();
  for (const [mesh,layer] of textureLayers) {
    const ctx=layer.canvas.getContext("2d");
    textures.set(mesh,{image:ctx.getImageData(0,0,layer.canvas.width,layer.canvas.height),
      width:layer.canvas.width,height:layer.canvas.height});
  }
  return {masks,textures};
}
function restoreEditorState(state) {
  for (const [mesh,layer] of [...textureLayers]) {
    if(!state.textures.has(mesh)){
      const materials=Array.isArray(mesh.material)?mesh.material:[mesh.material];
      materials.forEach((mat,index)=>{if(mat)mat.map=layer.originalMaps[index]??null;});
      layer.texture.dispose();textureLayers.delete(mesh);
    }
  }
  for (const [mesh,overlay] of maskOverlays) { scene.remove(overlay); overlay.geometry.dispose(); }
  maskOverlays.clear(); maskSelection.clear();
  for (const [mesh,faces] of state.masks) maskSelection.set(mesh,new Set(faces));
  for (const [mesh,snapshot] of state.textures) {
    let layer=textureLayers.get(mesh);
    if(!layer) layer=createTextureLayer(mesh,snapshot.width,snapshot.height);
    layer.canvas.width=snapshot.width; layer.canvas.height=snapshot.height;
    layer.canvas.getContext("2d").putImageData(snapshot.image,0,0);
    layer.texture.needsUpdate=true;
  }
  for(const mesh of maskSelection.keys()) rebuildMaskOverlay(mesh);
  updateMaskStatus(); updateMaskHistoryButtons();
}
function updateMaskHistoryButtons(){
  const undo=$("mask-undo"),redo=$("mask-redo");
  if(undo)undo.disabled=!maskUndoStack.length;
  if(redo)redo.disabled=!maskRedoStack.length;
}
function beginEditorGesture(){editorGestureBefore=captureEditorState();editorGestureChanged=false;}
function finishEditorGesture(){
  if(editorGestureBefore&&editorGestureChanged){
    maskUndoStack.push(editorGestureBefore);
    if(maskUndoStack.length>MASK_HISTORY_LIMIT)maskUndoStack.shift();
    maskRedoStack.length=0;
  }
  editorGestureBefore=null;editorGestureChanged=false;updateMaskHistoryButtons();
}
function recordEditorChange(){editorGestureChanged=true;}
function withEditorHistory(action){
  const before=captureEditorState();action();
  maskUndoStack.push(before);if(maskUndoStack.length>MASK_HISTORY_LIMIT)maskUndoStack.shift();
  maskRedoStack.length=0;updateMaskHistoryButtons();
}
function undoMaskEdit(){
  if(!maskUndoStack.length)return;
  maskRedoStack.push(captureEditorState());
  restoreEditorState(maskUndoStack.pop());
}
function redoMaskEdit(){
  if(!maskRedoStack.length)return;
  maskUndoStack.push(captureEditorState());
  restoreEditorState(maskRedoStack.pop());
}
function createTextureLayer(mesh,width=1024,height=1024){
  const material=Array.isArray(mesh.material)?mesh.material[0]:mesh.material;
  const source=material?.map?.image;
  const canvas=document.createElement("canvas");
  canvas.width=Math.min(2048,Math.max(1,source?.naturalWidth||source?.videoWidth||source?.width||width));
  canvas.height=Math.min(2048,Math.max(1,source?.naturalHeight||source?.videoHeight||source?.height||height));
  const ctx=canvas.getContext("2d",{willReadFrequently:true});
  if(source){try{ctx.drawImage(source,0,0,canvas.width,canvas.height);}catch{ctx.fillStyle="#ffffff";ctx.fillRect(0,0,canvas.width,canvas.height);}}
  else {ctx.fillStyle="#ffffff";ctx.fillRect(0,0,canvas.width,canvas.height);}
  const texture=new THREE.CanvasTexture(canvas);texture.colorSpace=THREE.SRGBColorSpace;
  texture.flipY=material?.map?.flipY??true;
  const materials=Array.isArray(mesh.material)?mesh.material:[mesh.material];
  const originalMaps=materials.map(mat=>mat?.map||null);
  for(const mat of materials){if(!mat)continue;mat.map=texture;mat.needsUpdate=true;}
  const layer={canvas,texture,originalMaps};textureLayers.set(mesh,layer);return layer;
}
let cloneBrushSource=null;
function uvPoint(mesh,vertexId,layer){
  const uv=mesh.geometry.attributes.uv;
  if(!uv)return null;
  return {x:uv.getX(vertexId)*layer.canvas.width,y:(1-uv.getY(vertexId))*layer.canvas.height};
}
function hitFaceUv(hit,layer){
  const g=hit.object.geometry,uv=g.attributes.uv;if(!uv||hit.faceIndex==null)return null;
  const ids=g.index?[g.index.getX(hit.faceIndex*3),g.index.getX(hit.faceIndex*3+1),g.index.getX(hit.faceIndex*3+2)]:[hit.faceIndex*3,hit.faceIndex*3+1,hit.faceIndex*3+2];
  return ids.map(id=>uvPoint(hit.object,id,layer));
}
function brushRadius(layer){return Math.max(2,Number($("mask-brush-size")?.value||24)*Math.max(layer.canvas.width,layer.canvas.height)/768);}
function brushOpacity(){return Math.min(1,Math.max(.02,Number($("mask-texture-opacity")?.value||.8)));}
function textureContext(hit){
  if(!hit.uv||!hit.object.geometry?.attributes?.uv)return null;
  const layer=textureLayers.get(hit.object)||createTextureLayer(hit.object);
  return {mesh:hit.object,layer,ctx:layer.canvas.getContext("2d"),x:hit.uv.x*layer.canvas.width,y:(1-hit.uv.y)*layer.canvas.height,radius:brushRadius(layer)};
}
function paintTextureHit(hit,kind="texture"){
  const t=textureContext(hit);if(!t)return false;
  const {mesh,layer,ctx,x,y,radius}=t,uvTriangle=hitFaceUv(hit,layer);
  ctx.save();ctx.globalAlpha=brushOpacity();ctx.fillStyle=$("mask-texture-color")?.value||"#ff4d4d";ctx.strokeStyle=ctx.fillStyle;
  if(kind==="paint-area"&&uvTriangle){
    ctx.beginPath();ctx.moveTo(uvTriangle[0].x,uvTriangle[0].y);for(let i=1;i<3;i++)ctx.lineTo(uvTriangle[i].x,uvTriangle[i].y);ctx.closePath();ctx.fill();
  }else if(kind==="paint-edge"&&uvTriangle){
    ctx.lineWidth=Math.max(2,radius*.22);ctx.lineJoin="round";ctx.lineCap="round";ctx.beginPath();
    ctx.moveTo(uvTriangle[0].x,uvTriangle[0].y);ctx.lineTo(uvTriangle[1].x,uvTriangle[1].y);ctx.lineTo(uvTriangle[2].x,uvTriangle[2].y);ctx.closePath();ctx.stroke();
  }else{
    ctx.beginPath();ctx.arc(x,y,radius,0,Math.PI*2);ctx.fill();
  }
  ctx.restore();layer.texture.needsUpdate=true;return true;
}
function cloneTextureHit(hit){
  const t=textureContext(hit);if(!t)return false;
  if(!cloneBrushSource){
    const snapshot=document.createElement("canvas");snapshot.width=t.layer.canvas.width;snapshot.height=t.layer.canvas.height;
    snapshot.getContext("2d").drawImage(t.layer.canvas,0,0);
    cloneBrushSource={mesh:t.mesh,x:t.x,y:t.y,snapshot};
    if(maskStatus)maskStatus.textContent="Origem do carimbo clonador definida. Pinte a área de destino na mesma malha.";
    return false;
  }
  if(cloneBrushSource.mesh!==t.mesh){if(maskStatus)maskStatus.textContent="O pincel de clonagem só opera na mesma malha. Defina outra origem com Alt+clique.";return false;}
  const {snapshot,x,y}=cloneBrushSource,r=t.radius,ctx=t.ctx;
  const sx=x-r,sy=y-r,diameter=r*2;
  ctx.save();ctx.beginPath();ctx.arc(t.x,t.y,r,0,Math.PI*2);ctx.clip();ctx.globalAlpha=brushOpacity();
  ctx.drawImage(snapshot,sx,sy,diameter,diameter,t.x-r,t.y-r,diameter,diameter);ctx.restore();
  cloneBrushSource.x+=t.x-(cloneBrushSource.lastX??t.x);cloneBrushSource.y+=t.y-(cloneBrushSource.lastY??t.y);
  cloneBrushSource.lastX=t.x;cloneBrushSource.lastY=t.y;
  t.layer.texture.needsUpdate=true;return true;
}
function smoothTextureHit(hit){
  const t=textureContext(hit);if(!t)return false;
  const snapshot=document.createElement("canvas");snapshot.width=t.layer.canvas.width;snapshot.height=t.layer.canvas.height;
  snapshot.getContext("2d").drawImage(t.layer.canvas,0,0);
  t.ctx.save();t.ctx.beginPath();t.ctx.arc(t.x,t.y,t.radius,0,Math.PI*2);t.ctx.clip();
  t.ctx.globalAlpha=brushOpacity();t.ctx.filter="blur("+Math.max(1,t.radius*.12)+"px)";
  t.ctx.drawImage(snapshot,0,0);t.ctx.restore();t.layer.texture.needsUpdate=true;return true;
}
const faceAdjacencyCache=new WeakMap();
function faceAdjacency(mesh,maxDihedral=180){
  const geometry=mesh.geometry,cached=faceAdjacencyCache.get(mesh);
  if(cached&&cached.geometry===geometry&&cached.threshold===maxDihedral)return cached.neighbors;
  const index=geometry.index;
  const count=index?index.count/3:geometry.attributes.position.count/3;
  const faces=[];
  for(let f=0;f<count;f++){
    const ids=index?[index.getX(f*3),index.getX(f*3+1),index.getX(f*3+2)]:[f*3,f*3+1,f*3+2];
    const a=new THREE.Vector3().fromBufferAttribute(geometry.attributes.position,ids[0]);
    const b=new THREE.Vector3().fromBufferAttribute(geometry.attributes.position,ids[1]);
    const c=new THREE.Vector3().fromBufferAttribute(geometry.attributes.position,ids[2]);
    faces.push(new THREE.Vector3().subVectors(b,a).cross(new THREE.Vector3().subVectors(c,a)).normalize());
  }
  const edges=new Map(),neighbors=Array.from({length:count},()=>new Set());
  const bounds=new THREE.Box3().setFromBufferAttribute(geometry.attributes.position);
  const epsilon=Math.max(bounds.getSize(new THREE.Vector3()).length()*1e-6,1e-7);
  const vertexKey=id=>{
    const p=new THREE.Vector3().fromBufferAttribute(geometry.attributes.position,id);
    return [Math.round(p.x/epsilon),Math.round(p.y/epsilon),Math.round(p.z/epsilon)].join(",");
  };
  for(let f=0;f<count;f++){
    const ids=index?[index.getX(f*3),index.getX(f*3+1),index.getX(f*3+2)]:[f*3,f*3+1,f*3+2];
    const keys=ids.map(vertexKey);
    for(let e=0;e<3;e++){const key=[keys[e],keys[(e+1)%3]].sort().join("|");if(!edges.has(key))edges.set(key,[]);edges.get(key).push(f);}
  }
  const cosine=Math.cos(THREE.MathUtils.degToRad(maxDihedral));
  for(const linked of edges.values())for(let i=0;i<linked.length;i++)for(let j=i+1;j<linked.length;j++){
    const a=linked[i],b=linked[j];if(faces[a].dot(faces[b])>=cosine){neighbors[a].add(b);neighbors[b].add(a);}
  }
  faceAdjacencyCache.set(mesh,{geometry,threshold:maxDihedral,neighbors});
  return neighbors;
}

function rebuildMaskOverlay(mesh) {
  const selected = maskSelection.get(mesh);
  const old = maskOverlays.get(mesh);
  if (old) { scene.remove(old); old.geometry.dispose(); maskOverlays.delete(mesh); }
  if (!selected?.size || !mesh.geometry?.attributes?.position) return;
  const source = mesh.geometry, positions = source.attributes.position;
  const points = [];
  for (const faceIndex of selected) {
    const ids = source.index
      ? [source.index.getX(faceIndex*3),source.index.getX(faceIndex*3+1),source.index.getX(faceIndex*3+2)]
      : [faceIndex*3,faceIndex*3+1,faceIndex*3+2];
    for (const id of ids) points.push(new THREE.Vector3().fromBufferAttribute(positions,id).applyMatrix4(mesh.matrixWorld));
  }
  const geometry = new THREE.BufferGeometry().setFromPoints(points);
  const overlay = new THREE.Mesh(geometry,new THREE.MeshBasicMaterial({
    color:0x23d7a1,transparent:true,opacity:.58,depthTest:true,depthWrite:false,
    side:THREE.DoubleSide,polygonOffset:true,polygonOffsetFactor:-2
  }));
  overlay.name="__photo2game_mask_overlay"; overlay.userData.maskOverlay=true;
  scene.add(overlay); maskOverlays.set(mesh,overlay);
}
function updateMaskStatus() {
  let count=0; for(const faces of maskSelection.values()) count+=faces.size;
  if(maskStatus) maskStatus.textContent=(maskEditorEnabled?"Editor 3D ativo":"Editor 3D inativo")+" · "+count+" faces selecionadas. Clique para selecionar; Shift adiciona; Alt remove.";
}
function showSemanticRegions(regions) {
  for(const [mesh,overlay] of maskOverlays){scene.remove(overlay);overlay.geometry.dispose();}
  maskOverlays.clear();maskSelection.clear();
  const byNode=new Map();
  for(const region of regions||[]){
    if(!byNode.has(region.node))byNode.set(region.node,new Set());
    for(const face of region.face_indices||[])byNode.get(region.node).add(Number(face));
  }
  scene.traverse(mesh=>{
    if(!mesh.isMesh||mesh.userData.maskOverlay||!byNode.has(mesh.name))return;
    const faces=byNode.get(mesh.name);
    const valid=new Set([...faces].filter(f=>Number.isInteger(f)&&f>=0&&f<(mesh.geometry.index?mesh.geometry.index.count:mesh.geometry.attributes.position.count)/3));
    if(valid.size){maskSelection.set(mesh,valid);rebuildMaskOverlay(mesh);}
  });
  updateMaskStatus();updateMaskHistoryButtons();
}
function maskHit(event) {
  const rect=renderer.domElement.getBoundingClientRect();
  maskPointer.set(((event.clientX-rect.left)/rect.width)*2-1,-((event.clientY-rect.top)/rect.height)*2+1);
  maskRaycaster.setFromCamera(maskPointer,camera);
  const targets=[];
  scene.traverse(o=>{if(o.isMesh&&!o.userData.maskOverlay&&o.visible&&o.geometry?.attributes?.position)targets.push(o);});
  return maskRaycaster.intersectObjects(targets,false)[0]||null;
}
renderer.domElement.addEventListener("pointerup",()=>{orbit.enabled=mode==="edit";});
renderer.domElement.addEventListener("pointercancel",()=>{if(maskEditorEnabled)orbit.enabled=true;});
function applyFaceEdgeBrush(mesh,hitFaces,kind){
  if(!maskSelection.has(mesh))maskSelection.set(mesh,new Set());
  const selected=maskSelection.get(mesh),neighbors=faceAdjacency(mesh,Number($("mask-dihedral")?.value||75));
  const local=new Set();for(const f of hitFaces){local.add(f);for(const n of neighbors[f]||[])local.add(n);}
  const before=new Set(selected),next=new Set(selected);
  for(const f of local){
    const linked=[...(neighbors[f]||[])];if(!linked.length)continue;
    const votes=linked.reduce((n,id)=>n+(before.has(id)?1:0),0);
    if(kind==="smooth-edges"){
      if(votes>linked.length/2)next.add(f);
      else if(votes<linked.length/2)next.delete(f);
    }else{
      if(before.has(f)&&votes===0)next.delete(f);
      else if(!before.has(f)&&votes>=Math.max(2,Math.ceil(linked.length*.6)))next.add(f);
    }
  }
  selected.clear();for(const f of next)selected.add(f);rebuildMaskOverlay(mesh);
}
function applyMaskPointer(event){
  const mode=$("mask-edit-mode")?.value||"select";
  const radius=mode==="select"?0:Number($("mask-brush-size")?.value||24);
  const step=radius?Math.max(5,Math.round(radius/3)):1;
  const hits=new Map();
  for(let y=-radius;y<=radius;y+=step)for(let x=-radius;x<=radius;x+=step){
    if(radius&&x*x+y*y>radius*radius)continue;
    const hit=maskHit({clientX:event.clientX+x,clientY:event.clientY+y});
    if(!hit)continue;
    if(["texture","paint-area","paint-edge","smooth-area"].includes(mode)){
      const changed=mode==="smooth-area"?smoothTextureHit(hit):paintTextureHit(hit,mode);
      if(changed)recordEditorChange();continue;
    }
    if(mode==="clone"){
      if(event.altKey){cloneBrushSource=null;cloneTextureHit(hit);continue;}
      if(cloneTextureHit(hit))recordEditorChange();continue;
    }
    if(hit.faceIndex!=null){if(!hits.has(hit.object))hits.set(hit.object,new Set());hits.get(hit.object).add(hit.faceIndex);}
  }
  for(const [mesh,hitFaces] of hits){
    if(mode==="smooth-edges"||mode==="refine-edges"){
      applyFaceEdgeBrush(mesh,hitFaces,mode);recordEditorChange();continue;
    }
    if(!maskSelection.has(mesh))maskSelection.set(mesh,new Set());
    const faces=maskSelection.get(mesh),remove=mode==="erase"||event.altKey;
    for(const face of hitFaces){if(remove)faces.delete(face);else faces.add(face);}
    rebuildMaskOverlay(mesh);recordEditorChange();
  }
  updateMaskStatus();
}
renderer.domElement.addEventListener("pointermove",event=>{
  if(!maskEditorEnabled||!maskActive||!(event.buttons&1))return;
  if(($("mask-edit-mode")?.value||"select")==="select")return;
  applyMaskPointer(event);
});
renderer.domElement.addEventListener("pointerdown",event=>{
  if(!maskEditorEnabled||!maskActive||event.button!==0)return;
  orbit.enabled=false;beginEditorGesture();applyMaskPointer(event);
});
renderer.domElement.addEventListener("pointerup",()=>{finishEditorGesture();orbit.enabled=mode==="edit";});
renderer.domElement.addEventListener("pointercancel",()=>{finishEditorGesture();if(maskEditorEnabled)orbit.enabled=true;});
$("mask-editor-toggle")?.addEventListener("click",async()=>{
  maskEditorEnabled=!maskEditorEnabled;maskActive=maskEditorEnabled;
  if(maskEditorEnabled)setMode("edit");
  try{
    const ai=(await api("/api/hybrid/segmentation/status")).result;
    const aiText=ai.available?"GroundingDINO + SAM2 disponíveis no servidor.":"GroundingDINO + SAM2 indisponíveis. Variáveis ausentes: "+(ai.missing_configuration||[]).join(", ")+"; caminhos inválidos: "+(ai.invalid_paths||[]).join(", ");
    const text=$("mask-text-status");if(text)text.textContent=aiText+" A seleção manual continua disponível.";
  }catch{}
  $("mask-editor-toggle").classList.toggle("on",maskEditorEnabled);
  renderer.domElement.style.cursor=maskEditorEnabled?"crosshair":"";
  updateMaskStatus();
});
$("mask-editor-clear")?.addEventListener("click",()=>withEditorHistory(()=>{
  for(const [mesh,overlay] of maskOverlays){scene.remove(overlay);overlay.geometry.dispose();}
  maskOverlays.clear();maskSelection.clear();updateMaskStatus();
}));
function editMaskContours(expand) {
  withEditorHistory(()=>{
    for(const [mesh,faces] of maskSelection){
      const neighbors=faceAdjacency(mesh,Number($("mask-dihedral")?.value||75));
      if(expand){const next=new Set(faces);for(const f of faces)for(const n of neighbors[f]||[])next.add(n);faces.clear();for(const f of next)faces.add(f);}
      else{const next=new Set([...faces].filter(f=>[...(neighbors[f]||[])].every(n=>faces.has(n))));faces.clear();for(const f of next)faces.add(f);}
      rebuildMaskOverlay(mesh);
    }
    updateMaskStatus();
  });
}
function smoothMaskEdges(){
  const iterations=Math.max(1,Math.min(8,Number($("mask-smooth-iterations")?.value||2)));
  const threshold=Math.max(1,Math.min(180,Number($("mask-dihedral")?.value||75)));
  withEditorHistory(()=>{
    for(const [mesh,faces] of maskSelection){
      const neighbors=faceAdjacency(mesh,threshold);
      for(let pass=0;pass<iterations;pass++){
        const next=new Set(faces),count=neighbors.length;
        for(let f=0;f<count;f++){
          const adjacent=[...neighbors[f]||[]];if(!adjacent.length)continue;
          const selected=adjacent.reduce((n,id)=>n+(faces.has(id)?1:0),0);
          if(selected>adjacent.length/2)next.add(f);
          else if(selected<adjacent.length/2)next.delete(f);
        }
        faces.clear();for(const f of next)faces.add(f);
      }
      rebuildMaskOverlay(mesh);
    }
    updateMaskStatus();
  });
}
$("mask-contour-expand")?.addEventListener("click",()=>editMaskContours(true));
$("mask-contour-contract")?.addEventListener("click",()=>editMaskContours(false));
$("mask-smooth-edges")?.addEventListener("click",smoothMaskEdges);
$("mask-undo")?.addEventListener("click",undoMaskEdit);
$("mask-redo")?.addEventListener("click",redoMaskEdit);
window.addEventListener("keydown",event=>{
  if(!(event.ctrlKey||event.metaKey)||event.key.toLowerCase()!=="z")return;
  if(["INPUT","TEXTAREA","SELECT"].includes(document.activeElement?.tagName))return;
  event.preventDefault();if(event.shiftKey)redoMaskEdit();else undoMaskEdit();
});
window.addEventListener("keydown",event=>{
  if(!(event.ctrlKey||event.metaKey)||event.key.toLowerCase()!=="y")return;
  if(["INPUT","TEXTAREA","SELECT"].includes(document.activeElement?.tagName))return;
  event.preventDefault();redoMaskEdit();
});
$("mask-save-manual")?.addEventListener("click",async()=>{
  const target=$("mask-editor-status"),version=$("hybrid-version")?.value.trim();
  if(!pid||pid==="novo"||!version){target.textContent="Abra um projeto e informe a versão híbrida.";return;}
  const targets=[];
  for(const [mesh,faces] of maskSelection){
    if(!faces.size)continue;
    targets.push({node:mesh.name||mesh.parent?.name||"",geometry:"",face_indices:[...faces]});
  }
  if(!targets.length){target.textContent="Selecione faces antes de salvar.";return;}
  try{
    const label=$("semantic-label")?.value.trim()||"Seleção manual";
    const result=(await api("/api/hybrid/segmentation/"+pid+"/"+version+"/manual",{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({label,targets})
    })).result;
    const select=$("semantic-region-select");select.replaceChildren();
    for(const region of result.regions){const option=document.createElement("option");option.value=region.region_id;option.textContent=region.label+" · "+region.face_count+" faces (manual)";select.append(option);}
    showSemanticRegions(result.regions||[]);
    target.textContent="Seleção manual salva e destacada: "+result.selected_face_ids.length+" faces associadas ao GLB híbrido.";
  }catch(e){target.textContent="Não foi possível associar as faces ao GLB híbrido: "+e.message;}
});

async function captureSemanticViews() {
  const box=new THREE.Box3();scene.traverse(o=>{if(o.isMesh&&!o.userData.maskOverlay&&o.visible)box.expandByObject(o);});
  if(box.isEmpty())throw new Error("A cena não contém malhas 3D visíveis.");
  const center=box.getCenter(new THREE.Vector3()),radius=Math.max(box.getSize(new THREE.Vector3()).length()*1.8,1);
  const dirs=[[0,0,1],[0,0,-1],[-1,0,0],[1,0,0],[0,1,0],[1,.65,1]];
  const upHints=[[0,1,0],[0,1,0],[0,1,0],[0,1,0],[0,0,-1],[0,1,0]];
  const original={position:camera.position.clone(),quaternion:camera.quaternion.clone(),aspect:camera.aspect,fov:camera.fov,near:camera.near,far:camera.far,pixelRatio:renderer.getPixelRatio()};
  const size=768,files=[];
  const overlayVisibility=[];
  scene.traverse(o=>{if(o.userData.maskOverlay){overlayVisibility.push([o,o.visible]);o.visible=false;}});
  try{
    renderer.setPixelRatio(1);renderer.setSize(size,size,false);camera.aspect=1;camera.fov=2*Math.atan(1/(2*.92))*(180/Math.PI);camera.updateProjectionMatrix();
    for(let i=0;i<dirs.length;i++){
      const spec=semanticCameraViews?.[semanticViews[i]]?.camera;
      if(spec){
        camera.position.fromArray(spec.eye);camera.up.fromArray(spec.up);
        camera.lookAt(new THREE.Vector3().fromArray(spec.center));
        camera.fov=2*Math.atan(768/(2*spec.focal))*(180/Math.PI);camera.near=spec.near;camera.far=spec.far;
      }else{
        const dir=new THREE.Vector3(...dirs[i]).normalize();
        camera.position.copy(center).addScaledVector(dir,radius);
        camera.up.set(...upHints[i]);camera.lookAt(center);
      }
      camera.updateProjectionMatrix();camera.updateMatrixWorld(true);
      renderer.render(scene,camera);
      const blob=await new Promise(resolve=>renderer.domElement.toBlob(resolve,"image/png"));
      if(!blob)throw new Error("Não foi possível capturar a vista "+semanticViews[i]);
      files.push(new File([blob],semanticViews[i]+".png",{type:"image/png"}));
    }
  }finally{
    for(const [o,v] of overlayVisibility)o.visible=v;
    camera.position.copy(original.position);camera.quaternion.copy(original.quaternion);
    camera.aspect=original.aspect;camera.fov=original.fov;camera.near=original.near;camera.far=original.far;camera.updateProjectionMatrix();
    renderer.setPixelRatio(original.pixelRatio);renderer.setSize(window.innerWidth,window.innerHeight);renderer.render(scene,camera);
  }
  return files;
}
$("mask-text-select")?.addEventListener("click",async()=>{
  const target=$("mask-text-status"),prompt=$("mask-text-prompt")?.value.trim(),version=$("hybrid-version")?.value.trim();
  if(!pid||pid==="novo"||!version){target.textContent="Abra um projeto e informe a versão híbrida.";return;}
  if(!prompt){target.textContent="Digite a parte que deseja selecionar.";return;}
  const button=$("mask-text-select");button.disabled=true;
  try{
    target.textContent="Preparando câmeras de referência...";
    if(!semanticCameraViews){
      const views=(await api("/api/hybrid/segmentation/"+pid+"/"+version+"/views",{method:"POST"})).result;
      semanticCameraViews=views.views;
    }
    target.textContent="Capturando seis vistas e executando GroundingDINO + SAM2...";
    const images=await captureSemanticViews(),fd=new FormData();
    fd.append("prompt",prompt);fd.append("label",prompt);fd.append("min_votes","1");
    images.forEach((file,i)=>fd.append("image_"+semanticViews[i],file,file.name));
    const result=(await api("/api/hybrid/segmentation/"+pid+"/"+version+"/text-prompt",{method:"POST",body:fd})).result;
    const select=$("semantic-region-select");select.replaceChildren();
    for(const region of result.regions||[]){const option=document.createElement("option");option.value=region.region_id;option.textContent=region.label+" · "+region.face_count+" faces";select.append(option);}
    showSemanticRegions(result.regions||[]);
    target.textContent="Seleção textual concluída: "+(result.regions||[]).length+" região(ões). A região foi destacada no viewer; use o pincel para corrigir.";
  }catch(e){target.textContent="Seleção textual indisponível: "+e.message;}
  finally{button.disabled=false;}
});

$("semantic-build-views")?.addEventListener("click", async () => {
 const target=$("semantic-views-result"),version=$("hybrid-version")?.value.trim();
 if(!pid||pid==="novo"||!version){target.textContent="Abra um projeto e informe a versão híbrida.";return;}
 const button=$("semantic-build-views");button.disabled=true;target.textContent="Calculando seis mapas de IDs de triângulos e profundidade...";
 try{
  const r=(await api("/api/hybrid/segmentation/"+pid+"/"+version+"/views",{method:"POST"})).result;
  semanticCameraViews=r.views;
  target.replaceChildren(document.createTextNode("Faces indexadas: "+r.face_count+" · resolução "+r.resolution+" × "+r.resolution+" · "));
  for(const view of semanticViews){const a=document.createElement("a");a.href=r.maps[view];a.target="_blank";a.rel="noopener";a.textContent=view+"_face_ids.png";target.append(a,document.createTextNode(" · "));}
  target.append(document.createTextNode(r.instruction));
 }catch(e){target.textContent="Falha ao gerar mapas: "+e.message;}
 finally{button.disabled=false;}
});
$("semantic-project-masks")?.addEventListener("click",async()=>{
 const target=$("semantic-project-result"),version=$("hybrid-version")?.value.trim();
 if(!pid||pid==="novo"||!version){target.textContent="Abra um projeto e informe a versão híbrida.";return;}
 const fd=new FormData();fd.append("label",$("semantic-label").value.trim());fd.append("min_votes",$("semantic-min-votes").value);
 for(const view of semanticViews){const file=$("semantic-mask-"+view)?.files?.[0];if(!file){target.textContent="Selecione a máscara PNG da vista "+view+".";return;}fd.append("mask_"+view,file,file.name);}
 const button=$("semantic-project-masks");button.disabled=true;target.textContent="Projetando máscaras sobre os IDs de faces e combinando evidências...";
 try{
  const r=(await api("/api/hybrid/segmentation/"+pid+"/"+version+"/project",{method:"POST",body:fd})).result;
  const select=$("semantic-region-select");select.replaceChildren();
  for(const region of r.regions){const option=document.createElement("option");option.value=region.region_id;option.textContent=region.region_id+" · "+region.label+" · "+region.face_count+" faces · "+region.node;select.append(option);}
  if(!r.regions.length){const option=document.createElement("option");option.value="";option.textContent="Nenhuma região conectada encontrada";select.append(option);}
  target.textContent="Faces selecionadas: "+r.selected_face_ids.length+" · regiões conectadas: "+r.regions.length+" · câmeras: "+Object.keys(r.camera_evidence).length+" · "+r.note;
  window.semanticSurfaceRegions=r;showSemanticRegions(r.regions||[]);
 }catch(e){target.textContent="Projeção falhou: "+e.message;}
 finally{button.disabled=false;}
});
$("semantic-operation")?.addEventListener("change",()=>{
 const op=$("semantic-operation").value,input=$("semantic-value");
 if(op==="scale"){input.min="0.8";input.max="1.2";input.step="0.01";input.value="1.05";}
 else if(op==="translate"){input.min="-0.25";input.max="0.25";input.step="0.01";input.value="0.05";}
 else{input.min="-15";input.max="15";input.step="0.5";input.value="5";}
});
$("semantic-refine")?.addEventListener("click",async()=>{
 const target=$("semantic-refine-result"),version=$("hybrid-version")?.value.trim(),regionId=$("semantic-region-select")?.value;
 if(!pid||pid==="novo"||!version||!regionId){target.textContent="Gere as máscaras e selecione uma região semântica.";return;}
 const kind=$("semantic-operation").value,value=Number($("semantic-value").value);
 const operation={operation:kind,axis:$("semantic-axis").value};
 if(kind==="scale")operation.factor=value;else if(kind==="translate")operation.amount=value;else operation.angle_degrees=value;
 const button=$("semantic-refine");button.disabled=true;target.textContent="Aplicando edição local com suavização de borda e preservação de atributos...";
 try{
  const r=(await api("/api/hybrid/segmentation/"+pid+"/"+version+"/refine",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
   region_id:regionId,operation,falloff_rings:Number($("semantic-falloff").value)})})).result;
  $("hybrid-version").value=r.version;window.hybridLastReview=null;
  target.textContent="Nova versão "+r.version+" criada · região "+r.semantic_region.label+" · faces editadas "+r.semantic_refinement.faces_modified+
   " · vértices no falloff "+r.semantic_refinement.vertices_in_falloff+". "+r.semantic_refinement.continuity+" Execute novamente a avaliação visual.";
 }catch(e){target.textContent="Edição localizada falhou: "+e.message;}
 finally{button.disabled=false;}
});
$("hybrid-refine")?.addEventListener("click",async()=>{
 const target=$("hybrid-review-result"),version=$("hybrid-version").value.trim(); if(!pid||pid==="novo"||!version){target.textContent="Informe uma versão.";return;}
 try{
 const raw=$("hybrid-operations").value.trim(); const operations=raw?JSON.parse(raw):(window.hybridLastReview?.visual_critic?.corrections||[]);
 if(!Array.isArray(operations)||!operations.length)throw new Error("A crítica não forneceu operações seguras. Edite o JSON com pelo menos uma operação permitida.");
 const r=(await api("/api/hybrid/refine/"+pid+"/"+version,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({notes:$("hybrid-corrections").value,operations})})).result;
 $("hybrid-version").value=r.version;window.hybridLastReview=null;target.textContent="Nova versão "+r.version+" criada com "+(r.refinement.operations_applied||[]).length+" operação(ões), escopo "+r.refinement_scope+". Componentes alterados: "+(r.refinement.components_modified||[]).join(", ")+" A anterior foi preservada; renderize e avalie novamente.";
 }catch(e){target.textContent="Refinamento falhou: "+e.message;}
});
$("hybrid-approve")?.addEventListener("click",async()=>{const target=$("hybrid-review-result"),version=$("hybrid-version").value.trim();if(!pid||pid==="novo"||!version){target.textContent="Informe uma versão.";return;}try{const r=await api("/api/hybrid/approve/"+pid+"/"+version,{method:"POST"});const gltf=await gltfLoader.loadAsync(r.approved_visual_url);stage.setExternal(gltf.scene);target.textContent=r.note+" · GLB publicado e carregado no viewer: "+r.approved_visual_url;const colliderPath=$("rapier-collider-path");if(colliderPath)colliderPath.value="hybrid/approved_visual.glb";setStatus("Malha híbrida visual aprovada ativa; colliders Rapier ainda exigem decomposição e aprovação independentes.");}catch(e){target.textContent="Aprovação recusada: "+e.message;}});
refreshHybridStatus();
$('multiview-generate')?.addEventListener('click', async () => {
  const files=[...($('multiview-photos')?.files || [])], target=$('multiview-result');
  if(!pid || pid==='novo'){target.textContent='Gere primeiro um projeto enviando uma foto.';return;}
  if(files.length<2){target.textContent='Selecione pelo menos duas fotografias do mesmo objeto.';return;}
  const button=$('multiview-generate'); button.disabled=true; target.textContent='Enviando vistas para Hunyuan3D-2mv...';
  try{
    const fd=new FormData(); files.forEach(file=>fd.append('images',file,file.name));
    const result=await api('/api/reconstruct/multiview/'+pid,{method:'POST',body:fd});
    const link=document.createElement('a'); link.href=result.url; link.target='_blank'; link.rel='noopener'; link.textContent='Abrir malha GLB gerada';
    target.replaceChildren(link); target.prepend(document.createTextNode('Reconstrução concluída · '));
  }catch(error){target.textContent='Falha no Hunyuan3D-2mv: '+error.message;}
  finally{button.disabled=false;}
});

$('world-reconstruct')?.addEventListener('click', async () => {
  const target=$('world-results');
  if (!pid || pid==='novo') { target.textContent='Envie uma foto e gere um projeto antes de iniciar a reconstrução de cena.'; return; }
  const button=$('world-reconstruct'); button.disabled=true; target.textContent='Executando serviços de cena. Isso pode levar vários minutos...';
  try {
    const result=await api('/api/world/reconstruct/'+pid,{method:'POST'});
    target.replaceChildren();
    for(const item of result.results || []) {
      const line=document.createElement('p'); line.textContent=item.label+' · '+item.status+' · '+(item.format || item.kind || 'artefato'); target.appendChild(line);
      const url=item.preview_url || item.artifact_url;
      if(url) { const link=document.createElement('a'); link.href=url; link.target='_blank'; link.rel='noopener'; link.textContent='Abrir resultado '+item.label; target.appendChild(link); }
    }
    for(const [key,error] of Object.entries(result.failures || {})) { const line=document.createElement('p'); line.textContent=key+': '+error; target.appendChild(line); }
    if(!(result.results || []).length && !Object.keys(result.failures || {}).length) target.textContent='Nenhum motor de cena habilitado ou configurado.';
  } catch(error) { target.textContent='Falha na reconstrução de cena: '+error.message; }
  finally { button.disabled=false; }
});

// ---------- verificação de dependências -------------------------------------------------------
const $depsModal = $('deps-modal');
function setDepsModal(open) {
  $depsModal.classList.toggle('open', open);
  if (open) runDependencyCheck();
}
$('check-dependencies-open')?.addEventListener('click', () => setDepsModal(true));
$('deps-close')?.addEventListener('click', () => setDepsModal(false));
$depsModal?.addEventListener('click', event => { if (event.target === $depsModal) setDepsModal(false); });
$('deps-run')?.addEventListener('click', runDependencyCheck);
document.addEventListener('keydown', event => { if (event.key === 'Escape') setDepsModal(false); });

async function runDependencyCheck() {
  const summary = $('deps-summary'), results = $('deps-results'), button = $('deps-run');
  if (!summary || !results) return;
  button.disabled = true;
  summary.textContent = 'Verificando dependências no servidor...';
  results.innerHTML = '';
  try {
    const report = await api('/api/dependencies');
    summary.textContent = report.ok
      ? '✓ Dependências obrigatórias encontradas · Python ' + report.python_version +
        ' · ' + report.optional_missing + ' item(ns) opcional(is) ausente(s).'
      : '⚠ ' + report.required_missing + ' dependência(s) obrigatória(s) ausente(s) · Python ' + report.python_version;
    const group = document.createElement('div');
    group.className = 'dep-group';
    for (const item of report.checks) {
      const row = document.createElement('div');
      row.className = 'dep-row';
      const left = document.createElement('div');
      left.textContent = item.name + (item.required ? ' (obrigatória)' : ' (opcional)');
      const right = document.createElement('div');
      right.className = item.available ? 'dep-ok' : (item.required ? 'dep-fail' : 'muted');
      right.textContent = item.available ? '✓ OK' : (item.required ? '✕ Ausente' : '○ Não instalado');
      const detail = document.createElement('span');
      detail.className = 'dep-detail';
      detail.textContent = item.detail || '';
      left.appendChild(detail);
      row.append(left, right);
      group.appendChild(row);
    }
    results.appendChild(group);
    if (!report.ok) {
      const missing = report.checks.filter(x => x.required && !x.available).map(x => x.name);
      const hint = document.createElement('p');
      hint.className = 'dep-fail';
      hint.textContent = 'Instale/corrija os itens obrigatórios ausentes. Para pacotes Python, execute: pip install -r requirements.txt. Depois reinicie o servidor e verifique novamente.';
      results.appendChild(hint);
    }
  } catch (error) {
    summary.textContent = 'Não foi possível verificar: ' + error.message;
  } finally { button.disabled = false; }
}

// ---------- eventos ----------------------------------------------------------------------------
$photo.addEventListener('change', e => {
  const f = e.target.files[0];
  if (!f) return;
  // Mantém o arquivo no input e mostra o nome em um texto próprio (o input limpo voltaria a "Nenhum arquivo")
  $photoName.textContent = `Foto selecionada: ${f.name}`;
  guard(() => uploadPhoto(f)).finally(() => { e.target.value = ''; });
});
$glb.addEventListener('change', e => {
  const f = e.target.files[0];
  e.target.value = '';
  if (f) guard(() => loadTestGlb(URL.createObjectURL(f), f.name));
});
$modeTest.addEventListener('click', () => setMode('test'));
$modeEdit.addEventListener('click', () => setMode('edit'));

window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// ---------- inicialização ----------------------------------------------------------------------
setProject(S, null);                 // palco padrão enquanto nenhuma foto foi enviada
setMode('test');
checkServer();

const params = new URLSearchParams(location.search);
if (params.get('projeto')) guard(() => openProject(params.get('projeto')));
else if (params.get('scene')) guard(() => loadTestGlb(params.get('scene'), params.get('scene')));
else setStatus('Envie uma foto do local para começar.');

requestAnimationFrame(frame);

