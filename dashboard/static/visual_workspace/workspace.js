import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const state = {
  token: localStorage.getItem('pai_visual_token') || '',
  activeAssetId: null,
  activeMeshAssetId: null,
  wireframe: false,
  autoRotate: false,
  meshNodes: [],
  ws: null,
};

const el = (id) => document.getElementById(id);
const logBox = el('logBox');
function addLog(msg) {
  const ts = new Date().toLocaleTimeString();
  logBox.textContent = `[${ts}] ${msg}\n` + logBox.textContent.slice(0, 4000);
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (state.token) headers['Authorization'] = `Bearer ${state.token}`;
  if (opts.body && typeof opts.body === 'string' && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  const resp = await fetch(path, { ...opts, headers });
  if (!resp.ok) {
    const txt = await resp.text();
    throw new Error(`${resp.status}: ${txt}`);
  }
  return resp;
}

// ── Three.js Scene Setup ─────────────────────────────────────────────────
const canvas = el('canvas3d');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setClearColor(0x080b10, 1);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(45, 1, 0.01, 200);
camera.position.set(1.8, 1.4, 2.2);

const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;

scene.add(new THREE.AmbientLight(0xffffff, 0.85));
const keyLight = new THREE.DirectionalLight(0xffffff, 1.6);
keyLight.position.set(3, 5, 4);
scene.add(keyLight);
const fillLight = new THREE.DirectionalLight(0x9bb8ff, 0.7);
fillLight.position.set(-4, 2, -3);
scene.add(fillLight);

const grid = new THREE.GridHelper(6, 12, 0x2a364d, 0x1a2232);
scene.add(grid);

let loadedRoot = null;
const loader = new GLTFLoader();

function resizeRenderer() {
  const wrap = canvas.parentElement;
  if (!wrap) return;
  const w = Math.max(200, wrap.clientWidth);
  const h = Math.max(200, wrap.clientHeight);
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resizeRenderer);
resizeRenderer();

function animate() {
  requestAnimationFrame(animate);
  controls.autoRotate = state.autoRotate;
  controls.update();
  renderer.render(scene, camera);
}
animate();

function showTab(mode) {
  const show3d = mode === '3d';
  el('canvas3d').style.display = show3d ? 'block' : 'none';
  el('imgPreview').style.display = show3d ? 'none' : 'block';
  el('tab3dBtn').classList.toggle('active', show3d);
  el('tab2dBtn').classList.toggle('active', !show3d);
  if (show3d) resizeRenderer();
}

function fitCameraToObject(obj) {
  const box = new THREE.Box3().setFromObject(obj);
  if (box.isEmpty()) return;
  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());
  const maxDim = Math.max(size.x, size.y, size.z, 0.1);
  controls.target.copy(center);
  camera.position.copy(center).add(new THREE.Vector3(maxDim * 1.4, maxDim * 1.0, maxDim * 1.6));
  controls.update();
}

function renderHierarchyTree() {
  const list = el('hierarchyList');
  list.innerHTML = '';
  if (!state.meshNodes.length) {
    list.innerHTML = '<div class="mono">No mesh nodes loaded.</div>';
    return;
  }
  state.meshNodes.forEach((entry, idx) => {
    const row = document.createElement('label');
    row.className = 'list-item';
    const left = document.createElement('span');
    left.textContent = entry.name || `Mesh_${idx}`;
    const chk = document.createElement('input');
    chk.type = 'checkbox';
    chk.checked = entry.mesh.visible;
    chk.style.width = 'auto';
    chk.onchange = () => { entry.mesh.visible = chk.checked; };
    row.appendChild(left);
    row.appendChild(chk);
    list.appendChild(row);
  });
}

async function loadGlbAsset(assetId) {
  showTab('3d');
  state.activeMeshAssetId = assetId;
  addLog(`Loading GLB mesh ${assetId}...`);
  const resp = await api(`/api/assets/${assetId}/download`);
  const buf = await resp.arrayBuffer();
  loader.parse(buf, '', (gltf) => {
    if (loadedRoot) scene.remove(loadedRoot);
    loadedRoot = gltf.scene;
    scene.add(loadedRoot);
    state.meshNodes = [];
    loadedRoot.traverse((child) => {
      if (child.isMesh) {
        if (child.material) child.material.wireframe = state.wireframe;
        state.meshNodes.push({ name: child.name, mesh: child });
      }
    });
    fitCameraToObject(loadedRoot);
    renderHierarchyTree();
    fetchHierarchyMeta(assetId);
    addLog(`Loaded GLB (${state.meshNodes.length} mesh node(s)).`);
  }, (err) => addLog(`GLB parse error: ${err}`));
}

function renderExports(exportsObj) {
  const box = el('exportLinks');
  box.innerHTML = '';
  for (const [fmt, info] of Object.entries(exportsObj || {})) {
    const aid = info && info.id;
    if (!aid) continue;
    const btn = document.createElement('button');
    btn.className = 'secondary';
    btn.textContent = `Download ${fmt.toUpperCase()}`;
    btn.onclick = async () => {
      const resp = await api(`/api/assets/${aid}/download`);
      const blob = await resp.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `pai_model_${aid.slice(0, 8)}.${fmt}`;
      a.click();
    };
    box.appendChild(btn);
  }
}

async function fetchHierarchyMeta(assetId) {
  try {
    const data = await (await api(`/api/visual/3d/hierarchy/${assetId}`)).json();
    el('rigBadge').textContent = data.has_rigging ? 'Rigged: Yes' : 'Rigged: No';
    el('decompBadge').textContent = data.has_semantic_decomposition ? 'Semantic Parts' : 'Connected Islands Only';
    el('meshStats').textContent = JSON.stringify(data.validation || {}, null, 2);
  } catch (e) {
    addLog(`Hierarchy fetch note: ${e.message}`);
  }
}

