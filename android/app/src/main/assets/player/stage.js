'use strict';
let player, token = 0, state = 'idle', prevState = 'idle';
let energy = 0, smoothEnergy = 0, mouth = 0, vowel = 0;
let nodX = 0, nodV = 0, sinceNod = 10, prevMouth = 0;
let compactMode = false, randomEnabled = true;

// Smooth bust <-> full camera morph state (0 = bust, 1 = full)
let morph = 0, morphTarget = 0, morphFrom = 0, morphStart = 0, morphDur = 0;
let dragging = false;
let bustPose = null, fullPose = null, isFullBodyModel = false;

// Tap & idle reaction state (aligned with dsh-xiaomi-tts live2d-reactions/gestures)
const TAP_MS = 1800, TAP_FADE_MS = 180, IDLE_EXPR_MS = 2400;
const MIN_IDLE_GAP = 12000, MAX_IDLE_GAP = 24000, ACTION_COOLDOWN = 1600;
let reactTimer = 0, lastExpr = null, remainingExprs = [], tapCount = 0, lastAction = -1e9;
let activeTap = null, outgoingTap = null;

const GESTURES = {
  leanIn:   { action: 'nod',   gaze: [.2, .1],    turn: 6,   pitch: 4,   tilt: -4, lean: .055, brow: .32 },
  laugh:    { action: 'hop',   gaze: [0, .15],    turn: 4,   pitch: 6,   tilt: 5,  lean: .02,  brow: .3,  squint: .55 },
  sparkle:  { action: 'tilt',  gaze: [0, .35],    turn: 3,   pitch: 7,   tilt: 2,  lean: .06,  brow: .6 },
  turnAway: { action: 'shy',   gaze: [-.85, -.4], turn: -16, pitch: -5,  tilt: 4,  lean: -.03, brow: .1 },
  peek:     {                  gaze: [.85, -.2],  turn: -10, pitch: -6,  tilt: -9, lean: .03,  brow: .26 },
  startle:  { action: 'hop',   gaze: [0, 0],      turn: -5,  pitch: 10,  tilt: 3,  lean: -.07, brow: .72 },
  blink:    {                  gaze: [.45, .15],  turn: 9,   pitch: 3,   tilt: 9,  lean: .025, brow: .22 },
  wink:     {                  gaze: [0, 0],      turn: 5,   pitch: 2,   tilt: 10, lean: .04,  brow: .35 },
  sigh:     {                  gaze: [0, -.7],    turn: 2,   pitch: -12, tilt: 3,  lean: -.02, brow: -.2, squint: .95 },
  downcast: {                  gaze: [-.35, -.85],turn: -7,  pitch: -10, tilt: -6, lean: -.03, brow: .2,  squint: .28 },
  huff:     { action: 'shake', gaze: [-.8, .25],  turn: -9,  pitch: 5,   tilt: 4,  lean: -.02, brow: -.3 },
  glare:    {                  gaze: [0, -.1],    turn: -6,  pitch: -5,  tilt: 2,  lean: .055, brow: -.65,squint: .32 },
  ponder:   { action: 'tilt',  gaze: [.75, .7],   turn: 11,  pitch: 6,   tilt: 5,  lean: -.02, brow: .22, squint: .36 },
  proud:    {                  gaze: [-.4, .1],   turn: 12,  pitch: 10,  tilt: -5, lean: .02,  brow: .42 },
  doze:     {                  gaze: [0, -.4],    turn: 3,   pitch: -9,  tilt: 8,  lean: -.02, brow: -.16,squint: 1 },
};

