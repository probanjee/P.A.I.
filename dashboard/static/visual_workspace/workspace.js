import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const state = {
  token: localStorage.getItem('pai_visual_token') || '',
  activeAssetId: null,
  activeMeshAssetId: null,
  wireframe: false,
  autoRotate: false,
  showBones: true,
  meshNodes: [],
  skeletonHelper: null,
  ws: null,
  canvasMode: 'view', // view | brush | point | box
  samPoints: [],      // [x, y, 1] in natural pixels
  samBoxes: [],       // [x1, y1, x2, y2] in natural pixels
  hasBrushMask: false,
  drawing: false,
  boxStart: null,
};

const el = (id) => document.getElementById(id);
const logBox = el('logBox');
function addLog(msg) {
  const ts = new Date().toLocaleTimeString();
  logBox.textContent = `[${ts}] ${msg}\n` + logBox.textContent.slice(0, 4500);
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
  el('stage2d').style.display = show3d ? 'none' : 'flex';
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

function applyExplodePreview(factor) {
  el('explodeVal').textContent = `${Math.round(factor * 100)}%`;
  if (!state.meshNodes.length) return;
  for (const entry of state.meshNodes) {
    entry.mesh.position.copy(entry.basePos).addScaledVector(entry.radialDir, factor * 0.45);
  }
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
    if (state.skeletonHelper) {
      scene.remove(state.skeletonHelper);
      state.skeletonHelper = null;
    }
    loadedRoot = gltf.scene;
    scene.add(loadedRoot);

    const rootBox = new THREE.Box3().setFromObject(loadedRoot);
    const globalCenter = rootBox.isEmpty() ? new THREE.Vector3() : rootBox.getCenter(new THREE.Vector3());

    state.meshNodes = [];
    const foundBones = [];
    loadedRoot.traverse((child) => {
      if (child.isBone) foundBones.push(child.name);
      if (child.isMesh) {
        if (child.material) child.material.wireframe = state.wireframe;
        const mbox = new THREE.Box3().setFromObject(child);
        const mc = mbox.isEmpty() ? new THREE.Vector3() : mbox.getCenter(new THREE.Vector3());
        const dir = mc.sub(globalCenter);
        if (dir.length() < 1e-4) {
          const i = state.meshNodes.length;
          dir.set(Math.cos(i * 2.4), 0.35, Math.sin(i * 2.4));
        }
        dir.normalize();
        state.meshNodes.push({
          name: child.name,
          mesh: child,
          basePos: child.position.clone(),
          radialDir: dir,
        });
      }
    });

    if (foundBones.length > 0) {
      state.skeletonHelper = new THREE.SkeletonHelper(loadedRoot);
      state.skeletonHelper.visible = state.showBones;
      scene.add(state.skeletonHelper);
      el('boneList').textContent = `Bones (${foundBones.length}): ${foundBones.slice(0, 12).join(', ')}`;
    } else {
      el('boneList').textContent = 'Bones: none (static mesh)';
    }

    el('explodeSlider').value = '0';
    el('explodeVal').textContent = '0%';
    fitCameraToObject(loadedRoot);
    renderHierarchyTree();
    fetchHierarchyMeta(assetId);
    addLog(`Loaded GLB (${state.meshNodes.length} mesh node(s), ${foundBones.length} bone(s)).`);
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
    el('rigBadge').textContent = data.has_rigging ? 'Rigged: Yes' : 'No Armature';
    el('rigBadge').className = data.has_rigging ? 'badge ok' : 'badge warn';
    el('decompBadge').textContent = data.has_semantic_decomposition ? 'Semantic Parts' : 'Connected Islands Only';
    el('meshStats').textContent = JSON.stringify(data.validation || {}, null, 2);
    if ((data.bones || []).length) {
      el('boneList').textContent = data.bones.map((b) => `${b.name}${b.parent ? ` <- ${b.parent}` : ''}`).join('\n');
    }
  } catch (e) {
    addLog(`Hierarchy fetch note: ${e.message}`);
  }
}

// ── 2D Mask Brush & SAM 2 Point/Box Canvas ───────────────────────────────
const imgEl = el('imgPreview');
const maskCanvas = el('maskCanvas');
const maskCtx = maskCanvas.getContext('2d');

function syncMaskCanvasSize() {
  if (!imgEl.naturalWidth || !imgEl.naturalHeight) return;
  maskCanvas.width = imgEl.naturalWidth;
  maskCanvas.height = imgEl.naturalHeight;
  maskCtx.clearRect(0, 0, maskCanvas.width, maskCanvas.height);
  state.samPoints = [];
  state.samBoxes = [];
  state.hasBrushMask = false;
}