async function showImageAsset(assetId) {
  showTab('2d');
  const resp = await api(`/api/assets/${assetId}/download`);
  const blob = await resp.blob();
  el('imgPreview').src = URL.createObjectURL(blob);
}

async function refreshHealthAndNodes() {
  const h = await (await api('/api/visual/health')).json();
  el('releaseBadge').textContent = h.release || 'Visual Engine';
  el('zeroCostBadge').textContent = h.zero_cost_mode ? 'ZERO_COST: ON' : 'ZERO_COST: OFF';
  el('vramBadge').textContent = `Max Single GPU: ${h.max_single_node_vram_mb} MB (Unpooled)`;
  const nodesResp = await (await api('/api/visual/nodes')).json();
  el('nodeList').innerHTML = (nodesResp.nodes || [])
    .map((n) => `<div><strong>${n.node_id}</strong> [${n.role}/${n.status}]<br/>${n.gpu_name} (${n.vram_free_mb}/${n.vram_total_mb} MB)</div>`)
    .join('<hr style="border-color:#263044"/>') || 'No registered nodes';
}

async function refreshAssets() {
  const data = await (await api('/api/visual/assets?limit=25')).json();
  const list = el('assetList');
  list.innerHTML = '';
  for (const a of (data.assets || [])) {
    const div = document.createElement('div');
    div.className = 'list-item';
    div.innerHTML = `<span>${a.label || a.id.slice(0, 8)}</span><span class="mono">${a.kind}</span>`;
    div.onclick = () => {
      state.activeAssetId = a.id;
      el('activeAssetLabel').textContent = `${a.id.slice(0, 8)} (${a.kind})`;
      if (a.kind === 'mesh' || (a.storage_uri || '').toLowerCase().endsWith('.glb')) {
        loadGlbAsset(a.id);
      } else {
        showImageAsset(a.id);
      }
    };
    list.appendChild(div);
  }
}

function connectWs() {
  if (!state.token) return;
  if (state.ws) try { state.ws.close(); } catch (_) {}
  const wsProto = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${wsProto}://${location.host}/ws/visual?token=${encodeURIComponent(state.token)}`);
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      const evt = msg.event || 'event';
      addLog(`${evt}: ${JSON.stringify(msg).slice(0, 180)}`);
      if (evt === 'visual.job.completed') {
        refreshAssets();
        const rs = msg.result_summary || {};
        const aid = msg.asset_id || rs.asset_id;
        if (rs.summary) el('vlmOut').textContent = rs.summary;
        if (rs.exports) renderExports(rs.exports);
        if (aid && ((msg.model_id || '').toLowerCase().includes('tripo') || (msg.model_id || '').toLowerCase().includes('blender') || rs.exports)) {
          loadGlbAsset(aid);
        }
      }
    } catch (_) {}
  };
  state.ws = ws;
}

el('loginBtn').onclick = async () => {
  try {
    const res = await fetch('/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pin: el('pinInput').value.trim() }),
    });
    const data = await res.json();
    if (!res.ok || !data.token) throw new Error(data.detail || 'Login failed');
    state.token = data.token;
    localStorage.setItem('pai_visual_token', state.token);
    el('authStatus').textContent = 'Unlocked';
    await refreshHealthAndNodes();
    await refreshAssets();
    connectWs();
  } catch (e) {
    addLog(`Auth failed: ${e.message}`);
  }
};

el('genBtn').onclick = async () => {
  const res = await (await api('/api/visual/images/generate', {
    method: 'POST',
    body: JSON.stringify({ prompt: el('promptInput').value, style_intent: el('styleSelect').value }),
  })).json();
  addLog(`Queued SDXL job ${res.job.id}`);
};

el('removeBgBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/images/remove-bg', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: state.activeAssetId }),
  })).json();
  addLog(`Queued bg_remove job ${res.job.id}`);
};

el('understandBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/understand', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: state.activeAssetId, question: el('questionInput').value }),
  })).json();
  addLog(`Queued Qwen2.5-VL job ${res.job.id}`);
};

el('segmentBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/segment', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: state.activeAssetId, auto_everything: true }),
  })).json();
  addLog(`Queued SAM 2.1 job ${res.job.id}`);
};

el('recon3dBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/3d/reconstruct', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: state.activeAssetId, export_formats: ['glb', 'obj', 'stl'] }),
  })).json();
  addLog(`Queued 3D reconstruction job ${res.job.id}`);
};

el('exportGlbBtn').onclick = async () => {
  const aid = state.activeMeshAssetId || state.activeAssetId;
  if (!aid) return addLog('Select a 3D mesh asset first.');
  const res = await (await api('/api/visual/3d/export', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: aid, export_formats: ['glb', 'obj', 'stl'] }),
  })).json();
  addLog(`Queued Blender export job ${res.job.id}`);
};

el('refreshAssetsBtn').onclick = () => refreshAssets().catch((e) => addLog(e.message));
el('tab3dBtn').onclick = () => showTab('3d');
el('tab2dBtn').onclick = () => showTab('2d');
el('wireframeBtn').onclick = () => {
  state.wireframe = !state.wireframe;
  if (loadedRoot) loadedRoot.traverse((c) => { if (c.isMesh && c.material) c.material.wireframe = state.wireframe; });
};
el('autorotateBtn').onclick = () => { state.autoRotate = !state.autoRotate; };
el('resetCamBtn').onclick = () => { if (loadedRoot) fitCameraToObject(loadedRoot); };

if (state.token) {
  el('authStatus').textContent = 'Token saved';
  refreshHealthAndNodes().then(refreshAssets).then(connectWs).catch(() => {
    el('authStatus').textContent = 'Token expired — re-enter PIN';
  });
}