const EXPR_GESTURES = {
  smile: ['leanIn', 'sparkle', 'blink'],
  laugh: ['laugh', 'sparkle'],
  shy: ['turnAway', 'peek'],
  surprised: ['startle', 'blink'],
  puffed: ['huff', 'glare'],
  angry: ['glare', 'huff'],
  sad: ['sigh', 'downcast'],
  tongue_out: ['wink', 'peek'],
  smirk: ['proud', 'wink'],
  starry_eyes: ['sparkle', 'leanIn'],
  raised_brow: ['ponder', 'peek'],
  '无语': ['ponder', 'sigh'], speechless: ['ponder', 'sigh'],
  '眨眼': ['peek', 'leanIn'], wink: ['peek', 'leanIn'],
  '委屈': ['downcast', 'sigh'], wronged: ['downcast', 'sigh'],
  '得意': ['proud', 'wink'], smug: ['proud', 'wink'],
  '困': ['doze', 'sigh'], sleepy: ['doze', 'sigh'],
  '心动': ['sparkle', 'peek'], smitten: ['sparkle', 'peek'],
};
const NEUTRAL_GESTURES = ['leanIn', 'peek', 'blink', 'ponder', 'startle', 'turnAway'];

const canvas = document.getElementById('stage');
window.result = '';

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
function lerp(a, b, t) { return a + (b - a) * t; }
function easeOutCubic(t) { const x = 1 - clamp(t, 0, 1); return 1 - x * x * x; }
function smoothstep(t) { const x = clamp(t, 0, 1); return x * x * (3 - 2 * x); }
function pulse(t, s, pk, rel, e) { return smoothstep((t - s) / (pk - s)) * smoothstep((e - t) / (e - rel)); }

function pickGesture(expr, idx, round) {
  if (expr) {
    const keys = [expr.id, ...(expr.labels ? Object.values(expr.labels) : []), expr.label];
    for (const k of keys) {
      if (typeof k !== 'string') continue;
      const list = EXPR_GESTURES[k.trim().toLowerCase()];
      if (list) return list[round % list.length];
    }
  }
  return NEUTRAL_GESTURES[(idx + round) % NEUTRAL_GESTURES.length];
}

function applyTapGesture(frame, name, t, side, strength) {
  const pose = GESTURES[name];
  if (!pose) return;
  const eyes = strength * pulse(t, 0, .075, .45, .73);
  const head = strength * pulse(t, .025, name === 'startle' ? .12 : .24, .5, .92);
  const body = strength * pulse(t, .07, .32, .56, 1);
  const blink = name === 'blink' ? pulse(t, .08, .12, .15, .22) + pulse(t, .28, .32, .35, .42) : 0;
  const lids = (pose.squint || 0) * head + strength * blink;
  const wink = name === 'wink' ? strength * pulse(t, .08, .17, .36, .52) : 0;
  const beat = name === 'laugh' ? head * Math.sin(6 * Math.PI * t) : 0;
  const breath = name === 'sigh' ? strength * pulse(t, 0, .16, .22, .65) : 0;
  const brow = pose.brow * eyes;
  frame.add({
    eyeBallX: (side * pose.gaze[0] - frame.params.eyeBallX) * eyes,
    eyeBallY: (pose.gaze[1] - frame.params.eyeBallY) * eyes,
    eyeLOpen: -lids - (side < 0 ? wink : 0),
    eyeROpen: -lids - (side > 0 ? wink : 0),
    browLY: brow + (name === 'ponder' ? .4 * head : 0),
    browRY: brow,
    angleX: side * pose.turn * head,
    angleY: pose.pitch * head + 3 * beat + 7 * breath,
    angleZ: side * pose.tilt * head,
    bodyX: side * pose.turn * .42 * body,
    bodyZ: side * pose.tilt * .45 * body,
    breath: .5 * breath,
  });
  frame.move.x += side * pose.turn * .0012 * body;
  frame.move.y += .008 * beat + .012 * breath - .012 * body;
  frame.move.s *= 1 + pose.lean * body * (frame.grounded ? .5 : 1);
}