imgEl.addEventListener('load', syncMaskCanvasSize);

function setCanvasMode(mode) {
  state.canvasMode = mode;
  el('modeViewBtn').classList.toggle('active', mode === 'view');
  el('modeBrushBtn').classList.toggle('active', mode === 'brush');
  el('modePointBtn').classList.toggle('active', mode === 'point');
  el('modeBoxBtn').classList.toggle('active', mode === 'box');
  maskCanvas.style.pointerEvents = mode === 'view' ? 'none' : 'auto';
}

function getNaturalXY(ev) {
  const rect = maskCanvas.getBoundingClientRect();
  const sx = maskCanvas.width / Math.max(1, rect.width);
  const sy = maskCanvas.height / Math.max(1, rect.height);
  return [
    Math.round((ev.clientX - rect.left) * sx),
    Math.round((ev.clientY - rect.top) * sy),
  ];
}

maskCanvas.addEventListener('pointerdown', (ev) => {
  if (!maskCanvas.width) return;
  const [x, y] = getNaturalXY(ev);
  if (state.canvasMode === 'brush') {
    state.drawing = true;
    state.hasBrushMask = true;
    maskCtx.fillStyle = 'rgba(255,255,255,0.85)';
    maskCtx.beginPath();
    maskCtx.arc(x, y, Math.max(10, Math.round(maskCanvas.width * 0.025)), 0, Math.PI * 2);
    maskCtx.fill();
  } else if (state.canvasMode === 'point') {
    state.samPoints.push([x, y, 1]);
    maskCtx.fillStyle = '#2dd4bf';
    maskCtx.beginPath();
    maskCtx.arc(x, y, Math.max(6, Math.round(maskCanvas.width * 0.012)), 0, Math.PI * 2);
    maskCtx.fill();
    addLog(`Added SAM 2.1 point [${x}, ${y}]`);
  } else if (state.canvasMode === 'box') {
    state.boxStart = [x, y];
  }
});

maskCanvas.addEventListener('pointermove', (ev) => {
  if (!state.drawing || state.canvasMode !== 'brush') return;
  const [x, y] = getNaturalXY(ev);
  maskCtx.fillStyle = 'rgba(255,255,255,0.85)';
  maskCtx.beginPath();
  maskCtx.arc(x, y, Math.max(10, Math.round(maskCanvas.width * 0.025)), 0, Math.PI * 2);
  maskCtx.fill();
});

maskCanvas.addEventListener('pointerup', (ev) => {
  if (state.canvasMode === 'brush') state.drawing = false;
  if (state.canvasMode === 'box' && state.boxStart) {
    const [x2, y2] = getNaturalXY(ev);
    const [x1, y1] = state.boxStart;
    state.boxStart = null;
    const bx = [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)];
    if (bx[2] - bx[0] > 8 && bx[3] - bx[1] > 8) {
      state.samBoxes.push(bx);
      maskCtx.strokeStyle = '#4c8dff';
      maskCtx.lineWidth = Math.max(3, Math.round(maskCanvas.width * 0.004));
      maskCtx.strokeRect(bx[0], bx[1], bx[2] - bx[0], bx[3] - bx[1]);
      addLog(`Added SAM 2.1 box [${bx.join(', ')}]`);
    }
  }
});

async function uploadBrushMaskBlob() {
  const out = document.createElement('canvas');
  out.width = maskCanvas.width;
  out.height = maskCanvas.height;
  const octx = out.getContext('2d');
  octx.fillStyle = '#000000';
  octx.fillRect(0, 0, out.width, out.height);
  octx.drawImage(maskCanvas, 0, 0);
  const blob = await new Promise((r) => out.toBlob(r, 'image/png'));
  const fd = new FormData();
  fd.append('file', blob, 'inpaint_mask.png');
  fd.append('kind', 'mask');
  fd.append('label', 'workspace_brush_mask');
  const up = await (await api('/api/assets/upload', { method: 'POST', body: fd })).json();
  return up.asset.id;
}

