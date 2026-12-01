import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const GLOBE_RADIUS = 100;
const UP_VEC = new THREE.Vector3(0, 1, 0);

const container = document.getElementById("globe-container");
const form = document.getElementById("controls-form");
const inputN = document.getElementById("input-n");
const inputAlt = document.getElementById("input-alt");
const inputElev = document.getElementById("input-elev");
const inputOpt = document.getElementById("input-opt");
const inputCircles = document.getElementById("input-circles");
const inputAutoRotate = document.getElementById("input-autorotate");
const btnGenerate = document.getElementById("btn-generate");
const statusEl = document.getElementById("status");
const gwDetailsEl = document.getElementById("gw-details");

// --- Setup Scena Three.js ---
const scene = new THREE.Scene();

const camera = new THREE.PerspectiveCamera(
  45,
  container.clientWidth / container.clientHeight,
  1,
  2000
);
camera.position.set(0, 80, 290);

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(container.clientWidth, container.clientHeight);
container.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.06;
controls.enablePan = false;
controls.minDistance = 135;
controls.maxDistance = 600;
controls.autoRotate = false;
controls.autoRotateSpeed = 0.6;

// Luci morbide per vedere bene tutti i continenti su ogni lato
scene.add(new THREE.AmbientLight(0xffffff, 1.35));
const dirLight = new THREE.DirectionalLight(0xffffff, 1.0);
dirLight.position.set(200, 120, 200);
scene.add(dirLight);

// --- Terra con texture continenti (nessuna API key richiesta) ---
const textureLoader = new THREE.TextureLoader();
const earthTexture = textureLoader.load(
  "https://unpkg.com/three-globe/example/img/earth-blue-marble.jpg"
);
const bumpTexture = textureLoader.load(
  "https://unpkg.com/three-globe/example/img/earth-topology.png"
);

const earthMesh = new THREE.Mesh(
  new THREE.SphereGeometry(GLOBE_RADIUS, 64, 64),
  new THREE.MeshPhongMaterial({
    map: earthTexture,
    bumpMap: bumpTexture,
    bumpScale: 1.5,
    specular: new THREE.Color(0x223344),
    shininess: 8,
  })
);
scene.add(earthMesh);

// Sottile alone atmosferico
const atmosphereMesh = new THREE.Mesh(
  new THREE.SphereGeometry(GLOBE_RADIUS * 1.015, 64, 64),
  new THREE.MeshBasicMaterial({
    color: 0x38bdf8,
    transparent: true,
    opacity: 0.08,
    side: THREE.BackSide,
  })
);
scene.add(atmosphereMesh);

// Gruppi per gateway e coni di copertura
const markersGroup = new THREE.Group();
const capsGroup = new THREE.Group();
scene.add(markersGroup);
scene.add(capsGroup);

// Converte lat/lon (gradi) in coordinate 3D allineate alla texture equirettangolare
function latLonToVec3(latDeg, lonDeg, radius) {
  const phi = THREE.MathUtils.degToRad(90 - latDeg);
  const theta = THREE.MathUtils.degToRad(lonDeg + 180);
  const x = -radius * Math.sin(phi) * Math.cos(theta);
  const z = radius * Math.sin(phi) * Math.sin(theta);
  const y = radius * Math.cos(phi);
  return new THREE.Vector3(x, y, z);
}

function clearGroup(group) {
  while (group.children.length > 0) {
    const obj = group.children.pop();
    if (obj.geometry) obj.geometry.dispose();
    if (obj.material) obj.material.dispose();
  }
}

function updateMetrics(m) {
  document.getElementById("m-cov").textContent = `${m.copertura_reale_pct}%`;
  document.getElementById("m-radius").textContent = `${m.raggio_copertura_km} km`;
  document.getElementById("m-slant").textContent = `${m.distanza_obliqua_km} km`;
  document.getElementById("m-lam").textContent = `${m.lam_deg}°`;
  document.getElementById("m-frac").textContent = `${m.frazione_terra_pct}%`;
}