// Compute exact camera (x, y, zoom) and bottom feathering mask for bust (0) and full (1)
function computePoses() {
  if (!player?.model) return;
  const puppetModel = player.seen?.()?.model;
  const [W, H] = player.model.size || puppetModel?.canvas || [1024, 1536];
  const r = canvas.clientWidth || window.innerWidth || 360;
  const i = canvas.clientHeight || window.innerHeight || 780;
  if (!r || !i || !W || !H) return;

  const anchors = puppetModel?.anchors || {};
  const head = anchors.head || { cx: W / 2, cy: H * 0.24, rx: W * 0.14, ry: H * 0.12 };
  const topY = Number.isFinite(anchors.top_y) ? anchors.top_y : 0;
  const bottomY = Number.isFinite(anchors.bottom_y) ? anchors.bottom_y : H;
  const frameBox = Array.isArray(anchors.frame) && anchors.frame.length === 4 ? anchors.frame : null;
  isFullBodyModel = !!player.model.fullBody;

  const S = Math.min(r / W, i / H);

  function solvePose(mTop, mBot, mCx, vTop, vBot, maxWidthFill) {
    const spanY = Math.max(1, mBot - mTop);
    const desiredH = (vBot - vTop) * i;
    let C = desiredH / spanY;
    if (maxWidthFill > 0) {
      const capC = (maxWidthFill * r) / W;
      if (C > capC) C = capC;
    }
    const zoom = C / S;
    // Place mTop smoothly at vTop when width-capped, or center [mTop..mBot] in [vTop..vBot]
    const actualSpanV = (spanY * C) / i;
    const centerV = (vTop + vBot) / 2;
    const actualTopV = Math.max(vTop, centerV - actualSpanV / 2);
    const actualMidV = actualTopV + actualSpanV / 2;
    const pMid = 2 * actualMidV - 1;
    const mMid = (mTop + mBot) / 2;
    const vy = (((mMid - H / 2) * (2 * C / i)) - pMid) / 2;
    const vx = -((mCx - W / 2) * (C / r));
    return { x: vx, y: vy, zoom, C, actualTopV, actualBotV: actualTopV + actualSpanV };
  }

  // Blend head cx slightly toward canvas center so asymmetric hair/tails stay balanced
  const bustCx = frameBox ? (frameBox[0] + frameBox[2]) / 2 : lerp(W / 2, head.cx, 0.72);
  const fullCx = lerp(W / 2, head.cx, 0.45);

  if (compactMode) {
    // Offline import preview container (no top pill / bottom dock overlap)
    const bustBottom = frameBox ? frameBox[3] : Math.min(bottomY, head.cy + head.ry * 3.15);
    bustPose = solvePose(topY, bustBottom, bustCx, 0.05, 0.96, 1.32);
    bustPose.mask = isFullBodyModel ? [74, 86, 97] : [76, 88, 99];
    fullPose = solvePose(topY, bottomY, fullCx, 0.04, 0.96, 0.95);
    fullPose.mask = isFullBodyModel ? null : [84, 92, 99];
    return;
  }

  if (isFullBodyModel) {
    // True full-body model (e.g., 梦见月 1536x3072)
    const bustBot = frameBox ? frameBox[3] : Math.min(bottomY, head.cy + head.ry * 4.3);
    // Bust: head + upper body nicely framed between top bar (12%) and dock (78%)
    bustPose = solvePose(topY, bustBot, bustCx, 0.13, 0.76, 1.65);
    bustPose.mask = [60, 71, 80];

    // Full body: ENTIRE figure [topY..bottomY] cleanly centered between top bar (11.5%) and bottom dock (77.5%)
    // Visual midpoint = 44.5% — right in the golden center of the open stage!
    fullPose = solvePose(topY, bottomY, fullCx, 0.115, 0.775, 0.92);
    // Keep shoes crisp above dock with only a subtle mist right at the dock edge
    fullPose.mask = [77, 84, 90];
  } else {
    // Half-body / 3/4 illustration model (e.g., 鲸鱼娘, Claude, GPT龙娘, 哈基米, 豆包)
    const bustBot = Math.min(bottomY, head.cy + head.ry * 3.1);
    bustPose = solvePose(topY, bustBot, bustCx, 0.145, 0.76, 1.24);
    bustPose.mask = [59, 70, 79];

    // Full view: show full artwork [topY..bottomY] centered cleanly above dock,
    // with bottom edge dissolving softly into the sea so there is ZERO harsh cut!
    fullPose = solvePose(topY, bottomY, fullCx, 0.125, 0.79, 0.93);
    const botPct = clamp(Math.round(fullPose.actualBotV * 100), 68, 84);
    // Fade the bottom ~12% of the cropped artwork edge seamlessly into transparent
    fullPose.mask = [Math.max(54, botPct - 14), Math.max(60, botPct - 6), Math.max(66, botPct - 1)];
  }
}