async function showImageAsset(assetId) {
  showTab('2d');
  const resp = await api(`/api/assets/${assetId}/download`);
  const blob = await resp.blob();
  imgEl.src = URL.createObjectURL(blob);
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

async function refreshJobs() {
  const data = await (await api('/api/visual/jobs?limit=8')).json();
  const list = el('jobList');
  list.innerHTML = '';
  for (const j of (data.jobs || [])) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const info = document.createElement('span');
    info.textContent = `${j.task_type} [${j.status}]`;
    row.appendChild(info);
    if (j.status === 'queued' || j.status === 'running' || j.status === 'assigned') {
      const cbtn = document.createElement('button');
      cbtn.className = 'danger';
      cbtn.textContent = 'Cancel';
      cbtn.onclick = async () => {
        await api(`/api/visual/jobs/${j.id}/cancel`, { method: 'POST' });
        addLog(`Requested cancel on ${j.id}`);
        refreshJobs();
      };
      row.appendChild(cbtn);
    }
    list.appendChild(row);
  }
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
      if (evt.startsWith('visual.job.')) refreshJobs().catch(() => {});
      if (evt === 'visual.job.completed') {
        refreshAssets().catch(() => {});
        const rs = msg.result_summary || {};
        const aid = msg.asset_id || rs.asset_id;
        if (rs.summary) el('vlmOut').textContent = rs.summary;
        if (rs.exports) renderExports(rs.exports);
        if (rs.bones) {
          el('rigBadge').textContent = rs.has_rigging ? `Rigged (${rs.bone_count} bones)` : 'No Armature';
          el('rigBadge').className = rs.has_rigging ? 'badge ok' : 'badge warn';
          el('boneList').textContent = (rs.bones || []).length
            ? rs.bones.map((b) => `${b.name}${b.parent ? ` <- ${b.parent}` : ''}`).join('\n')
            : (rs.message || 'Bones: none');
        }
        if (aid && ((msg.model_id || '').toLowerCase().includes('tripo') || (msg.model_id || '').toLowerCase().includes('blender-headless') || rs.exports)) {
          loadGlbAsset(aid);
        } else if (aid && rs.storage_uri && String(rs.storage_uri).toLowerCase().endsWith('.png')) {
          state.activeAssetId = aid;
          el('activeAssetLabel').textContent = `${aid.slice(0, 8)} (image)`;
          showImageAsset(aid);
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
    await refreshJobs();
    connectWs();
  } catch (e) {
    addLog(`Auth failed: ${e.message}`);
  }
};

el('orchBtn').onclick = async () => {
  const txt = el('orchInput').value.trim();
  if (!txt) return;
  try {
    const res = await (await api('/api/visual/orchestrate', {
      method: 'POST',
      body: JSON.stringify({
        request: txt,
        source_asset_id: state.activeMeshAssetId || state.activeAssetId,
        explode_factor: Number(el('explodeSlider').value) / 100 || 0.75,
      }),
    })).json();
    addLog(`Orchestrated -> ${res.plan.task_type} (${res.plan.provider_id})`);
    refreshJobs().catch(() => {});
  } catch (e) {
    addLog(`Orchestrate rejected: ${e.message}`);
  }
};

el('uploadInput').onchange = async (ev) => {
  const file = ev.target.files && ev.target.files[0];
  if (!file) return;
  try {
    const fd = new FormData();
    fd.append('file', file);
    const isMesh = /\.(glb|obj|stl)$/i.test(file.name);
    fd.append('kind', isMesh ? 'mesh' : 'image');
    fd.append('label', file.name);
    const res = await (await api('/api/assets/upload', { method: 'POST', body: fd })).json();
    state.activeAssetId = res.asset.id;
    el('activeAssetLabel').textContent = `${res.asset.id.slice(0, 8)} (${res.asset.kind})`;
    await refreshAssets();
    if (isMesh) await loadGlbAsset(res.asset.id);
    else await showImageAsset(res.asset.id);
    addLog(`Uploaded ${file.name} -> ${res.asset.id}`);
  } catch (e) {
    addLog(`Upload failed: ${e.message}`);
  }
};

el('genBtn').onclick = async () => {
  const res = await (await api('/api/visual/images/generate', {
    method: 'POST',
    body: JSON.stringify({ prompt: el('promptInput').value, style_intent: el('styleSelect').value }),
  })).json();
  addLog(`Queued SDXL job ${res.job.id}`);
};

el('denoiseSlider').oninput = () => {
  el('denoiseVal').textContent = (Number(el('denoiseSlider').value) / 100).toFixed(2);
};

el('editImgBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/images/edit', {
    method: 'POST',
    body: JSON.stringify({
      source_asset_id: state.activeAssetId,
      prompt: el('promptInput').value || 'refined lighting and texture',
      style_intent: el('styleSelect').value,
      denoise: Number(el('denoiseSlider').value) / 100,
    }),
  })).json();
  addLog(`Queued img2img job ${res.job.id}`);
};

el('removeBgBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/images/remove-bg', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: state.activeAssetId }),
  })).json();
  addLog(`Queued bg_remove job ${res.job.id}`);
};

