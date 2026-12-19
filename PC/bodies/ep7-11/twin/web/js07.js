/* ============================================================
   CameraSVG — the interactive camera (top / back / front).
   Layout verified against the official manual's parts diagrams
   and product photos:
   · 10-position mode dial, index mark at its LEFT (hot-shoe side)
   · front dial = knurled ring AROUND the shutter button
   · ON/OFF rotary lever between mode dial and rear dial
   · flash pop-up button on the BACK top-left
   · profile control switch on the FRONT, low on the grip side
   ============================================================ */
const CameraSVG = (() => {
  'use strict';
  const MODES = ['P', 'A', 'S', 'M', 'B', 'MOVIE', 'ART', 'AP', 'SCN', 'AUTO']; // clockwise on the real dial
  const SILVER = 'var(--cam-silver)', SILVER2 = 'var(--cam-silver-2)', BLACK = 'var(--cam-black)';
  let topHost, backHost, frontHost;
  let dialAngle = 0, dialAnim = null, dragging = false;

  const DEFS = `<defs>
    <linearGradient id="plateG" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#e8e8e5"/><stop offset=".5" stop-color="${'#cfcfcc'}"/><stop offset="1" stop-color="#b5b5b2"/>
    </linearGradient>
    <linearGradient id="plateSoft" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#dededb"/><stop offset="1" stop-color="#c2c2bf"/>
    </linearGradient>
    <radialGradient id="dialFace" cx=".38" cy=".32" r=".9">
      <stop offset="0" stop-color="#e9e9e6"/><stop offset=".7" stop-color="#c8c8c5"/><stop offset="1" stop-color="#a8a8a5"/>
    </radialGradient>
    <radialGradient id="domeG" cx=".35" cy=".3" r=".9">
      <stop offset="0" stop-color="#f4f4f2"/><stop offset="1" stop-color="#b9b9b6"/>
    </radialGradient>
    <pattern id="leather" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
      <rect width="7" height="7" fill="#232326"/>
      <path d="M0 0H7M0 3.5H7" stroke="#2e2e33" stroke-width="1.1"/>
    </pattern>
    <radialGradient id="glassG" cx=".4" cy=".35" r=".8">
      <stop offset="0" stop-color="#3c4a66"/><stop offset=".55" stop-color="#141a2c"/><stop offset="1" stop-color="#05070d"/>
    </radialGradient>
    <filter id="softSh" x="-30%" y="-30%" width="160%" height="160%">
      <feDropShadow dx="0" dy="3" stdDeviation="4" flood-opacity=".35"/>
    </filter>
  </defs>`;

  // knurled dial edge as a dashed ring
  const knurl = (cx, cy, r, w = 5) =>
    `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="#8f8f8c" stroke-width="${w}" stroke-dasharray="2.2 2.6"/>`;

  // ============================================================
  // TOP VIEW — front edge (and lens) at the top of the drawing
  // ============================================================
  function topSVG() {
    const dial = (() => {
      const cx = 505, cy = 240;
      let labels = '';
      MODES.forEach((m, i) => {
        const th = (180 + i * 36) * Math.PI / 180;
        const lx = cx + Math.cos(th) * 46, ly = cy + Math.sin(th) * 46;
        if (m === 'AUTO') {
          labels += `<g transform="translate(${lx},${ly})" data-mode="${m}" class="dial-label">
            <rect x="-16" y="-9" width="32" height="17" rx="5" fill="#2e7d46"/>
            <text x="0" y="4" text-anchor="middle" font-size="10" font-style="italic" font-weight="700" fill="#fff">AUTO</text></g>`;
        } else if (m === 'AP') {
          labels += `<g transform="translate(${lx},${ly})" data-mode="${m}" class="dial-label">
            <rect x="-13" y="-9" width="26" height="17" rx="4" fill="none" stroke="#3c3c3a" stroke-width="1.4"/>
            <text x="0" y="4" text-anchor="middle" font-size="10.5" font-weight="650" fill="#3c3c3a">AP</text></g>`;
        } else if (m === 'MOVIE') {
          labels += `<g transform="translate(${lx},${ly})" data-mode="${m}" class="dial-label">
            <rect x="-8" y="-5" width="12" height="10" rx="2" fill="#3c3c3a"/>
            <path d="M5 -3 L11 -6 V6 L5 3 Z" fill="#3c3c3a"/>
            <circle cx="-5" cy="-7" r="2.6" fill="none" stroke="#3c3c3a" stroke-width="1.3"/>
            <circle cx="1" cy="-7" r="2.6" fill="none" stroke="#3c3c3a" stroke-width="1.3"/></g>`;
        } else {
          labels += `<text x="${lx}" y="${ly + 4}" text-anchor="middle" font-size="13" font-weight="650" fill="#3c3c3a" data-mode="${m}" class="dial-label">${m}</text>`;
        }
      });
      return `<g id="svgModeDial" class="svg-grab svg-target">
        <circle cx="${cx}" cy="${cy}" r="74" fill="#000" opacity="0"/>
        ${knurl(cx, cy, 68, 6)}
        <circle cx="${cx}" cy="${cy}" r="64" fill="url(#dialFace)" stroke="#9a9a97" stroke-width="1"/>
        <g id="dialRotor">${labels}
          <circle cx="${cx}" cy="${cy}" r="20" fill="#c2c2bf" stroke="#a2a29f" stroke-width="1"/>
        </g>
        <path id="dialIndex" d="M ${cx - 82} ${cy} h 9" stroke="#fff" stroke-width="3" stroke-linecap="round" filter="url(#softSh)"/>
      </g>`;
    })();

    return `<svg viewBox="0 0 1000 430" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, sans-serif">${DEFS}
      <!-- lens barrel pokes out of the front edge -->
      <g id="topLens"></g>
      <!-- strap lugs -->
      <path d="M62 195 l-16 10 16 10 z" fill="#b9b9b6" stroke="#8f8f8c"/>
      <path d="M938 195 l16 10 -16 10 z" fill="#b9b9b6" stroke="#8f8f8c"/>
      <!-- body plate -->
      <rect x="70" y="150" width="860" height="180" rx="26" fill="url(#plateG)" stroke="#96968f" stroke-width="1.5" filter="url(#softSh)"/>
      <rect x="70" y="150" width="860" height="10" rx="5" fill="#ffffff" opacity=".35"/>
      <!-- pop-up flash door -->
      <g id="svgFlashDoor" class="svg-target">
        <rect x="95" y="168" width="120" height="86" rx="10" fill="url(#plateSoft)" stroke="#9a9a97"/>
      </g>
      <!-- focal plane mark -->
      <g transform="translate(232,178)" opacity=".7"><circle r="5" fill="none" stroke="#6a6a67" stroke-width="1.3"/><path d="M-8 0 H8" stroke="#6a6a67" stroke-width="1.3"/></g>
      <!-- hot shoe with cover, mic slots at its front corners -->
      <g id="svgHotShoe" class="svg-target">
        <rect x="252" y="180" width="98" height="70" rx="6" fill="#b5b5b2" stroke="#8f8f8c"/>
        <rect x="262" y="190" width="78" height="50" rx="4" fill="url(#plateSoft)" stroke="#9a9a97"/>
        <path d="M283 228 l18 -26 18 26 z" fill="none" stroke="#8f8f8c" stroke-width="2"/>
      </g>
      <rect x="245" y="163" width="16" height="6" rx="3" fill="#3a3a38"/>
      <rect x="341" y="163" width="16" height="6" rx="3" fill="#3a3a38"/>
      ${dial}
      <!-- ON/OFF lever -->
      <g id="svgOnOff" class="svg-press svg-target">
        <text x="596" y="262" font-size="9.5" fill="#6a6a67" font-weight="600">OFF</text>
        <text x="648" y="262" font-size="9.5" fill="#6a6a67" font-weight="600">ON</text>
        <circle cx="625" cy="288" r="15" fill="url(#dialFace)" stroke="#9a9a97"/>
        ${knurl(625, 288, 15, 3)}
        <rect id="onoffTab" x="620" y="266" width="10" height="26" rx="4" fill="#d5d5d2" stroke="#9a9a97" transform="rotate(35 625 288)"/>
      </g>
      <!-- front dial ring with the shutter button set in its centre -->
      <g id="svgFrontDial" class="svg-grab svg-target">
        ${knurl(720, 185, 52, 7)}
        <circle cx="720" cy="185" r="46" fill="url(#dialFace)" stroke="#9a9a97"/>
        <g id="frontDialRotor">${[...Array(12)].map((_, i) => {
          const a = i * 30 * Math.PI / 180;
          return `<circle cx="${720 + Math.cos(a) * 38}" cy="${185 + Math.sin(a) * 38}" r="1.7" fill="#9a9a97"/>`;
        }).join('')}</g>
        <g id="svgShutterBtn" class="svg-press">
          <circle cx="720" cy="185" r="23" fill="url(#domeG)" stroke="#9a9a97" stroke-width="1.4"/>
          <circle cx="713" cy="177" r="7" fill="#ffffff" opacity=".55"/>
        </g>
      </g>
      <!-- shortcut + movie buttons -->
      <g id="svgShortcutBtn" class="svg-press svg-target">
        <circle cx="806" cy="182" r="14" fill="url(#domeG)" stroke="#9a9a97"/>
        <path d="M800 186 h8 v-7 m-3 3 l3 -3 l3 3" stroke="#3c3c3a" stroke-width="1.8" fill="none" stroke-linecap="round"/>
      </g>
      <g id="svgMovieBtn" class="svg-press svg-target">
        <ellipse cx="898" cy="196" rx="20" ry="16" fill="#b9b9b6" opacity=".5"/>
        <circle cx="898" cy="196" r="11" fill="url(#domeG)" stroke="#9a9a97"/>
        <circle cx="898" cy="196" r="4.5" fill="#c8362e"/>
        <g transform="translate(872,222)" opacity=".85"><circle r="2" cx="0" cy="0" fill="#2b6cb0"/><circle r="2" cx="8" cy="-4" fill="#2b6cb0"/><circle r="2" cx="8" cy="4" fill="#2b6cb0"/><path d="M0 0 L8 -4 M0 0 L8 4" stroke="#2b6cb0" stroke-width="1.1"/></g>
      </g>
      <!-- rear dial overhanging the back edge -->
      <g id="svgRearDial" class="svg-grab svg-target">
        ${knurl(845, 302, 58, 7)}
        <circle cx="845" cy="302" r="51" fill="url(#dialFace)" stroke="#9a9a97"/>
        <g id="rearDialRotor">${[...Array(14)].map((_, i) => {
          const a = i * (360 / 14) * Math.PI / 180;
          return `<rect x="${845 + Math.cos(a) * 40 - 1}" y="${302 + Math.sin(a) * 40 - 4}" width="2" height="8" fill="#9a9a97" transform="rotate(${i * (360 / 14) + 90} ${845 + Math.cos(a) * 40} ${302 + Math.sin(a) * 40})"/>`;
        }).join('')}</g>
      </g>
      <text x="500" y="415" text-anchor="middle" font-size="12.5" fill="var(--ink-3)">top plate — drag the mode dial; the ring around the shutter IS the front dial</text>
    </svg>`;
  }

  // ============================================================
  // BACK VIEW — screen left, control strip right
  // ============================================================
  function backSVG() {
    const pad = (() => {
      const cx = 805, cy = 408, r = 62;
      const dirs = [
        ['up', 0, -1, 'ISO'], ['right', 1, 0, '⚡'], ['down', 0, 1, '◌⏱'], ['left', -1, 0, '[·]'],
      ];
      return `<g id="svgArrowPad">
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="#1b1b1e" stroke="#3a3a3e" stroke-width="1.5"/>
        ${dirs.map(([d, dx, dy, lab]) => `
          <g id="svgPad_${d}" class="svg-press svg-target">
            <circle cx="${cx + dx * 40}" cy="${cy + dy * 40}" r="17" fill="#26262a"/>
            <text x="${cx + dx * 40}" y="${cy + dy * 40 + 3.5}" text-anchor="middle" font-size="${lab === 'ISO' ? 9.5 : 10}" fill="#c9c9c6" font-weight="600">${lab}</text>
          </g>`).join('')}
        <g id="svgPad_ok" class="svg-press svg-target">
          <circle cx="${cx}" cy="${cy}" r="24" fill="#2b2b2f" stroke="#44444a"/>
          <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="11" fill="#d9d9d6" font-weight="650">OK</text>
        </g>
      </g>`;
    })();

    const btn = (id, cx, cy, label, size = 15) => `
      <g id="${id}" class="svg-press svg-target">
        <circle cx="${cx}" cy="${cy}" r="${size}" fill="#26262a" stroke="#3d3d42"/>
        <text x="${cx}" y="${cy + 3.5}" text-anchor="middle" font-size="8.5" fill="#c9c9c6" font-weight="600">${label}</text>
      </g>`;

    return `<svg viewBox="0 0 1000 640" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, sans-serif">${DEFS}
      <!-- hot shoe + pop-up flash from behind -->
      <rect x="255" y="36" width="100" height="28" rx="5" fill="#b5b5b2" stroke="#8f8f8c"/>
      <g id="backFlashUp" style="display:none">
        <rect x="118" y="-26" width="120" height="64" rx="8" fill="url(#plateSoft)" stroke="#9a9a97"/>
        <rect x="138" y="-12" width="80" height="30" rx="4" fill="#fff8e0" stroke="#c9b96a"/>
      </g>
      <!-- silver top plate, rear face -->
      <rect x="55" y="58" width="890" height="92" rx="16" fill="url(#plateG)" stroke="#96968f" stroke-width="1.5" filter="url(#softSh)"/>
      <g id="svgFlashBtn" class="svg-press svg-target">
        <circle cx="205" cy="104" r="15" fill="url(#domeG)" stroke="#9a9a97"/>
        <path d="M205 95 l-6 10 h5 l-4 9 9 -12 h-5 l5 -7 z" fill="#3c3c3a"/>
      </g>
      <!-- mode dial + power lever + rear dial peeking over the top edge -->
      <path d="M460 58 a 55 55 0 0 1 110 0 z" fill="#c8c8c5" stroke="#9a9a97"/>
      ${knurl(515, 58, 54, 5).replace('stroke-dasharray', 'clip-path="inset(0 0 50% 0)" stroke-dasharray')}
      <rect x="612" y="40" width="12" height="22" rx="4" fill="#d5d5d2" stroke="#9a9a97"/>
      <g id="rearDialBack">
        <rect x="770" y="42" width="150" height="20" rx="8" fill="#c8c8c5" stroke="#9a9a97"/>
        <g>${[...Array(16)].map((_, i) => `<rect x="${778 + i * 8.6}" y="45" width="2.5" height="14" fill="#9a9a97"/>`).join('')}</g>
      </g>
      <g transform="translate(838,120)" opacity=".9">
        <rect x="0" y="-8" width="16" height="12" rx="2" fill="none" stroke="#2b6cb0" stroke-width="1.4"/>
        <circle cx="30" cy="-2" r="6" fill="none" stroke="#2b6cb0" stroke-width="1.4"/>
        <path d="M34 2 l6 6" stroke="#2b6cb0" stroke-width="1.6"/>
      </g>
      <!-- black leatherette body -->
      <rect x="55" y="148" width="890" height="452" rx="20" fill="url(#leather)" stroke="#151517" stroke-width="1.5"/>
      <!-- thumb rest -->
      <path d="M690 156 h190 a12 12 0 0 1 12 12 v34 q-108 22 -202 6 z" fill="#2c2c30" stroke="#3d3d42"/>
      <!-- the tilting screen: SVG frame; live contents are the HTML overlay -->
      <g id="svgScreen" class="svg-target">
        <rect id="screenFrame" x="62" y="168" width="600" height="406" rx="10" fill="#0c0d10" stroke="#2a2a2e" stroke-width="2"/>
      </g>
      <!-- right-hand control strip -->
      ${btn('svgAelBtn', 806, 262, 'AEL', 16)}
      ${btn('svgMenuBtn', 756, 318, 'MENU', 17)}
      ${btn('svgInfoBtn', 855, 318, 'INFO', 17)}
      ${pad}
      ${btn('svgEraseBtn', 760, 512, '🗑', 15)}
      ${btn('svgPlayBtn', 852, 512, '▶', 15)}
      <circle cx="806" cy="540" r="3.5" fill="#e0762e" id="chargeLamp"/>
      <text x="806" y="558" text-anchor="middle" font-size="8" fill="#7a7a78">CHARGE</text>
      <!-- connector door -->
      <rect x="930" y="240" width="14" height="150" rx="6" fill="#2c2c30" stroke="#3d3d42"/>
      <text x="500" y="628" text-anchor="middle" font-size="12.5" fill="var(--ink-3)">back — press the real buttons; the screen tilts with the ⌃ ⌄ handles</text>
    </svg>`;
  }

  // ============================================================
  // FRONT VIEW — mount, lens, and the profile control switch
  // ============================================================
  function frontSVG() {
    return `<svg viewBox="0 0 1000 640" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, sans-serif">${DEFS}
      <!-- strap lugs -->
      <path d="M52 205 l-16 10 16 10 z" fill="#b9b9b6" stroke="#8f8f8c"/>
      <path d="M948 205 l16 10 -16 10 z" fill="#b9b9b6" stroke="#8f8f8c"/>
      <!-- silver top plate, front face (shutter side = viewer's LEFT) -->
      <rect x="58" y="88" width="884" height="92" rx="16" fill="url(#plateG)" stroke="#96968f" stroke-width="1.5" filter="url(#softSh)"/>
      <path d="M118 88 a 52 52 0 0 1 104 0 z" fill="#c8c8c5" stroke="#9a9a97"/>
      <circle cx="352" cy="136" r="9" fill="#1a1310" stroke="#9a9a97" stroke-width="1.5" id="svgAfLamp"/>
      <rect x="790" y="100" width="120" height="68" rx="10" fill="url(#plateSoft)" stroke="#9a9a97"/>
      <!-- leatherette front -->
      <rect x="58" y="178" width="884" height="382" rx="20" fill="url(#leather)" stroke="#151517" stroke-width="1.5"/>
      <rect x="58" y="548" width="884" height="34" rx="12" fill="url(#plateSoft)" stroke="#96968f"/>
      <!-- lens mount + mounted lens -->
      <g id="svgLensMount" class="svg-target">
        <circle cx="480" cy="372" r="158" fill="#1a1a1d" stroke="#0c0c0e" stroke-width="3"/>
        <circle cx="480" cy="372" r="146" fill="url(#plateSoft)" stroke="#8f8f8c" stroke-width="2"/>
        <circle cx="480" cy="230" r="6" fill="#c8362e"/>
      </g>
      <g id="frontLens"></g>
      <!-- lens release button (viewer's right of the mount) -->
      <g id="svgLensRelease" class="svg-press svg-target">
        <circle cx="672" cy="430" r="16" fill="url(#domeG)" stroke="#9a9a97"/>
      </g>
      <!-- PROFILE CONTROL switch — low on the grip side (viewer's left) -->
      <g id="svgProfileLever" class="svg-press svg-target">
        <text x="152" y="446" font-size="10" fill="#a9a9a6" font-weight="600">|</text>
        <text x="96" y="530" font-size="9.5" fill="#a9a9a6" font-weight="600">COLOR/MONO</text>
        <circle cx="170" cy="490" r="34" fill="url(#dialFace)" stroke="#9a9a97" stroke-width="1.5" filter="url(#softSh)"/>
        ${knurl(170, 490, 34, 4)}
        <rect id="profileTab" x="164" y="460" width="12" height="60" rx="6" fill="#d5d5d2" stroke="#9a9a97" transform="rotate(0 170 490)"/>
      </g>
      <text x="500" y="628" text-anchor="middle" font-size="12.5" fill="var(--ink-3)">front — flick the profile switch; the little red dot marks where a lens locks in</text>
    </svg>`;
  }

  // lenses as seen on the front mount / from the top
  // 46mm accessories (filter ring, screw-in hood) draw over the primes only
  function accessoryFront(S, r) {
    let out = '';
    if (S.hood) out += `<circle cx="480" cy="372" r="${r + 26}" fill="none" stroke="#111114" stroke-width="30"/>
      <circle cx="480" cy="372" r="${r + 12}" fill="none" stroke="#2a2a2e" stroke-width="3"/>
      <text x="480" y="${372 - r - 30}" text-anchor="middle" font-size="9" fill="#8a8a88" letter-spacing="2">HOOD</text>`;
    if (S.filter !== 'none') out += `<circle cx="480" cy="372" r="${r + 4}" fill="none" stroke="#c9c9c6" stroke-width="7"/>
      <circle cx="480" cy="372" r="${r - 2}" fill="${S.filter === 'cpl' ? 'rgba(90,110,160,.35)' : 'rgba(255,235,220,.22)'}"/>
      <text x="480" y="${372 + r + 22}" text-anchor="middle" font-size="9" fill="#c9c9c6" letter-spacing="2">${S.filter === 'cpl' ? 'CPL 46mm · turn the ring' : 'DIFFUSION ¼ 46mm'}</text>`;
    return out;
  }
  function lensFront(id, S) {
    if (id === 'lens25') return `
      <circle cx="480" cy="372" r="124" fill="#141416" stroke="#0a0a0c" stroke-width="3"/>
      <circle cx="480" cy="372" r="117" fill="none" stroke="#3a3a3e" stroke-width="12" stroke-dasharray="3 3.4"/>
      <circle cx="480" cy="372" r="100" fill="#0c0d12" stroke="#26262a" stroke-width="2"/>
      <circle cx="480" cy="372" r="62" fill="url(#glassG)"/>
      <circle cx="458" cy="350" r="16" fill="#8fa3c8" opacity=".25"/>
      <circle cx="480" cy="372" r="8" fill="#c8362e" opacity=".85"/>
      <text x="480" y="507" text-anchor="middle" font-size="11" fill="#b9b9b6" font-weight="600">25mm 1:1.4</text>
      ${accessoryFront(S, 100)}`;
    if (id === 'lens17') return `
      <circle cx="480" cy="372" r="118" fill="#141416" stroke="#0a0a0c" stroke-width="3"/>
      <circle cx="480" cy="372" r="112" fill="none" stroke="#3a3a3e" stroke-width="10" stroke-dasharray="3 3.4"/>
      <g id="svgClutch" class="svg-press"><circle cx="480" cy="372" r="96" fill="none" stroke="#28282c" stroke-width="14"/></g>
      <circle cx="480" cy="372" r="78" fill="#0c0d12" stroke="#26262a" stroke-width="2"/>
      <circle cx="480" cy="372" r="52" fill="url(#glassG)"/>
      <circle cx="462" cy="352" r="14" fill="#8fa3c8" opacity=".25"/>
      <text x="480" y="500" text-anchor="middle" font-size="11" fill="#b9b9b6" font-weight="600">17mm 1:1.8</text>
      ${accessoryFront(S, 78)}`;
    if (id === 'lens40150') return `
      <circle cx="480" cy="372" r="132" fill="#141416" stroke="#0a0a0c" stroke-width="3"/>
      <circle cx="480" cy="372" r="124" fill="none" stroke="#3a3a3e" stroke-width="16" stroke-dasharray="4 4"/>
      <circle cx="480" cy="372" r="100" fill="#101014" stroke="#26262a" stroke-width="2"/>
      <circle cx="480" cy="372" r="64" fill="url(#glassG)"/>
      <circle cx="458" cy="348" r="17" fill="#8fa3c8" opacity=".25"/>
      <text x="480" y="500" text-anchor="middle" font-size="11" fill="#b9b9b6" font-weight="600">40-150mm 1:4-5.6 R  ·  0.9m/2.95ft-∞</text>`;
    return `
      <circle cx="480" cy="372" r="104" fill="#1b1b1e" stroke="#0a0a0c" stroke-width="3"/>
      <circle cx="480" cy="372" r="40" fill="url(#glassG)"/>
      <circle cx="470" cy="360" r="9" fill="#8fa3c8" opacity=".3"/>
      <path d="M400 452 A 104 104 0 0 0 560 452" fill="none" stroke="#0e0e10" stroke-width="16" stroke-linecap="round"/>
      ${[0, 1, 2, 3].map(i => `<circle cx="${418 + i * 42}" cy="${470 - Math.abs(1.5 - i) * -0 + (i === 0 ? -6 : i === 3 ? -6 : 2)}" r="2.5" fill="#5a5a5e"/>`).join('')}
      <g id="svgFishLever" class="svg-grab">
        <circle id="fishKnob" cx="418" cy="464" r="11" fill="#d5d5d2" stroke="#9a9a97" stroke-width="1.5"/>
      </g>
      <text x="480" y="512" text-anchor="middle" font-size="10.5" fill="#b9b9b6" font-weight="600">FISH-EYE BODY CAP 9mm 1:8.0 · lever: closed | ∞ | pan | 0.2m</text>`;
  }
  function lensTop(id, S) {
    const hood = S && S.hood && (id === 'lens17' || id === 'lens25')
      ? `<rect x="330" y="${id === 'lens25' ? 12 : 36}" width="200" height="30" rx="8" fill="#0e0e10"/>` : '';
    if (id === 'lens25') return `${hood}<rect x="340" y="40" width="180" height="114" rx="12" fill="#141416" stroke="#0a0a0c"/>
      <rect x="340" y="58" width="180" height="22" fill="#26262a"/>`;
    if (id === 'lens17') return `${hood}<rect x="345" y="62" width="170" height="92" rx="12" fill="#141416" stroke="#0a0a0c"/>
      <rect x="345" y="76" width="170" height="16" fill="#26262a"/>`;
    if (id === 'lens40150') return `<rect x="330" y="8" width="200" height="146" rx="14" fill="#141416" stroke="#0a0a0c"/>
      <rect x="330" y="30" width="200" height="34" fill="#26262a"/><rect x="330" y="96" width="200" height="20" fill="#202024"/>`;
    return `<rect x="368" y="126" width="124" height="28" rx="8" fill="#1b1b1e" stroke="#0a0a0c"/>`;
  }

  // ============================================================
  // interactions
  // ============================================================
  function angleAt(el, ev, cx, cy) {
    const r = el.getBoundingClientRect();
    const vb = el.viewBox.baseVal;
    const x = (ev.clientX - r.left) / r.width * vb.width;
    const y = (ev.clientY - r.top) / r.height * vb.height;
    return Math.atan2(y - cy, x - cx) * 180 / Math.PI;
  }

  function wireModeDial(svg) {
    const g = svg.querySelector('#svgModeDial');
    const rotor = svg.querySelector('#dialRotor');
    let startA = 0, startRot = 0, lastDetent = 0, moved = false, downLabel = null;
    const apply = a => rotor.setAttribute('transform', `rotate(${a} 505 240)`);
    const detentOf = a => ((Math.round(-a / 36) % 10) + 10) % 10;

    g.addEventListener('pointerdown', ev => {
      ev.preventDefault();
      g.setPointerCapture(ev.pointerId);
      dragging = true; moved = false;
      downLabel = ev.target.closest('.dial-label');
      g.classList.add('dragging');
      startA = angleAt(svg, ev, 505, 240);
      startRot = dialAngle;
      lastDetent = detentOf(dialAngle);
    });
    g.addEventListener('pointermove', ev => {
      if (!dragging) return;
      const a = angleAt(svg, ev, 505, 240);
      let d = a - startA;
      dialAngle = startRot + d;
      moved = moved || Math.abs(d) > 3;
      apply(dialAngle);
      const det = detentOf(dialAngle);
      if (det !== lastDetent) { lastDetent = det; HUD.tickSound(1500, .06); }
    });
    const finish = () => {
      if (!dragging) return;
      dragging = false;
      g.classList.remove('dragging');
      if (!moved && downLabel) { setDial(downLabel.dataset.mode, true); Lessons.onDialMode(downLabel.dataset.mode); return; }
      const det = detentOf(dialAngle);
      snapTo(-det * 36);
      Sim.setState({ mode: MODES[det] });
      Lessons.onDialMode(MODES[det]);
    };
    g.addEventListener('pointerup', finish);
    g.addEventListener('pointercancel', finish);
    g.addEventListener('wheel', ev => {
      ev.preventDefault();
      const cur = MODES.indexOf(Sim.getState().mode);
      const nxt = (cur + (ev.deltaY > 0 ? 1 : -1) + 10) % 10;
      setDial(MODES[nxt], true);
    }, { passive: false });
  }

  function snapTo(target, done) {
    cancelAnimationFrame(dialAnim);
    const rotor = document.querySelector('#dialRotor');
    if (!rotor) return;
    // shortest path
    let from = dialAngle;
    let delta = ((target - from) % 360 + 540) % 360 - 180;
    const t0 = performance.now();
    const step = now => {
      const p = Math.min(1, (now - t0) / 260);
      const e = 1 - Math.pow(1 - p, 3);          // ease-out with a hint of settle
      const wob = p < 1 ? Math.sin(p * Math.PI * 2.5) * (1 - p) * 2.2 : 0;
      dialAngle = from + delta * e + wob;
      rotor.setAttribute('transform', `rotate(${dialAngle} 505 240)`);
      if (p < 1) dialAnim = requestAnimationFrame(step);
      else { dialAngle = target; dialAnim = null; if (done) done(); }
    };
    dialAnim = requestAnimationFrame(step);
  }

  function setDial(mode, animate) {
    const i = MODES.indexOf(mode);
    if (i < 0) return;
    if (Sim.getState().mode !== mode) Sim.setState({ mode });
    HUD.tickSound(1500, .05);
    if (animate) snapTo(-i * 36);
    else {
      dialAngle = -i * 36;
      const rotor = document.querySelector('#dialRotor');
      if (rotor) rotor.setAttribute('transform', `rotate(${dialAngle} 505 240)`);
    }
  }

  // twin control dials: drag around the centre or scroll = detents
  function wireSpinDial(svg, groupId, rotorId, cx, cy, which) {
    const g = svg.querySelector('#' + groupId);
    const rotor = svg.querySelector('#' + rotorId);
    let vis = 0, dragOn = false, lastA = 0, acc = 0;
    const spin = d => { vis += d * 18; rotor.setAttribute('transform', `rotate(${vis} ${cx} ${cy})`); };
    g.addEventListener('pointerdown', ev => {
      if (ev.target.closest('#svgShutterBtn')) return;
      ev.preventDefault();
      g.setPointerCapture(ev.pointerId);
      dragOn = true; acc = 0;
      lastA = angleAt(svg, ev, cx, cy);
      g.classList.add('dragging');
    });
    g.addEventListener('pointermove', ev => {
      if (!dragOn) return;
      const a = angleAt(svg, ev, cx, cy);
      let d = ((a - lastA) % 360 + 540) % 360 - 180;
      lastA = a; acc += d;
      while (acc > 22) { acc -= 22; HUD.dialTurn(which, 1); spin(1); }
      while (acc < -22) { acc += 22; HUD.dialTurn(which, -1); spin(-1); }
    });
    const up = () => { dragOn = false; g.classList.remove('dragging'); };
    g.addEventListener('pointerup', up);
    g.addEventListener('pointercancel', up);
    g.addEventListener('wheel', ev => {
      ev.preventDefault();
      const d = ev.deltaY > 0 ? 1 : -1;
      HUD.dialTurn(which, d); spin(d);
    }, { passive: false });
  }

  function press(el, fn) {
    if (!el) return;
    el.addEventListener('pointerdown', ev => {
      ev.preventDefault();
      el.style.transform = 'translateY(1.5px)';
      setTimeout(() => { el.style.transform = ''; }, 130);
      fn(ev);
    });
  }

  let powered = true;
  function guardPower() {
    if (powered) return true;
    HUD.toast('Nothing happens — the camera is OFF. Flick the ON/OFF lever (top plate, by the mode dial).');
    return false;
  }

  function wireTop(svg) {
    wireModeDial(svg);
    wireSpinDial(svg, 'svgFrontDial', 'frontDialRotor', 720, 185, 'front');
    wireSpinDial(svg, 'svgRearDial', 'rearDialRotor', 845, 302, 'rear');
    press(svg.querySelector('#svgShutterBtn'), () => guardPower() && HUD.shutterPress());
    press(svg.querySelector('#svgOnOff'), () => {
      powered = !powered;
      document.body.classList.toggle('cam-off', !powered);
      svg.querySelector('#onoffTab').setAttribute('transform', `rotate(${powered ? 35 : -35} 625 288)`);
      HUD.toast(powered ? 'Power ON.' : 'Power OFF.');
      HUD.tickSound(powered ? 1200 : 500, .07);
    });
    press(svg.querySelector('#svgShortcutBtn'), () => guardPower() && Screen.shortcut());
    press(svg.querySelector('#svgMovieBtn'), () => guardPower() &&
      HUD.toast('◉ REC — this button records video from ANY dial position. In playback it turns into the share-to-phone button (that’s the blue icon beside it).', 5200));
    press(svg.querySelector('#svgFlashDoor'), () =>
      HUD.toast('That flat door is the flash, folded flat. Its release button is on the BACK, top-left — the little ⚡ button.', 4600));
    press(svg.querySelector('#svgHotShoe'), () =>
      HUD.toast('Hot shoe — slide-in mount for a bigger flash or microphone. The two little slots beside it are the stereo mics.', 4200));
  }

  function wireBack(svg) {
    press(svg.querySelector('#svgFlashBtn'), () => {
      if (!guardPower()) return;
      const S = Sim.getState();
      Sim.setState({ flashUp: !S.flashUp });
      svg.querySelector('#backFlashUp').style.display = Sim.getState().flashUp ? '' : 'none';
      const own = Rules.ownership(Sim.getState(), Sim.getResolved()).flash;
      HUD.toast(Sim.getState().flashUp
        ? (own.who === 'yours' ? 'Pop — flash up. It’s tiny (GN 5.4): a few metres of reach, synced at 1/250s or slower.' : 'Flash is up, but: ' + own.why)
        : 'Flash pushed back down.', 5200);
    });
    press(svg.querySelector('#svgMenuBtn'), () => guardPower() && Screen.menu());
    press(svg.querySelector('#svgInfoBtn'), () => guardPower() && Screen.info());
    press(svg.querySelector('#svgAelBtn'), () => guardPower() &&
      HUD.toast('AEL/AFL — freezes the exposure reading (and/or focus) while you recompose. In playback it protects a photo instead.', 4600));
    press(svg.querySelector('#svgPlayBtn'), () => guardPower() && Screen.playback());
    press(svg.querySelector('#svgEraseBtn'), () => guardPower() &&
      HUD.toast('🗑 Delete — works in playback. The camera always asks Yes/No first, so one press never loses a photo.', 4200));
    press(svg.querySelector('#svgPad_up'), () => guardPower() && Screen.padISO());
    press(svg.querySelector('#svgPad_right'), () => guardPower() && Screen.padFlash());
    press(svg.querySelector('#svgPad_down'), () => guardPower() && Screen.padDrive());
    press(svg.querySelector('#svgPad_left'), () => guardPower() && Screen.padAF());
    press(svg.querySelector('#svgPad_ok'), () => guardPower() && Screen.ok());
  }

  function wireFront(svg) {
    press(svg.querySelector('#svgProfileLever'), () => {
      if (!guardPower()) return;
      const S = Sim.getState();
      const on = !S.leverOn;
      Sim.setState({ leverOn: on });
      svg.querySelector('#profileTab').setAttribute('transform', `rotate(${on ? 40 : 0} 170 490)`);
      HUD.tickSound(1100, .07);
      const own = Rules.ownership(Sim.getState(), Sim.getResolved()).profile;
      if (own.who !== 'yours') HUD.toast('Flick… nothing. ' + own.why, 5600);
      else if (on) {
        HUD.armProfilePick();
        HUD.toast('COLOR/MONO engaged — for the next few seconds the rear dial cycles the colour/mono recipes. Spin it and watch the scene.', 5200);
      } else HUD.toast('Back to “|” — normal Picture Mode rendering.', 5200);
    });
    press(svg.querySelector('#svgLensRelease'), () =>
      HUD.toast('Lens release — hold it and twist the lens toward this button to unmount. (Swap lenses with the cards under the simulator.)', 4600));
    press(svg.querySelector('#svgLensMount'), () => {});
  }

  // fisheye lever on the front view mirrors the slider under the simulator
  function wireFishLever(svg) {
    const knob = svg.querySelector('#fishKnob');
    if (!knob) return;
    const POS = ['closed', 'inf', 'pan', 'close'];
    const XS = [418, 460, 502, 544];
    const g = svg.querySelector('#svgFishLever');
    const setP = i => {
      knob.setAttribute('cx', XS[i]);
      Sim.setState({ fishLever: POS[i] });
      const inp = document.querySelector('#fishInput');
      if (inp) { inp.value = i; inp.dispatchEvent(new Event('input')); }
      HUD.tickSound(900, .06);
    };
    g.addEventListener('pointerdown', ev => {
      g.setPointerCapture(ev.pointerId);
      const move = e => {
        const r = svg.getBoundingClientRect();
        const x = (e.clientX - r.left) / r.width * 1000;
        let best = 0;
        XS.forEach((xx, i) => { if (Math.abs(x - xx) < Math.abs(x - XS[best])) best = i; });
        if (XS[best] !== +knob.getAttribute('cx')) setP(best);
      };
      move(ev);
      g.addEventListener('pointermove', move);
      g.addEventListener('pointerup', () => g.removeEventListener('pointermove', move), { once: true });
    });
  }

  // ============================================================
  // mount + sync
  // ============================================================
  function mount(frontEl, topEl, backEl) {
    frontHost = frontEl; topHost = topEl; backHost = backEl;
    topEl.innerHTML = topSVG();
    backEl.innerHTML = backSVG();
    frontEl.innerHTML = frontSVG();
    wireTop(topEl.querySelector('svg'));
    wireBack(backEl.querySelector('svg'));
    wireFront(frontEl.querySelector('svg'));
    Screen.mount(backEl);
    syncLens(Sim.getState());
  }

  let curLens = null;
  function syncLens(S) {
    const id = S.lens;
    const key = id + '|' + S.filter + '|' + S.hood;
    if (key === curLens) return;
    curLens = key;
    frontHost.querySelector('#frontLens').innerHTML = lensFront(id, S);
    topHost.querySelector('#topLens').innerHTML = lensTop(id, S);
    const fsvg = frontHost.querySelector('svg');
    wireFishLever(fsvg);
    const clutch = fsvg.querySelector('#svgClutch');
    if (clutch) press(clutch, () =>
      HUD.toast('This ring is the 17mm’s secret: PULL IT BACK and a distance scale appears — instant manual “zone focus”, the classic street trick. Push forward for autofocus.', 6200));
  }

  function sync(S, R) {
    if (!dragging) {
      const i = MODES.indexOf(S.mode);
      if (i >= 0 && Math.abs(((dialAngle - (-i * 36)) % 360)) > 0.5 && !dialAnim) {
        const rotor = document.querySelector('#dialRotor');
        dialAngle = -i * 36;
        if (rotor) rotor.setAttribute('transform', `rotate(${dialAngle} 505 240)`);
      }
    }
    syncLens(S);
    const tab = document.querySelector('#profileTab');
    if (tab) tab.setAttribute('transform', `rotate(${S.leverOn ? 40 : 0} 170 490)`);
    const fUp = document.querySelector('#backFlashUp');
    if (fUp) fUp.style.display = S.flashUp ? '' : 'none';
    Screen.sync(S, R, powered);
  }

  return { mount, sync, setDial, MODES, isPowered: () => powered };
})();