function applyMorph(t) {
  if (!player?.model || !bustPose || !fullPose) return;
  // Allow subtle rubber-band overshoot during interactive drag
  const c = clamp(t, -0.14, 1.14);
  player.view.head = false;
  player.view.fit = 'whole';
  player.view.x = lerp(bustPose.x, fullPose.x, c);
  player.view.y = lerp(bustPose.y, fullPose.y, c);
  player.view.zoom = Math.max(0.25, lerp(bustPose.zoom, fullPose.zoom, c));

  const m = clamp(t, 0, 1);
  if (bustPose.mask && fullPose.mask) {
    canvas.classList.remove('no-mask');
    const s = lerp(bustPose.mask[0], fullPose.mask[0], m);
    const mid = lerp(bustPose.mask[1], fullPose.mask[1], m);
    const e = lerp(bustPose.mask[2], fullPose.mask[2], m);
    canvas.style.setProperty('--fade-start', s.toFixed(1) + '%');
    canvas.style.setProperty('--fade-mid', mid.toFixed(1) + '%');
    canvas.style.setProperty('--fade-end', e.toFixed(1) + '%');
  } else if (m > 0.85 && !fullPose.mask) {
    canvas.classList.add('no-mask');
  } else if (bustPose.mask) {
    canvas.classList.remove('no-mask');
    const s = lerp(bustPose.mask[0], 95, m);
    const mid = lerp(bustPose.mask[1], 98, m);
    const e = lerp(bustPose.mask[2], 100, m);
    canvas.style.setProperty('--fade-start', s.toFixed(1) + '%');
    canvas.style.setProperty('--fade-mid', mid.toFixed(1) + '%');
    canvas.style.setProperty('--fade-end', e.toFixed(1) + '%');
  }
}

function showExpr(exprId, weight) {
  if (!player) return;
  if (!player.setExpression(exprId, weight)) {
    player.setExpression(null);
  }
}

function stateReaction(st) {
  if (st === 'offline') return { id: 'smile', w: 0.22 };
  if (st === 'capture') return { id: 'smile', w: 0.16 };
  if (st === 'waiting') return { id: null, w: 0 };
  if (st === 'playing') return { id: 'smile', w: 0.24 };
  if (st === 'connecting') return { id: 'smile', w: 0.20 };
  return { id: 'smile', w: 0.32 };
}

function scheduleRandomExpr() {
  clearTimeout(reactTimer);
  reactTimer = 0;
  if (!player || !randomEnabled || state !== 'idle' || document.hidden || compactMode) return;
  const items = player.expressions || [];
  if (!items.length) return;
  reactTimer = setTimeout(() => {
    if (!player || !randomEnabled || state !== 'idle' || document.hidden || activeTap) {
      scheduleRandomExpr();
      return;
    }
    if (!remainingExprs.length || (remainingExprs.length === 1 && remainingExprs[0] === lastExpr)) {
      remainingExprs = items.map(it => it.id);
    }
    const choices = remainingExprs.length > 1 ? remainingExprs.filter(id => id !== lastExpr) : remainingExprs;
    const picked = choices[Math.floor(Math.random() * choices.length)];
    remainingExprs.splice(remainingExprs.indexOf(picked), 1);
    lastExpr = picked;
    showExpr(picked, 0.88);
    reactTimer = setTimeout(restoreReaction, IDLE_EXPR_MS);
  }, MIN_IDLE_GAP + Math.random() * (MAX_IDLE_GAP - MIN_IDLE_GAP));
}

function restoreReaction() {
  clearTimeout(reactTimer);
  reactTimer = 0;
  activeTap = null;
  outgoingTap = null;
  if (!player) return;
  player.setAway(false);
  if (state === 'capture') player.lookAt(0, 0.06);
  else if (state === 'waiting') player.lookAt(0.32, 0.26);
  else player.lookAt(null);
  const r = stateReaction(state);
  showExpr(r.id, r.w);
  scheduleRandomExpr();
}