function renderGateways(data) {
  clearGroup(markersGroup);
  clearGroup(capsGroup);

  const lamRad = THREE.MathUtils.degToRad(data.metrics.lam_deg);

  // Geometria condivisa per i marker dei gateway
  const markerGeo = new THREE.SphereGeometry(1.45, 16, 16);

  // Geometria della calotta sferica di copertura centrata sul polo +Y
  const capRadius = GLOBE_RADIUS * 1.005;
  const capGeo = new THREE.SphereGeometry(
    capRadius,
    36,
    12,
    0,
    Math.PI * 2,
    0,
    lamRad
  );

  // Anello di bordo della calotta sferica
  const ringPts = [];
  const ringRadius = capRadius * Math.sin(lamRad);
  const ringY = capRadius * Math.cos(lamRad);
  const segments = 48;
  for (let i = 0; i < segments; i++) {
    const a = (i / segments) * Math.PI * 2;
    ringPts.push(new THREE.Vector3(Math.cos(a) * ringRadius, ringY, Math.sin(a) * ringRadius));
  }
  const ringGeo = new THREE.BufferGeometry().setFromPoints(ringPts);

  data.gateways.forEach((gw) => {
    const pos = latLonToVec3(gw.lat, gw.lon, GLOBE_RADIUS * 1.012);
    const normal = pos.clone().normalize();

    // Marker arancione del gateway
    const markerMat = new THREE.MeshBasicMaterial({ color: 0xf59e0b });
    const marker = new THREE.Mesh(markerGeo, markerMat);
    marker.position.copy(pos);
    marker.userData = gw;
    markersGroup.add(marker);

    // Calotta di copertura 3D orientata lungo la normale del gateway
    const capMat = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.14,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const capMesh = new THREE.Mesh(capGeo, capMat);
    capMesh.quaternion.setFromUnitVectors(UP_VEC, normal);
    capsGroup.add(capMesh);

    // Bordo azzurro della calotta
    const ringMat = new THREE.LineBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.55,
    });
    const ring = new THREE.LineLoop(ringGeo, ringMat);
    ring.quaternion.setFromUnitVectors(UP_VEC, normal);
    capsGroup.add(ring);
  });

  capsGroup.visible = inputCircles.checked;
}

// --- Selezione gateway col click del mouse (Raycaster) ---
const raycaster = new THREE.Raycaster();
const mouse = new THREE.Vector2();
let selectedMarker = null;

renderer.domElement.addEventListener("click", (event) => {
  const rect = renderer.domElement.getBoundingClientRect();
  mouse.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
  mouse.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;

  raycaster.setFromCamera(mouse, camera);
  const hits = raycaster.intersectObjects(markersGroup.children, false);

  if (hits.length > 0) {
    if (selectedMarker) selectedMarker.material.color.setHex(0xf59e0b);
    selectedMarker = hits[0].object;
    selectedMarker.material.color.setHex(0x22c55e);

    const gw = selectedMarker.userData;
    gwDetailsEl.innerHTML =
      `ID:   <strong>${gw.id}</strong><br/>` +
      `Lat:  ${gw.lat}°<br/>` +
      `Lon:  ${gw.lon}°<br/>` +
      `ECEF: [${gw.pos_km.join(", ")}] km`;
  }
});

// --- Chiamata API ---
async function fetchAndRender(useStartupDefault = false) {
  btnGenerate.disabled = true;
  statusEl.textContent = "Calcolo posizioni in corso...";

  let url = "/api/gateways";
  if (!useStartupDefault) {
    const params = new URLSearchParams({
      n: inputN.value,
      alt: inputAlt.value,
      elev: inputElev.value,
      opt: inputOpt.checked ? "true" : "false",
    });
    url = `/api/gateways?${params.toString()}`;
  }

  try {
    const res = await fetch(url);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Errore dal server");

    selectedMarker = null;
    inputN.value = data.metrics.num_gateways;
    updateMetrics(data.metrics);
    renderGateways(data);
    statusEl.textContent = `Pronto: ${data.gateways.length} gateway sul globo.`;
  } catch (err) {
    statusEl.textContent = `Errore: ${err.message}`;
  } finally {
    btnGenerate.disabled = false;
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  fetchAndRender(false);
});

inputCircles.addEventListener("change", () => {
  capsGroup.visible = inputCircles.checked;
});

inputAutoRotate.addEventListener("change", () => {
  controls.autoRotate = inputAutoRotate.checked;
});

// Adattamento al ridimensionamento della finestra
window.addEventListener("resize", () => {
  camera.aspect = container.clientWidth / container.clientHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(container.clientWidth, container.clientHeight);
});

// Loop di rendering
function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}

animate();
// All'avvio carica direttamente il risultato calcolato da web_gw.py
fetchAndRender(true);