el('upscaleBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  const res = await (await api('/api/visual/images/upscale', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: state.activeAssetId }),
  })).json();
  addLog(`Queued RealESRGAN 4x upscale job ${res.job.id}`);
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
  addLog(`Queued SAM 2.1 auto job ${res.job.id}`);
};

el('promptSegmentBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  if (!state.samPoints.length && !state.samBoxes.length) {
    return addLog('Draw at least one SAM Point or Box on the 2D canvas first.');
  }
  const res = await (await api('/api/visual/segment', {
    method: 'POST',
    body: JSON.stringify({
      source_asset_id: state.activeAssetId,
      points: state.samPoints,
      boxes: state.samBoxes,
      auto_everything: false,
    }),
  })).json();
  addLog(`Queued prompted SAM 2.1 job ${res.job.id}`);
};

el('inpaintBtn').onclick = async () => {
  if (!state.activeAssetId) return addLog('Select an image asset first.');
  if (!state.hasBrushMask) return addLog('Paint an inpaint mask on the 2D canvas first.');
  const maskId = await uploadBrushMaskBlob();
  const res = await (await api('/api/visual/images/inpaint', {
    method: 'POST',
    body: JSON.stringify({
      source_asset_id: state.activeAssetId,
      mask_asset_id: maskId,
      prompt: el('promptInput').value || 'clean seamless infill',
      denoise: Number(el('denoiseSlider').value) / 100,
    }),
  })).json();
  addLog(`Queued inpaint job ${res.job.id} (mask=${maskId.slice(0, 8)})`);
};

el('modeViewBtn').onclick = () => setCanvasMode('view');
el('modeBrushBtn').onclick = () => setCanvasMode('brush');
el('modePointBtn').onclick = () => setCanvasMode('point');
el('modeBoxBtn').onclick = () => setCanvasMode('box');
el('clearMaskBtn').onclick = () => syncMaskCanvasSize();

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

el('explodeSlider').oninput = () => applyExplodePreview(Number(el('explodeSlider').value) / 100);

el('exportExplodeBtn').onclick = async () => {
  const aid = state.activeMeshAssetId || state.activeAssetId;
  if (!aid) return addLog('Select a 3D mesh asset first.');
  const factor = Math.max(0.25, Number(el('explodeSlider').value) / 100);
  const res = await (await api('/api/visual/3d/explode', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: aid, explode_factor: factor, export_formats: ['glb', 'obj', 'stl'] }),
  })).json();
  addLog(`Queued Blender exploded view job ${res.job.id} (factor=${factor.toFixed(2)})`);
};

el('rigInspectBtn').onclick = async () => {
  const aid = state.activeMeshAssetId || state.activeAssetId;
  if (!aid) return addLog('Select a 3D mesh asset first.');
  const res = await (await api('/api/visual/3d/rig-inspect', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: aid, mode: 'inspect' }),
  })).json();
  addLog(`Queued Rigify/armature inspection job ${res.job.id}`);
};

el('testAutoRigBtn').onclick = async () => {
  const aid = state.activeMeshAssetId || state.activeAssetId;
  if (!aid) return addLog('Select a 3D mesh asset first.');
  const res = await (await api('/api/visual/3d/rig-inspect', {
    method: 'POST',
    body: JSON.stringify({ source_asset_id: aid, mode: 'auto_rig_static' }),
  })).json();
  addLog(`Queued static-scan auto-rig honesty check ${res.job.id}`);
};

el('refreshAssetsBtn').onclick = () => refreshAssets().catch((e) => addLog(e.message));
el('refreshJobsBtn').onclick = () => refreshJobs().catch((e) => addLog(e.message));
el('tab3dBtn').onclick = () => showTab('3d');
el('tab2dBtn').onclick = () => showTab('2d');
el('wireframeBtn').onclick = () => {
  state.wireframe = !state.wireframe;
  if (loadedRoot) loadedRoot.traverse((c) => { if (c.isMesh && c.material) c.material.wireframe = state.wireframe; });
};
el('autorotateBtn').onclick = () => { state.autoRotate = !state.autoRotate; };
el('toggleSkeletonBtn').onclick = () => {
  state.showBones = !state.showBones;
  if (state.skeletonHelper) state.skeletonHelper.visible = state.showBones;
};
el('resetCamBtn').onclick = () => { if (loadedRoot) fitCameraToObject(loadedRoot); };

if (state.token) {
  el('authStatus').textContent = 'Token saved';
  refreshHealthAndNodes().then(refreshAssets).then(refreshJobs).then(connectWs).catch(() => {
    el('authStatus').textContent = 'Token expired — re-enter PIN';
  });
}