window.voice = (phase, level) => {
  const prev = prevState;
  state = phase || 'idle';
  energy = (state === 'playing' || state === 'capture') ? clamp(level || 0, 0, 1) : 0;
  if (state !== 'playing') { mouth = 0; vowel = 0; }
  if (prev !== state) {
    prevState = state;
    if (player && !activeTap) {
      restoreReaction();
      const now = performance.now();
      let action = null;
      if (state === 'capture') action = prev === 'playing' ? 'nod' : 'tilt';
      else if (state === 'playing' && prev === 'waiting') action = 'nod';
      if (action && now - lastAction >= ACTION_COOLDOWN) {
        try { player.act(action, 0.65); } catch (_) {}
        lastAction = now;
      }
    }
  }
};

// Interactive drag progress during vertical swipe: progress in [-0.14 .. 1.14]
window.dragFraming = progress => {
  if (!player?.model) return;
  dragging = true;
  morphDur = 0;
  morph = progress;
  applyMorph(morph);
  player.resize();
};

// Animate smoothly (or snap) to whole (true=1, false=0)
window.fitModel = (whole, animate = true) => {
  dragging = false;
  const target = whole ? 1 : 0;
  morphTarget = target;
  if (!player?.model) { morph = target; return; }
  computePoses();
  if (!animate || Math.abs(morph - target) < 0.002) {
    morph = target;
    morphDur = 0;
    applyMorph(morph);
    player.resize();
  } else {
    morphFrom = morph;
    morphStart = performance.now();
    morphDur = 340;
  }
};

window.expressions = random => {
  randomEnabled = !!random;
  if (!activeTap) scheduleRandomExpr();
};

window.captureSnapshot = () => {
  try {
    if (!player?.model) return '';
    return player.snapshot() || '';
  } catch (_) {
    return '';
  }
};

// Tap on avatar: normX, normY in [0..1] of viewport
window.tapAvatar = (normX, normY) => {
  if (!player?.model || compactMode) return false;
  const rect = canvas.getBoundingClientRect();
  const px = clamp(normX, 0, 1) * rect.width;
  const py = clamp(normY, 0, 1) * rect.height;
  try {
    const [mx, my] = player.canvasToModel(px, py);
    player.poke(mx, my, 1.2);
  } catch (_) {}

  const items = player.expressions || [];
  const len = Math.max(1, items.length);
  const idx = tapCount % len;
  const round = Math.floor(tapCount / len);
  tapCount++;
  const expr = items[idx];
  const gesture = pickGesture(expr, idx, round);
  clearTimeout(reactTimer);
  if (expr) {
    lastExpr = expr.id;
    showExpr(expr.id, 1.0);
  }
  const action = GESTURES[gesture]?.action;
  const now = performance.now();
  if (action && now - lastAction >= ACTION_COOLDOWN) {
    try { player.act(action, 0.72); } catch (_) {}
    lastAction = now;
  }
  const dir = Math.sign(normX - 0.5) || (tapCount % 2 ? 1 : -1);
  outgoingTap = activeTap;
  activeTap = { gesture, side: dir, start: now };
  reactTimer = setTimeout(restoreReaction, TAP_MS);
  return true;
};

