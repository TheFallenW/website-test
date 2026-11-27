// Eigene, schlichte Sensor-Zeichnungen (keine Produktfotos). Offizielle Bilder können in
// web/brand/ abgelegt werden (sensor-laser.png, sensor-capacitive.png, sensor-thermo.png)
// und ersetzen diese Zeichnungen automatisch.
"use strict";

const SENSOR_ART = {
  laser: `<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
    <defs><linearGradient id="lg1" x1="0" x2="1"><stop offset="0" stop-color="#8b8f95"/><stop offset=".55" stop-color="#c9ccd1"/><stop offset="1" stop-color="#7d8186"/></linearGradient></defs>
    <path d="M30 40 L18 60 M30 40 L42 60" stroke="#e3121c" stroke-width="1.2" opacity=".55"/>
    <rect x="12" y="8" width="36" height="28" rx="3" fill="url(#lg1)" stroke="#5f6368"/>
    <rect x="12" y="8" width="36" height="6" rx="3" fill="#6d7176"/>
    <rect x="17" y="30" width="9" height="7" rx="1.5" fill="#1f2328"/><rect x="34" y="30" width="9" height="7" rx="1.5" fill="#1f2328"/>
    <circle cx="21.5" cy="33.5" r="2" fill="#e3121c"/><circle cx="21.5" cy="33.5" r="4" fill="#e3121c" opacity=".25"/>
    <rect x="48" y="16" width="8" height="8" rx="1.5" fill="#4b4f54"/><path d="M56 20 h6" stroke="#4b4f54" stroke-width="3"/>
    <line x1="21.5" y1="37" x2="30" y2="58" stroke="#e3121c" stroke-width="1.8"/><circle cx="30" cy="58" r="2.4" fill="#e3121c"/>
  </svg>`,
  capacitive: `<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
    <defs><linearGradient id="cg1" x1="0" x2="1"><stop offset="0" stop-color="#9aa0a6"/><stop offset=".5" stop-color="#eceff1"/><stop offset="1" stop-color="#8a9096"/></linearGradient></defs>
    <rect x="36" y="10" width="24" height="30" rx="3" fill="#d9dce0" stroke="#7b8085"/>
    <rect x="40" y="15" width="16" height="6" rx="1" fill="#1f2328"/><circle cx="44" cy="31" r="2" fill="#2e9e4f"/><circle cx="51" cy="31" r="2" fill="#c4161c"/>
    <path d="M18 30 C18 20 30 22 36 24" fill="none" stroke="#3b3f44" stroke-width="2.5"/>
    <rect x="11" y="30" width="14" height="22" rx="2" fill="url(#cg1)" stroke="#6b7075"/>
    <rect x="9" y="50" width="18" height="5" rx="1.5" fill="#b8bdc2" stroke="#6b7075"/>
    <rect x="12" y="58" width="12" height="2" fill="#7b8085"/><path d="M6 61 h24" stroke="#4b4f54" stroke-width="2"/>
  </svg>`,
  thermo: `<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
    <defs><linearGradient id="tg1" x1="0" x2="1"><stop offset="0" stop-color="#9aa0a6"/><stop offset=".5" stop-color="#e6e9ec"/><stop offset="1" stop-color="#8a9096"/></linearGradient></defs>
    <rect x="22" y="22" width="38" height="32" rx="4" fill="#bfc3c8" stroke="#6b7075"/>
    <rect x="27" y="27" width="20" height="10" rx="1.5" fill="#1f2328"/><text x="37" y="35" font-family="monospace" font-size="7" fill="#ff6a3d" text-anchor="middle">29.4</text>
    <circle cx="30" cy="45" r="2.4" fill="#5f6368"/><circle cx="37" cy="45" r="2.4" fill="#5f6368"/><circle cx="44" cy="45" r="2.4" fill="#5f6368"/>
    <rect x="50" y="27" width="6" height="22" rx="1" fill="#a7acb1"/>
    <path d="M22 30 C12 30 14 18 10 16" fill="none" stroke="#3b3f44" stroke-width="2.5"/>
    <rect x="3" y="4" width="9" height="15" rx="2" fill="url(#tg1)" stroke="#6b7075" transform="rotate(-20 7 11)"/>
    <path d="M2 2 l-1 -1" stroke="#ea580c" stroke-width="2"/>
  </svg>`,
  calc: `<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
    <defs><linearGradient id="clg" x1="0" x2="1"><stop offset="0" stop-color="#8b8f95"/><stop offset=".55" stop-color="#c9ccd1"/><stop offset="1" stop-color="#7d8186"/></linearGradient></defs>
    <rect x="18" y="3" width="28" height="12" rx="2.5" fill="url(#clg)" stroke="#5f6368"/><rect x="18" y="49" width="28" height="12" rx="2.5" fill="url(#clg)" stroke="#5f6368"/>
    <line x1="32" y1="15" x2="32" y2="27" stroke="#e3121c" stroke-width="1.8"/><line x1="32" y1="49" x2="32" y2="37" stroke="#e3121c" stroke-width="1.8"/>
    <rect x="6" y="27" width="52" height="10" rx="1.5" fill="#d6d9dd" stroke="#7b8085"/>
    <path d="M60 25v14M58 25h4M58 39h4" stroke="#c4161c" stroke-width="1.6"/>
  </svg>`,
};
const BRAND_IMG = {};   // kind -> URL eines offiziellen Bildes in web/brand/, falls vorhanden

function sensorArt(kind) {
  if (BRAND_IMG[kind]) return `<img src="${BRAND_IMG[kind]}" alt="">`;
  return SENSOR_ART[kind] || SENSOR_ART.laser;
}

async function loadBrandAssets() {
  for (const kind of Object.keys(SENSOR_ART)) {
    for (const ext of ["png", "jpg", "svg"]) {
      const url = `/brand/sensor-${kind}.${ext}`;
      try { const r = await fetch(url, { method: "HEAD" }); if (r.ok) { BRAND_IMG[kind] = url; break; } } catch (e) { /* kein Bild */ }
    }
  }
  for (const ext of ["svg", "png"]) {
    try {
      const r = await fetch(`/brand/logo.${ext}`, { method: "HEAD" });
      if (r.ok) { const img = document.getElementById("brand-logo"); img.src = `/brand/logo.${ext}`; img.classList.remove("hidden"); break; }
    } catch (e) { /* kein Logo */ }
  }
}
