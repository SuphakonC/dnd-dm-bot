/* ============================================================================
 * Aethel-Varn Genshin-Style 3D Crystal Dice Engine & Discord Live SSE Bridge
 * Pure zero-CDN 3D polyhedra (d4, d6, d8, d10, d12, d20, d100), WebAudio chimes,
 * golden celestial astrolabe magic circle, per-player elemental crystal colors,
 * and real-time sync with Discord /roll via local SSE + BroadcastChannel.
 * ============================================================================ */
(function () {
  'use strict';

  const THEMES = {
    solar:    { name: '☀️ ทองสุริยัน',    core: [234, 179, 8],   deep: [113, 63, 18],   edge: '#fef08a', glow: '#facc15', text: '#fffbeb' },
    amethyst: { name: '🔮 ม่วงอเมทิสต์',  core: [168, 85, 247],  deep: [59, 7, 100],    edge: '#f3e8ff', glow: '#c084fc', text: '#faf5ff' },
    cryo:     { name: '❄️ ฟ้าคริสตัล',    core: [56, 189, 248],  deep: [12, 74, 110],   edge: '#e0f2fe', glow: '#7dd3fc', text: '#f0f9ff' },
    amber:    { name: '✨ บุษราคัม',      core: [245, 158, 11],  deep: [120, 53, 15],   edge: '#fde68a', glow: '#fbbf24', text: '#fffbeb' },
    anemo:    { name: '🍃 เขียวมรกต',     core: [52, 211, 153],  deep: [6, 78, 59],     edge: '#d1fae5', glow: '#6ee7b7', text: '#ecfdf5' },
    pyro:     { name: '🔥 แดงทับทิม',     core: [239, 68, 68],   deep: [127, 29, 29],   edge: '#fecaca', glow: '#f87171', text: '#fef2f2' },
    rose:     { name: '🌸 โรสควอตซ์',     core: [244, 114, 182], deep: [131, 24, 67],   edge: '#fce7f3', glow: '#f9a8d4', text: '#fdf2f8' },
    obsidian: { name: '🐉 ทองรัตติกาล',   core: [71, 85, 105],   deep: [15, 23, 42],    edge: '#fde047', glow: '#eab308', text: '#fef9c3' },
  };

  // ==================== 3D MATH & POLYHEDRA BUILDERS ====================
  const vSub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const vCross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const vDot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const vNorm = v => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; };

  function orientMeshFrontFace(verts, faces) {
    // Ensure every face winds outward, then rotate whole mesh so face[0] normal points to (0, 0, +1)
    const fixedFaces = faces.map(f => {
      const c = [0, 0, 0];
      f.forEach(i => { c[0] += verts[i][0]; c[1] += verts[i][1]; c[2] += verts[i][2]; });
      const n = vCross(vSub(verts[f[1]], verts[f[0]]), vSub(verts[f[2]], verts[f[0]]));
      return vDot(n, c) < 0 ? [...f].reverse() : f;
    });
    const f0 = fixedFaces[0];
    const n0 = vNorm(vCross(vSub(verts[f0[1]], verts[f0[0]]), vSub(verts[f0[2]], verts[f0[0]])));
    // Rotate n0 -> (0, 0, 1) via yaw around Y then pitch around X
    const yaw = -Math.atan2(n0[0], n0[2]);
    const cy = Math.cos(yaw), sy = Math.sin(yaw);
    const n1 = [n0[0] * cy + n0[2] * sy, n0[1], -n0[0] * sy + n0[2] * cy];
    const pitch = Math.atan2(n1[1], n1[2]);
    const cp = Math.cos(pitch), sp = Math.sin(pitch);

    const rotVerts = verts.map(p => {
      const x1 = p[0] * cy + p[2] * sy;
      const y1 = p[1];
      const z1 = -p[0] * sy + p[2] * cy;
      return [x1, y1 * cp - z1 * sp, y1 * sp + z1 * cp];
    });
    // Normalize radius to 1.0
    const maxR = Math.max(...rotVerts.map(v => Math.hypot(v[0], v[1], v[2]))) || 1;
    const normVerts = rotVerts.map(v => [v[0] / maxR, v[1] / maxR, v[2] / maxR]);
    return { verts: normVerts, faces: fixedFaces };
  }

  function buildPolyhedron(sides) {
    const phi = (1 + Math.sqrt(5)) / 2;
    if (sides === 4) {
      const verts = [[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]];
      const faces = [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]];
      return orientMeshFrontFace(verts, faces);
    }
    if (sides === 6) {
      const verts = [[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1],[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1]];
      const faces = [[0,1,2,3],[5,4,7,6],[1,5,6,2],[4,0,3,7],[3,2,6,7],[4,5,1,0]];
      return orientMeshFrontFace(verts, faces);
    }
    if (sides === 8) {
      const verts = [[0,1.15,0],[0,-1.15,0],[1,0,0],[-1,0,0],[0,0,1],[0,0,-1]];
      const faces = [[0,4,2],[0,2,5],[0,5,3],[0,3,4],[1,2,4],[1,5,2],[1,3,5],[1,4,3]];
      return orientMeshFrontFace(verts, faces);
    }
    if (sides === 10) {
      // Pentagonal trapezohedron (10 kite faces)
      const verts = [[0, 1.08, 0], [0, -1.08, 0]];
      const r = 0.96, h = 0.14;
      for (let i = 0; i < 10; i++) {
        const a = (i * Math.PI) / 5;
        verts.push([Math.cos(a) * r, (i % 2 === 0 ? h : -h), Math.sin(a) * r]);
      }
      const faces = [];
      for (let i = 0; i < 5; i++) {
        const a = 2 + (i * 2) % 10;
        const b = 2 + (i * 2 + 1) % 10;
        const c = 2 + (i * 2 + 2) % 10;
        const d = 2 + (i * 2 + 3) % 10;
        faces.push([0, c, b, a]);
        faces.push([1, b, c, d]);
      }
      return orientMeshFrontFace(verts, faces);
    }
    if (sides === 12) {
      // Dodecahedron (dual of icosahedron — 12 crisp pentagons)
      const ico = buildPolyhedron(20);
      const verts = ico.faces.map(f => {
        const c = [0, 0, 0];
        f.forEach(i => { c[0] += ico.verts[i][0]; c[1] += ico.verts[i][1]; c[2] += ico.verts[i][2]; });
        return vNorm(c);
      });
      // For each icosahedron vertex, find its 5 incident faces and sort cyclically
      const faces = ico.verts.map((iv, vi) => {
        const inc = [];
        ico.faces.forEach((f, fi) => { if (f.includes(vi)) inc.push(fi); });
        const n = vNorm(iv);
        const ref = Math.abs(n[0]) < 0.8 ? [1, 0, 0] : [0, 1, 0];
        const u = vNorm(vCross(n, ref));
        const w = vCross(n, u);
        inc.sort((a, b) => {
          const pa = verts[a], pb = verts[b];
          return Math.atan2(vDot(pa, w), vDot(pa, u)) - Math.atan2(vDot(pb, w), vDot(pb, u));
        });
        return inc;
      });
      return orientMeshFrontFace(verts, faces);
    }
    // Default: Icosahedron (d20 — 20 equilateral triangular crystal faces)
    const verts = [
      [-1, phi, 0], [1, phi, 0], [-1, -phi, 0], [1, -phi, 0],
      [0, -1, phi], [0, 1, phi], [0, -1, -phi], [0, 1, -phi],
      [phi, 0, -1], [phi, 0, 1], [-phi, 0, -1], [-phi, 0, 1],
    ];
    const faces = [
      [0,11,5],[0,5,1],[0,1,7],[0,7,10],[0,10,11],
      [1,5,9],[5,11,4],[11,10,2],[10,7,6],[7,1,8],
      [3,9,4],[3,4,2],[3,2,6],[3,6,8],[3,8,9],
      [4,9,5],[2,4,11],[6,2,10],[8,6,7],[9,8,1],
    ];
    return orientMeshFrontFace(verts, faces);
  }

  const MESH_CACHE = {};
  function getMesh(sides) {
    const key = [4, 6, 8, 10, 12, 20].includes(sides) ? sides : 20;
    if (!MESH_CACHE[key]) MESH_CACHE[key] = buildPolyhedron(key);
    return MESH_CACHE[key];
  }

  function rotPoint(p, rx, ry, rz) {
    let [x, y, z] = p;
    const cx = Math.cos(rx), sx = Math.sin(rx);
    let y1 = y * cx - z * sx, z1 = y * sx + z * cx;
    y = y1; z = z1;
    const cy = Math.cos(ry), sy = Math.sin(ry);
    let x1 = x * cy + z * sy; z1 = -x * sy + z * cy;
    x = x1; z = z1;
    const cz = Math.cos(rz), sz = Math.sin(rz);
    x1 = x * cz - y * sz; y1 = x * sz + y * cz;
    return [x1, y1, z];
  }

  // ==================== PROCEDURAL WEBAUDIO GENSHIN CHIMES ====================
  let audioCtx = null;
  let muted = false;
  try { muted = localStorage.getItem('aethel_varn_dice_muted') === '1'; } catch (_) {}

  function ensureAudio() {
    if (muted) return null;
    if (!audioCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) audioCtx = new AC();
    }
    if (audioCtx && audioCtx.state === 'suspended') {
      try { audioCtx.resume(); } catch (_) {}
    }
    return audioCtx;
  }

  function playCrystalTick(pitch = 1.0, vol = 0.06) {
    const ctx = ensureAudio();
    if (!ctx) return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'triangle';
    osc.frequency.setValueAtTime(520 * pitch + Math.random() * 260, now);
    osc.frequency.exponentialRampToValueAtTime(220 * pitch, now + 0.055);
    gain.gain.setValueAtTime(vol, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.065);
    osc.connect(gain); gain.connect(ctx.destination);
    osc.start(now); osc.stop(now + 0.07);
  }

  function playGenshinChord(kind = 'normal') {
    const ctx = ensureAudio();
    if (!ctx) return;
    const now = ctx.currentTime;
    // Celestial pentatonic harp arpeggio (D5, F#5, A5, D6) — Crit adds sparkling F#6+A6!
    const notes = kind === 'crit'
      ? [587.33, 739.99, 880.0, 1174.66, 1479.98, 1760.0]
      : kind === 'fumble'
        ? [293.66, 277.18, 220.0, 164.81]
        : [587.33, 739.99, 880.0, 1174.66];
    notes.forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = kind === 'fumble' ? 'sawtooth' : 'sine';
      const t0 = now + i * (kind === 'fumble' ? 0.07 : 0.045);
      osc.frequency.setValueAtTime(freq, t0);
      gain.gain.setValueAtTime(0.001, t0);
      gain.gain.linearRampToValueAtTime(kind === 'crit' ? 0.095 : 0.065, t0 + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0008, t0 + (kind === 'crit' ? 1.15 : 0.72));
      osc.connect(gain); gain.connect(ctx.destination);
      osc.start(t0); osc.stop(t0 + 1.2);
    });
  }

  // ==================== OVERLAY DOM & ANIMATION CONTROLLER ====================
  let overlayEl, canvasEl, ctx2d, headerBadgeEl, reasonEl, resultBoxEl, muteBtnEl;
  let activeAnim = null;
  const rollQueue = [];
  const seenRollIds = new Set();
  let hideTimer = null;

  function ensureOverlay() {
    if (overlayEl) return;
    const style = document.createElement('style');
    style.textContent = `
      .g3d-overlay {
        position: fixed; inset: 0; z-index: 9999;
        display: flex; flex-direction: column; align-items: center; justify-content: center;
        background: radial-gradient(circle at 50% 48%, rgba(18, 22, 38, 0.82), rgba(7, 9, 15, 0.90));
        backdrop-filter: blur(5px);
        opacity: 0; pointer-events: none; transition: opacity .22s ease;
        user-select: none;
      }
      .g3d-overlay.open { opacity: 1; pointer-events: auto; }
      .g3d-top {
        position: absolute; top: 24px; left: 50%; transform: translateX(-50%);
        display: flex; flex-direction: column; align-items: center; gap: 6px;
        text-align: center; pointer-events: none; z-index: 3; width: 92%;
      }
      .g3d-roller-pill {
        display: inline-flex; align-items: center; gap: 8px;
        padding: 6px 18px; border-radius: 999px;
        background: rgba(15, 19, 31, 0.92); border: 1.5px solid #eab308;
        color: #f8fafc; font-weight: 800; font-size: 16px;
        box-shadow: 0 4px 20px rgba(0, 0, 0, 0.6), 0 0 18px rgba(234, 179, 8, 0.35);
      }
      .g3d-reason {
        color: #cbd5e1; font-size: 13px; font-weight: 600;
        text-shadow: 0 2px 8px rgba(0,0,0,.9);
      }
      .g3d-canvas {
        width: min(94vw, 960px); height: min(62vh, 460px);
        display: block; z-index: 2;
      }
      .g3d-result {
        position: absolute; bottom: 30px; left: 50%; transform: translateX(-50%) scale(0.92);
        display: flex; flex-direction: column; align-items: center; gap: 4px;
        padding: 10px 28px; border-radius: 16px;
        background: linear-gradient(135deg, rgba(20, 25, 42, 0.94), rgba(11, 14, 24, 0.96));
        border: 1.5px solid #eab308;
        box-shadow: 0 10px 32px rgba(0,0,0,0.7), 0 0 28px rgba(234,179,8,0.28);
        opacity: 0; transition: opacity .26s ease, transform .28s cubic-bezier(.22, 1.3, .36, 1);
        z-index: 3; text-align: center;
      }
      .g3d-result.show { opacity: 1; transform: translateX(-50%) scale(1); }
      .g3d-total {
        font-size: 38px; font-weight: 900; line-height: 1.05; letter-spacing: -0.02em;
        background: linear-gradient(180deg, #ffffff 10%, #fde047 90%);
        -webkit-background-clip: text; -webkit-text-fill-color: transparent;
        filter: drop-shadow(0 2px 10px rgba(250, 204, 21, 0.55));
      }
      .g3d-total.crit {
        background: linear-gradient(180deg, #fffbeb 0%, #facc15 55%, #f97316 100%);
        -webkit-background-clip: text; -webkit-text-fill-color: transparent;
      }
      .g3d-total.fumble {
        background: linear-gradient(180deg, #fecaca 0%, #ef4444 90%);
        -webkit-background-clip: text; -webkit-text-fill-color: transparent;
      }
      .g3d-breakdown { font-size: 13px; color: #cbd5e1; font-weight: 600; }
      .g3d-controls {
        position: absolute; top: 18px; right: 18px; z-index: 4;
        display: flex; gap: 6px;
      }
      .g3d-controls button {
        background: rgba(15, 19, 31, 0.85); color: #e2e8f0;
        border: 1px solid rgba(255,255,255,0.2); border-radius: 999px;
        padding: 5px 11px; font-size: 12px; cursor: pointer;
      }
      .g3d-controls button:hover { border-color: #eab308; }
      .g3d-hint {
        position: absolute; bottom: 8px; left: 50%; transform: translateX(-50%);
        font-size: 11px; color: rgba(203, 213, 225, 0.6); z-index: 3; pointer-events: none;
      }
    `;
    document.head.appendChild(style);

    overlayEl = document.createElement('div');
    overlayEl.id = 'genshin-dice-overlay';
    overlayEl.className = 'g3d-overlay';
    overlayEl.innerHTML = `
      <div class="g3d-controls">
        <button id="g3d-mute-btn" type="button"></button>
        <button id="g3d-close-btn" type="button">✕ ปิด</button>
      </div>
      <div class="g3d-top">
        <div id="g3d-roller" class="g3d-roller-pill"></div>
        <div id="g3d-reason" class="g3d-reason"></div>
      </div>
      <canvas id="g3d-canvas" class="g3d-canvas" width="960" height="460"></canvas>
      <div id="g3d-result" class="g3d-result"></div>
      <div class="g3d-hint">คลิกที่ว่างหรือกด Esc เพื่อปิดทันที</div>
    `;
    document.body.appendChild(overlayEl);

    canvasEl = document.getElementById('g3d-canvas');
    ctx2d = canvasEl.getContext('2d');
    headerBadgeEl = document.getElementById('g3d-roller');
    reasonEl = document.getElementById('g3d-reason');
    resultBoxEl = document.getElementById('g3d-result');
    muteBtnEl = document.getElementById('g3d-mute-btn');

    const syncMuteLabel = () => { muteBtnEl.textContent = muted ? '🔇 ปิดเสียง' : '🔊 เสียงคริสตัล'; };
    syncMuteLabel();
    muteBtnEl.onclick = e => {
      e.stopPropagation();
      muted = !muted;
      try { localStorage.setItem('aethel_varn_dice_muted', muted ? '1' : '0'); } catch (_) {}
      syncMuteLabel();
    };
    document.getElementById('g3d-close-btn').onclick = e => { e.stopPropagation(); closeOverlayNow(); };
    overlayEl.onclick = () => closeOverlayNow();
    window.addEventListener('keydown', e => {
      if (e.key === 'Escape' && overlayEl.classList.contains('open')) closeOverlayNow();
    });
  }

  function closeOverlayNow() {
    if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
    if (activeAnim) { cancelAnimationFrame(activeAnim); activeAnim = null; }
    if (overlayEl) overlayEl.classList.remove('open');
    if (rollQueue.length > 0) {
      setTimeout(() => playNextInQueue(), 120);
    }
  }

  // ==================== GENSHIN CELESTIAL MAGIC CIRCLE ====================
  function drawMagicCircle(ctx, cx, cy, R, rot, theme, alpha) {
    ctx.save();
    ctx.translate(cx, cy);
    ctx.globalAlpha = alpha;

    // Soft radial aura
    const grad = ctx.createRadialGradient(0, 0, R * 0.1, 0, 0, R * 1.15);
    grad.addColorStop(0, `rgba(${theme.core.join(',')}, 0.28)`);
    grad.addColorStop(0.55, `rgba(${theme.core.join(',')}, 0.08)`);
    grad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = grad;
    ctx.beginPath(); ctx.arc(0, 0, R * 1.15, 0, Math.PI * 2); ctx.fill();

    // Outer double celestial rings
    ctx.rotate(rot);
    ctx.strokeStyle = theme.edge;
    ctx.lineWidth = 1.6;
    ctx.beginPath(); ctx.arc(0, 0, R, 0, Math.PI * 2); ctx.stroke();
    ctx.lineWidth = 0.9;
    ctx.setLineDash([7, 6]);
    ctx.beginPath(); ctx.arc(0, 0, R * 0.91, 0, Math.PI * 2); ctx.stroke();
    ctx.setLineDash([]);

    // 8-pointed Genshin celestial star geometry
    ctx.strokeStyle = theme.glow;
    ctx.lineWidth = 1.2;
    for (let s = 0; s < 2; s++) {
      ctx.save();
      ctx.rotate((s * Math.PI) / 4);
      const q = R * 0.64;
      ctx.strokeRect(-q, -q, q * 2, q * 2);
      ctx.restore();
    }

    // Orbiting diamond runes around ring
    ctx.fillStyle = theme.edge;
    for (let i = 0; i < 12; i++) {
      const a = (i * Math.PI * 2) / 12;
      const rx = Math.cos(a) * R * 0.955;
      const ry = Math.sin(a) * R * 0.955;
      ctx.save();
      ctx.translate(rx, ry);
      ctx.rotate(a);
      ctx.beginPath();
      ctx.moveTo(4.5, 0); ctx.lineTo(0, 2.5); ctx.lineTo(-4.5, 0); ctx.lineTo(0, -2.5);
      ctx.closePath(); ctx.fill();
      ctx.restore();
    }

    // Inner counter-rotating astrolabe circle
    ctx.rotate(-rot * 2.2);
    ctx.strokeStyle = theme.edge;
    ctx.lineWidth = 1.1;
    ctx.beginPath(); ctx.arc(0, 0, R * 0.48, 0, Math.PI * 2); ctx.stroke();
    ctx.restore();
  }

  // ==================== 3D CRYSTAL DIE RENDERER ====================
  function drawCrystalDie(ctx, dieObj, theme, lightDir) {
    const mesh = getMesh(dieObj.sides);
    const { cx, cy, scale, rx, ry, rz, valueLabel, kept, sides, settledGlow } = dieObj;

    // Ground soft shadow under floating/bouncing die
    ctx.save();
    const shAlpha = Math.max(0.12, 0.48 - dieObj.lift * 0.0022);
    const shRad = scale * (0.85 - Math.min(0.35, dieObj.lift * 0.0018));
    const shGrad = ctx.createRadialGradient(cx, dieObj.groundY + 14, 2, cx, dieObj.groundY + 14, shRad);
    shGrad.addColorStop(0, `rgba(0,0,0,${shAlpha})`);
    shGrad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = shGrad;
    ctx.beginPath();
    ctx.ellipse(cx, dieObj.groundY + 14, shRad, shRad * 0.34, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    const rVerts = mesh.verts.map(v => rotPoint(v, rx, ry, rz));
    const proj = rVerts.map(v => {
      const fov = 3.8;
      const persp = fov / (fov - v[2] * 0.72);
      return [cx + v[0] * scale * persp, cy - v[1] * scale * persp, v[2]];
    });

    // Sort faces painter-style (back to front)
    const faceItems = mesh.faces.map((f, fi) => {
      const p0 = rVerts[f[0]], p1 = rVerts[f[1]], p2 = rVerts[f[2]];
      const normal = vNorm(vCross(vSub(p1, p0), vSub(p2, p0)));
      const avgZ = f.reduce((s, idx) => s + rVerts[idx][2], 0) / f.length;
      return { f, fi, normal, avgZ };
    });
    faceItems.sort((a, b) => a.avgZ - b.avgZ);

    ctx.save();
    if (!kept && settledGlow > 0.35) ctx.globalAlpha = 0.42;

    // Outer crystal glow behind die
    if (settledGlow > 0.05 && kept) {
      const aura = ctx.createRadialGradient(cx, cy, scale * 0.3, cx, cy, scale * 1.45);
      aura.addColorStop(0, `rgba(${theme.core.join(',')}, ${0.42 * settledGlow})`);
      aura.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = aura;
      ctx.beginPath(); ctx.arc(cx, cy, scale * 1.45, 0, Math.PI * 2); ctx.fill();
    }

    // Draw crystal faces with Phong shading + metallic gold bevel edges
    faceItems.forEach(({ f, fi, normal }) => {
      if (normal[2] < -0.18) return; // Cull deep back faces (keep slight translucent rim)
      const frontFacing = normal[2] >= 0;
      const diff = Math.max(0, vDot(normal, lightDir));
      const spec = Math.pow(Math.max(0, vDot(normal, vNorm([0.25, 0.45, 1.0]))), 14);
      const tShade = 0.25 + diff * 0.75;
      const r = Math.min(255, Math.round(theme.deep[0] * (1 - tShade) + theme.core[0] * tShade + spec * 175));
      const g = Math.min(255, Math.round(theme.deep[1] * (1 - tShade) + theme.core[1] * tShade + spec * 175));
      const b = Math.min(255, Math.round(theme.deep[2] * (1 - tShade) + theme.core[2] * tShade + spec * 175));

      ctx.beginPath();
      f.forEach((vi, idx) => {
        const pt = proj[vi];
        if (idx === 0) ctx.moveTo(pt[0], pt[1]);
        else ctx.lineTo(pt[0], pt[1]);
      });
      ctx.closePath();

      ctx.fillStyle = `rgba(${r},${g},${b},${frontFacing ? 0.90 : 0.28})`;
      ctx.fill();
      ctx.strokeStyle = frontFacing ? theme.edge : `rgba(${theme.core.join(',')},0.35)`;
      ctx.lineWidth = frontFacing ? (fi === 0 ? 2.4 : 1.55) : 0.8;
      ctx.lineJoin = 'round';
      ctx.stroke();

      // Draw crisp face number on front-facing facets!
      if (frontFacing && normal[2] > 0.46) {
        const fcx = f.reduce((s, vi) => s + proj[vi][0], 0) / f.length;
        const fcy = f.reduce((s, vi) => s + proj[vi][1], 0) / f.length;
        const numText = fi === 0 ? String(valueLabel) : String(((fi * 7 + sides) % sides) + 1);
        const fontSize = Math.round(scale * (fi === 0 ? (String(valueLabel).length >= 2 ? 0.48 : 0.56) : 0.28));
        ctx.save();
        ctx.translate(fcx, fcy);
        ctx.font = `900 ${fontSize}px 'Segoe UI', system-ui, sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillStyle = fi === 0 ? theme.text : 'rgba(255,255,255,0.45)';
        if (fi === 0) {
          ctx.lineWidth = Math.max(3, Math.round(scale * 0.06));
          ctx.strokeStyle = 'rgba(10, 12, 20, 0.78)';
          ctx.lineJoin = 'round';
          ctx.strokeText(numText, 0, 1);
          ctx.shadowColor = theme.glow;
          ctx.shadowBlur = 10;
        }
        ctx.fillText(numText, 0, 1);
        ctx.restore();
      }
    });

    // Die type tiny tag below (e.g. "d20" or "ตัดทิ้ง")
    if (settledGlow > 0.5) {
      ctx.font = `700 12px 'Segoe UI', system-ui, sans-serif`;
      ctx.textAlign = 'center';
      ctx.fillStyle = kept ? theme.edge : '#94a3b8';
      const tag = kept ? `d${sides}` : `d${sides} (ตัดทิ้ง)`;
      ctx.fillText(tag, cx, dieObj.groundY + scale + 18);
    }
    ctx.restore();
  }

  // ==================== MAIN PLAY ANIMATION ====================
  function playEventNow(event) {
    ensureOverlay();
    if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
    if (activeAnim) { cancelAnimationFrame(activeAnim); activeAnim = null; }

    const theme = THEMES[event.color_theme] || THEMES.solar;
    const rawDice = (event.dice && event.dice.length) ? event.dice : [{ sides: 20, value: event.total || 10, kept: true, sign: 1 }];

    // Expand d100 into two paired 3D d10 crystal dice (tens + ones)!
    const visualDice = [];
    rawDice.forEach(d => {
      if (d.sides === 100) {
        const val = Math.max(1, Math.min(100, Number(d.value) || 100));
        const tens = val === 100 ? '00' : String(Math.floor(val / 10) * 10).padStart(2, '0');
        const ones = String(val % 10);
        visualDice.push({ sides: 10, valueLabel: tens, kept: d.kept !== false });
        visualDice.push({ sides: 10, valueLabel: ones, kept: d.kept !== false });
      } else {
        visualDice.push({ sides: d.sides || 20, valueLabel: String(d.value), kept: d.kept !== false });
      }
    });

    // Header & theme accents
    const srcIcon = event.source === 'discord' ? '💬 Discord' : '🎲 VTT';
    const classTxt = event.char_class ? ` (${event.char_class})` : '';
    headerBadgeEl.style.borderColor = theme.glow;
    headerBadgeEl.style.boxShadow = `0 4px 20px rgba(0,0,0,0.6), 0 0 20px rgba(${theme.core.join(',')},0.45)`;
    headerBadgeEl.innerHTML = `<span>${event.roller_name || 'นักผจญภัย'}${classTxt}</span> <span style="opacity:.6">•</span> <span style="color:${theme.edge}">${theme.name}</span> <span style="font-size:11px;opacity:.75;padding:1px 7px;border-radius:999px;background:rgba(255,255,255,.1)">${srcIcon}</span>`;
    reasonEl.textContent = event.reason ? `“${event.reason}” — สูตร ${event.expression}` : `สูตรทอย: ${event.expression}`;

    // Build Result Plaque (revealed when dice land)
    resultBoxEl.classList.remove('show');
    resultBoxEl.style.borderColor = event.is_crit ? '#facc15' : (event.is_fumble ? '#ef4444' : theme.glow);
    const totalClass = event.is_crit ? 'g3d-total crit' : (event.is_fumble ? 'g3d-total fumble' : 'g3d-total');
    const critTag = event.is_crit ? '🌟 CRITICAL HIT! NAT 20!' : (event.is_fumble ? '💀 CRITICAL FAIL! NAT 1!' : '');
    const facesStr = rawDice.map(d => d.kept === false ? `<s>${d.value}</s>` : `<strong>${d.value}</strong>`).join(', ');
    const modStr = event.modifier ? (event.modifier > 0 ? ` + ${event.modifier}` : ` - ${Math.abs(event.modifier)}`) : '';
    const extraNote = (event.total_dice_count && event.total_dice_count > rawDice.length) ? ` (แสดง ${rawDice.length}/${event.total_dice_count} ลูก)` : '';
    resultBoxEl.innerHTML = `
      ${critTag ? `<div style="font-size:13px;font-weight:900;color:${event.is_crit?'#fde047':'#fca5a5'};letter-spacing:.04em">${critTag}</div>` : ''}
      <div class="${totalClass}">${event.total}</div>
      <div class="g3d-breakdown">${event.expression} → [${facesStr}]${modStr}${extraNote}</div>
    `;

    overlayEl.classList.add('open');

    // Layout dice cleanly across canvas
    const W = canvasEl.width, H = canvasEl.height;
    const count = visualDice.length;
    const baseScale = count <= 2 ? 78 : count <= 4 ? 64 : count <= 6 ? 54 : 46;
    const spacing = Math.min(baseScale * 2.55, (W - 140) / Math.max(1, count));
    const startX = W / 2 - ((count - 1) * spacing) / 2;
    const groundY = H * 0.56;

    const diceObjs = visualDice.map((d, i) => ({
      sides: d.sides,
      valueLabel: d.valueLabel,
      kept: d.kept,
      targetX: startX + i * spacing,
      startX: W / 2 + (i - (count - 1) / 2) * 45 + (Math.random() - 0.5) * 80,
      cx: 0, cy: 0, groundY, lift: 0, scale: baseScale,
      // Initial spin angles (multiples of 2*PI so easing to 0 lands upright on face #0!)
      initRx: (Math.floor(Math.random() * 2) + 2) * Math.PI * 2 * (Math.random() < 0.5 ? 1 : -1),
      initRy: (Math.floor(Math.random() * 2) + 2) * Math.PI * 2 * (Math.random() < 0.5 ? 1 : -1),
      initRz: (Math.floor(Math.random() * 2) + 1) * Math.PI * 2 * (Math.random() < 0.5 ? 1 : -1),
      rx: 0, ry: 0, rz: 0,
      delay: i * 0.045,
      settledGlow: 0,
      bounced1: false, bounced2: false, landed: false,
    }));

    // Starlight particles & shockwave rings
    const particles = [];
    const rings = [];
    const spawnBurst = (x, y, burstCount, big, rad = 54) => {
      rings.push({ x, y, r: rad * 0.65, maxR: big ? 185 : 120, alpha: 0.95 });
      for (let i = 0; i < burstCount; i++) {
        const a = Math.random() * Math.PI * 2;
        const startR = rad * (0.78 + Math.random() * 0.28);
        const sp = (big ? 2.6 : 1.6) + Math.random() * (big ? 4.4 : 2.8);
        particles.push({
          x: x + Math.cos(a) * startR,
          y: y + Math.sin(a) * startR,
          vx: Math.cos(a) * sp, vy: Math.sin(a) * sp - 0.9,
          size: (big ? 3.5 : 2.2) + Math.random() * 3.4,
          life: 1.0, decay: 0.014 + Math.random() * 0.016,
          gold: Math.random() < 0.55,
        });
      }
    };

    const lightDir = vNorm([0.35, 0.55, 0.95]);
    const tStart = performance.now();
    const ROLL_DUR = 1350; // ms
    let resultShown = false;

    const frame = now => {
      const elapsed = now - tStart;
      ctx2d.clearRect(0, 0, W, H);

      // Slowly spinning Genshin celestial magic circle in background
      drawMagicCircle(ctx2d, W / 2, groundY - 12, Math.min(W, H) * 0.44, elapsed * 0.00045, theme, 0.72);

      // Update & draw each 3D crystal die
      let allLanded = true;
      diceObjs.forEach((d, idx) => {
        const localT = Math.max(0, Math.min(1, (elapsed - d.delay * 1000) / ROLL_DUR));
        if (localT < 1) allLanded = false;

        // Horizontal ease-out travel
        const easeOut = 1 - Math.pow(1 - localT, 3);
        d.cx = d.startX + (d.targetX - d.startX) * easeOut;

        // Parabolic 2-bounce arc onto celestial tray
        let lift = 0;
        if (localT < 0.48) {
          const u = localT / 0.48;
          lift = (1 - u * u) * 195;
        } else if (localT < 0.76) {
          if (!d.bounced1) { d.bounced1 = true; playCrystalTick(1.15 - idx * 0.05, 0.07); }
          const u = (localT - 0.48) / 0.28;
          lift = Math.sin(u * Math.PI) * 68;
        } else if (localT < 0.92) {
          if (!d.bounced2) { d.bounced2 = true; playCrystalTick(1.35 - idx * 0.04, 0.045); }
          const u = (localT - 0.76) / 0.16;
          lift = Math.sin(u * Math.PI) * 18;
        } else {
          if (!d.landed) {
            d.landed = true;
            spawnBurst(d.targetX, groundY, event.is_crit ? 34 : 18, event.is_crit, d.scale);
          }
          // Gentle celestial levitation hover after landing!
          lift = Math.sin((elapsed - ROLL_DUR) * 0.0035 + idx) * 4.5 + 4;
        }
        d.lift = lift;
        d.cy = groundY - lift;

        // Smooth 3D tumble -> magnetic snap to face #0 (with subtle idle shimmer)
        const spinEase = 1 - Math.pow(1 - localT, 3.6);
        if (localT < 1) {
          d.rx = d.initRx * (1 - spinEase);
          d.ry = d.initRy * (1 - spinEase);
          d.rz = d.initRz * (1 - spinEase);
          // Emit trail sparkles while tumbling
          if (Math.random() < 0.42) {
            particles.push({
              x: d.cx + (Math.random() - 0.5) * 26,
              y: d.cy + (Math.random() - 0.5) * 26,
              vx: (Math.random() - 0.5) * 0.8, vy: -0.6 - Math.random() * 0.8,
              size: 1.8 + Math.random() * 2.2, life: 0.75, decay: 0.032, gold: true,
            });
          }
        } else {
          const idleT = (elapsed - ROLL_DUR) * 0.0018 + idx * 0.8;
          d.rx = Math.sin(idleT) * 0.075;
          d.ry = Math.cos(idleT * 0.85) * 0.095;
          d.rz = 0;
          d.settledGlow = Math.min(1, d.settledGlow + 0.16);
        }
      });

      // Shockwave rings (drawn behind dice so face numbers stay razor-sharp!)
      for (let i = rings.length - 1; i >= 0; i--) {
        const rg = rings[i];
        rg.r += (rg.maxR - rg.r) * 0.14;
        rg.alpha *= 0.91;
        ctx2d.save();
        ctx2d.strokeStyle = event.is_crit ? '#fef08a' : theme.edge;
        ctx2d.lineWidth = 2.2;
        ctx2d.globalAlpha = rg.alpha;
        ctx2d.beginPath(); ctx2d.arc(rg.x, rg.y, rg.r, 0, Math.PI * 2); ctx2d.stroke();
        ctx2d.restore();
        if (rg.alpha < 0.02) rings.splice(i, 1);
      }

      // Draw each 3D crystal die on top of rings
      diceObjs.forEach(d => drawCrystalDie(ctx2d, d, theme, lightDir));

      // 4-point diamond starlight particles (spawned around crystal rim!)
      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];
        p.x += p.vx; p.y += p.vy; p.vx *= 0.97; p.vy *= 0.97;
        p.life -= p.decay;
        if (p.life <= 0) { particles.splice(i, 1); continue; }
        ctx2d.save();
        ctx2d.globalAlpha = p.life;
        ctx2d.translate(p.x, p.y);
        ctx2d.fillStyle = p.gold ? '#fef08a' : theme.edge;
        const s = p.size;
        ctx2d.beginPath();
        ctx2d.moveTo(0, -s * 1.6); ctx2d.lineTo(s * 0.45, -s * 0.45);
        ctx2d.lineTo(s * 1.6, 0);  ctx2d.lineTo(s * 0.45, s * 0.45);
        ctx2d.lineTo(0, s * 1.6);  ctx2d.lineTo(-s * 0.45, s * 0.45);
        ctx2d.lineTo(-s * 1.6, 0); ctx2d.lineTo(-s * 0.45, -s * 0.45);
        ctx2d.closePath(); ctx2d.fill();
        ctx2d.restore();
      }

      if (allLanded && !resultShown) {
        resultShown = true;
        resultBoxEl.classList.add('show');
        playGenshinChord(event.is_crit ? 'crit' : (event.is_fumble ? 'fumble' : 'normal'));
        hideTimer = setTimeout(() => closeOverlayNow(), event.is_crit || event.is_fumble ? 4600 : 3600);
      }

      activeAnim = requestAnimationFrame(frame);
    };

    activeAnim = requestAnimationFrame(frame);
  }

  function playNextInQueue() {
    if (overlayEl && overlayEl.classList.contains('open')) return;
    const next = rollQueue.shift();
    if (next) playEventNow(next);
  }

  function enqueueRoll(event) {
    if (!event) return;
    if (event.id) {
      if (seenRollIds.has(event.id)) return;
      seenRollIds.add(event.id);
      if (seenRollIds.size > 120) {
        const first = seenRollIds.values().next().value;
        seenRollIds.delete(first);
      }
    }
    rollQueue.push(event);
    playNextInQueue();
  }

  // ==================== LOCAL DICE PARSER & DISCORD SSE BRIDGE ====================
  function rollLocalExpression(expr, opts = {}) {
    const cleaned = String(expr || '1d20').trim().toLowerCase();
    const mapped = (cleaned === 'adv' || cleaned === 'advantage') ? '2d20kh1'
      : (cleaned === 'dis' || cleaned === 'disadv' || cleaned === 'disadvantage') ? '2d20kl1'
      : cleaned;

    const r = n => Math.floor(Math.random() * n) + 1;
    let dice = [], modifier = 0, total = 0, isCrit = false, isFumble = false;

    const khMatch = mapped.match(/^(\d*)d(\d+)(kh|kl)(\d+)([+-]\d+)?$/);
    if (khMatch) {
      const cnt = Math.min(8, Math.max(1, Number(khMatch[1] || 2)));
      const sides = Number(khMatch[2]);
      const op = khMatch[3];
      const keepN = Math.min(cnt, Math.max(1, Number(khMatch[4] || 1)));
      modifier = khMatch[5] ? Number(khMatch[5]) : 0;
      const rolls = Array.from({ length: cnt }, () => r(sides));
      const indexed = rolls.map((v, i) => ({ v, i }));
      indexed.sort((a, b) => op === 'kh' ? b.v - a.v : a.v - b.v);
      const keptSet = new Set(indexed.slice(0, keepN).map(x => x.i));
      dice = rolls.map((v, i) => ({ sides, value: v, kept: keptSet.has(i), sign: 1 }));
      const keptSum = dice.filter(d => d.kept).reduce((s, d) => s + d.value, 0);
      total = keptSum + modifier;
      if (sides === 20 && keepN === 1) {
        const kv = dice.find(d => d.kept).value;
        isCrit = kv === 20; isFumble = kv === 1;
      }
    } else {
      const m = mapped.match(/^(\d*)d(\d+)([+-]\d+)?$/);
      const cnt = m ? Math.min(8, Math.max(1, Number(m[1] || 1))) : 1;
      const sides = m ? Math.max(2, Number(m[2])) : 20;
      modifier = (m && m[3]) ? Number(m[3]) : 0;
      const rolls = Array.from({ length: cnt }, () => r(sides));
      dice = rolls.map(v => ({ sides, value: v, kept: true, sign: 1 }));
      total = rolls.reduce((s, v) => s + v, 0) + modifier;
      if (sides === 20 && cnt === 1) {
        isCrit = rolls[0] === 20; isFumble = rolls[0] === 1;
      }
    }

    return {
      id: 'loc_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7),
      ts: Date.now(),
      source: opts.source || 'vtt',
      roller_name: opts.roller_name || 'DM',
      char_class: opts.char_class || '',
      color_theme: opts.color_theme || 'obsidian',
      expression: mapped,
      reason: opts.reason || '',
      dice,
      total_dice_count: dice.length,
      modifier,
      total,
      is_crit: isCrit,
      is_fumble: isFumble,
      is_secret: !!opts.is_secret,
    };
  }

  let sseSource = null;
  let sseStatusCb = null;
  function connectDiscordBridge(bridgeBaseUrl, onRoll, onStatus) {
    sseStatusCb = onStatus;
    const base = (bridgeBaseUrl || 'http://127.0.0.1:8765').replace(/\/$/, '');
    if (typeof EventSource === 'undefined') {
      if (sseStatusCb) sseStatusCb('offline');
      return;
    }
    const open = () => {
      if (sseSource) { try { sseSource.close(); } catch (_) {} }
      try {
        sseSource = new EventSource(base + '/events');
      } catch (_) {
        if (sseStatusCb) sseStatusCb('offline');
        return;
      }
      sseSource.addEventListener('hello', () => { if (sseStatusCb) sseStatusCb('online'); });
      sseSource.onopen = () => { if (sseStatusCb) sseStatusCb('online'); };
      sseSource.addEventListener('roll', ev => {
        try {
          const data = JSON.parse(ev.data);
          enqueueRoll(data);
          if (onRoll) onRoll(data);
        } catch (_) {}
      });
      sseSource.onerror = () => {
        if (sseStatusCb) sseStatusCb('offline');
        try { sseSource.close(); } catch (_) {}
        sseSource = null;
        setTimeout(open, 4000);
      };
    };
    open();
  }

  window.GenshinDice3D = {
    THEMES,
    enqueueRoll,
    rollLocalExpression,
    connectDiscordBridge,
    close: closeOverlayNow,
  };
})();