window.choose = async (id, n, whole, random, compact) => {
  token = n;
  compactMode = !!compact;
  randomEnabled = !!random;
  window.result = '';
  try {
    if (!player) {
      if (!LivPlayer.isSupported()) throw Error('webgl');
      player = new LivPlayer(canvas, {
        idle: true,
        followPointer: false,
        maxPixelRatio: 1.5,
        maxFrameRate: 60,
        autoplay: true,
      });
      player.onContextLost = () => { window.result = 'fail' + token; };
      player.use({
        order: 10,
        update(frame) {
          const dt = Math.min(frame.dt || 0.016, 0.05);

          // 1. Smoothly drive bust <-> full camera morph at 60fps
          if (morphDur > 0 && !dragging) {
            const p = (performance.now() - morphStart) / morphDur;
            if (p >= 1) {
              morph = morphTarget;
              morphDur = 0;
            } else {
              morph = lerp(morphFrom, morphTarget, easeOutCubic(p));
            }
            applyMorph(morph);
          }

          // 2. Smooth voice energy, lip-sync & gentle head nods
          const targetE = state === 'playing' || state === 'capture'
            ? energy
            : state === 'waiting' ? 0.12 + 0.06 * (0.5 + 0.5 * Math.sin(frame.time * 2.4)) : 0;
          const rate = targetE > smoothEnergy ? 14 : 7;
          smoothEnergy += (targetE - smoothEnergy) * (1 - Math.exp(-rate * dt));

          sinceNod += dt;
          if (state === 'playing') {
            mouth += (energy - mouth) * Math.min(1, dt * 19);
            const targetVowel = 0.25 + 0.55 * (0.5 + 0.5 * Math.sin(frame.time * 7.4));
            vowel += (targetVowel - vowel) * Math.min(1, dt * 10);
            if (mouth - prevMouth > 0.18 && sinceNod > 0.42) {
              nodV -= 18 + Math.min(14, mouth * 16);
              sinceNod = 0;
            }
            prevMouth = mouth;
          } else {
            mouth = 0; vowel = 0; prevMouth = 0;
          }

          const sub = Math.max(1, Math.ceil(dt * 120));
          const sdt = dt / sub;
          for (let k = 0; k < sub; k++) {
            nodV += (-140 * nodX - 16 * nodV) * sdt;
            nodX = clamp(nodX + nodV * sdt, -4, 4);
          }

          if (state === 'playing') {
            frame.params.mouthOpen = mouth;
            frame.params.vowel = vowel;
            frame.add({
              angleY: nodX - smoothEnergy * 1.1,
              angleZ: Math.sin(frame.time * 1.6) * (0.5 + smoothEnergy * 1.1),
              browLY: smoothEnergy * 0.16,
              browRY: smoothEnergy * 0.16,
            });
          } else {
            frame.params.mouthOpen = 0;
            frame.params.vowel = 0;
            if (state === 'capture') {
              frame.add({
                angleZ: -2 - smoothEnergy * 1.4,
                angleY: smoothEnergy * 1.2,
                browLY: 0.12 + smoothEnergy * 0.2,
                browRY: 0.12 + smoothEnergy * 0.2,
              });
            } else if (state === 'waiting') {
              frame.add({ angleZ: 2.2 + Math.sin(frame.time * 1.1) * 1.1 });
            }
          }

          // 3. Layer tap gesture over pose
          if (activeTap) {
            const now = performance.now();
            const elapsed = now - activeTap.start;
            if (elapsed >= TAP_FADE_MS) outgoingTap = null;
            if (outgoingTap) {
              applyTapGesture(frame, outgoingTap.gesture, (now - outgoingTap.start) / TAP_MS, outgoingTap.side, 1 - elapsed / TAP_FADE_MS);
            }
            applyTapGesture(frame, activeTap.gesture, elapsed / TAP_MS, activeTap.side, 1);
          }
        },
      });

      const ro = new ResizeObserver(() => {
        if (player?.model) {
          computePoses();
          applyMorph(morph);
          player.resize();
        }
      });
      ro.observe(canvas);
    }

    canvas.classList.remove('ready');
    await player.load('/models/' + id + '/model.json');
    if (token !== n) return;
    remainingExprs = [];
    lastExpr = null;
    activeTap = null;
    outgoingTap = null;
    morph = whole ? 1 : 0;
    morphTarget = morph;
    morphDur = 0;
    dragging = false;
    computePoses();
    applyMorph(morph);
    player.resize();
    restoreReaction();
    requestAnimationFrame(() => {
      if (token === n) {
        canvas.classList.add('ready');
        window.result = 'ok' + n;
      }
    });
  } catch (e) {
    if (token === n) window.result = 'fail' + n;
  }
};

window.addEventListener('pagehide', () => {
  clearTimeout(reactTimer);
  player?.dispose({ release: true });
});
