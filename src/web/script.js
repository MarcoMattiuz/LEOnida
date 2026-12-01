const globeStatus = document.getElementById("globe-status");
const satelliteStatus = document.getElementById("satellite-status");
const showLinks = document.getElementById("show-links");
const linkStatus = document.getElementById("link-status");
const showOrbits = document.getElementById("show-orbits");
const orbitStatus = document.getElementById("orbit-status");
const advanceButton = document.getElementById("advance-scenario");
const advanceStatus = document.getElementById("advance-status");
const unavailableLinks = "Collegamenti non disponibili.";
const unavailableOrbits = "Orbite non disponibili.";
const sudoForAdvance = "Per avanzare, avvia il server web con sudo.";

function createLineLayer(paths, lineColor, width) {
    const polylines = new Cesium.PolylineCollection();
    const color = Cesium.Color.fromCssColorString(lineColor).withAlpha(0.7);
    for (const positions of paths) {
        polylines.add({
            positions,
            width,
            material: Cesium.Material.fromType(Cesium.Material.ColorType, { color }),
        });
    }

    return polylines;
}

function attachLineLayer(scene, geometry, { primitive, text }, checkbox, status) {
    status.textContent = text;
    checkbox.disabled = !primitive;
    checkbox.onchange = null;
    if (!primitive) return;

    primitive.show = checkbox.checked;
    geometry.add(primitive);
    checkbox.onchange = () => {
        primitive.show = checkbox.checked;
        scene.requestRender();
    };
}

function createLinkLayer(links, positions) {
    if (!Array.isArray(links)) {
        return { text: unavailableLinks };
    }
    if (links.length === 0) {
        return { text: "Nessun collegamento attivo." };
    }

    const paths = [];
    for (const [first, second] of links) {
        const start = positions.get(first);
        const end = positions.get(second);
        if (start && end && !Cesium.Cartesian3.equals(start, end)) {
            // In 3D la collezione collega direttamente i due estremi cartesiani.
            paths.push([start, end]);
        }
    }

    const count = paths.length;
    if (count === 0) {
        return { text: unavailableLinks };
    }

    return {
        primitive: createLineLayer(paths, "#59d7e2", 1.5),
        text: `${count} ${count === 1 ? "collegamento" : "collegamenti"}`,
    };
}

function createOrbitLayer(orbits) {
    if (!Array.isArray(orbits)) {
        return { text: unavailableOrbits };
    }

    const paths = orbits
        .filter((samples) => Array.isArray(samples) && samples.length >= 2)
        .map((samples) => samples.map((position) => new Cesium.Cartesian3(...position)));
    const count = paths.length;
    if (count === 0) {
        return { text: "Nessuna orbita da mostrare." };
    }

    return {
        primitive: createLineLayer(paths, "#c7a6ff", 2.25),
        text: `${count} ${count === 1 ? "orbita" : "orbite"}`,
    };
}

function drawSnapshot(scene, geometry, { epoch_utc, satellites, links, orbits }) {
    const points = new Cesium.PointPrimitiveCollection();
    const positions = new Map();
    const color = Cesium.Color.fromCssColorString("#ffd469");
    const outlineColor = Cesium.Color.fromCssColorString("#101923");
    for (const satellite of satellites) {
        // Cesium usa coordinate cartesiane solidali con la Terra, in metri.
        const position = new Cesium.Cartesian3(...satellite.position_ecef_m);
        positions.set(satellite.norad_id, position);
        points.add({
            id: satellite.norad_id,
            position,
            color,
            outlineColor,
            outlineWidth: 1,
            pixelSize: 8,
        });
    }

    const linkLayer = createLinkLayer(links, positions);
    const orbitLayer = createOrbitLayer(orbits);
    geometry.removeAll();
    geometry.add(points);
    attachLineLayer(scene, geometry, linkLayer, showLinks, linkStatus);
    attachLineLayer(scene, geometry, orbitLayer, showOrbits, orbitStatus);

    const epoch = new Date(epoch_utc).toLocaleString("it-IT", { timeZone: "UTC" });
    const count = satellites.length;
    satelliteStatus.textContent = `${count} ${count === 1 ? "satellite" : "satelliti"} · ${epoch} UTC`;
    scene.requestRender();
}

async function showSatellites(scene) {
    const response = await fetch("/api/satellites");
    if (!response.ok) {
        throw new Error(`Impossibile caricare le posizioni (HTTP ${response.status}).`);
    }

    const geometry = scene.primitives.add(new Cesium.PrimitiveCollection());
    let currentEpoch;
    let canAdvance;
    function display(snapshot, message = "") {
        drawSnapshot(scene, geometry, snapshot);
        currentEpoch = snapshot.epoch_utc;
        canAdvance = snapshot.can_advance === true;
        const unavailable = snapshot.can_advance === false
            ? sudoForAdvance
            : "Riavvia il server web per abilitare l’avanzamento.";
        advanceStatus.textContent = canAdvance ? message : unavailable;
    }

    display(await response.json());
    advanceButton.disabled = !canAdvance;
    advanceButton.addEventListener("click", async () => {
        if (advanceButton.disabled) return;
        advanceButton.disabled = true;
        advanceButton.setAttribute("aria-busy", "true");
        advanceStatus.textContent = "Avanzamento in corso…";

        try {
            const next = await fetch("/api/advance", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ epoch_utc: currentEpoch }),
            });
            if (!next.ok && next.status !== 409) {
                const failure = await next.json().catch(() => null);
                advanceStatus.textContent = failure?.error || `Avanzamento non riuscito (HTTP ${next.status}).`;
                return;
            }

            const message = next.status === 409
                ? "L’istante è cambiato. Vista sincronizzata."
                : "Scenario avanzato di 12 ore.";
            display(await next.json(), message);
        } catch (error) {
            advanceStatus.textContent = "Impossibile aggiornare lo scenario.";
            console.error(error);
        } finally {
            advanceButton.removeAttribute("aria-busy");
            advanceButton.disabled = !canAdvance;
        }
    });
}

async function showGlobe() {
    const imagery = await Cesium.TileMapServiceImageryProvider.fromUrl(
        Cesium.buildModuleUrl("Assets/Textures/NaturalEarthII"),
        { credit: "Natural Earth" },
    );

    const viewer = new Cesium.Viewer("globe", {
        baseLayer: new Cesium.ImageryLayer(imagery),
        baseLayerPicker: false,
        terrainProvider: new Cesium.EllipsoidTerrainProvider(),
        geocoder: false,
        homeButton: false,
        sceneModePicker: false,
        navigationHelpButton: false,
        fullscreenButton: false,
        selectionIndicator: false,
        infoBox: false,
        animation: false,
        timeline: false,
        skyBox: false,
        requestRenderMode: true,
        maximumRenderTimeChange: Infinity,
    });

    viewer.scene.backgroundColor = Cesium.Color.fromCssColorString("#060d16");
    viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString("#122741");
    viewer.scene.globe.depthTestAgainstTerrain = true;
    viewer.camera.setView({
        destination: Cesium.Cartesian3.fromDegrees(-103, 0, 20_000_000),
    });

    globeStatus.hidden = true;
    satelliteStatus.hidden = false;
    showSatellites(viewer.scene).catch((error) => {
        satelliteStatus.textContent = "Posizioni dei satelliti non disponibili.";
        advanceStatus.textContent = "Avanzamento non disponibile.";
        linkStatus.textContent = unavailableLinks;
        orbitStatus.textContent = unavailableOrbits;
        console.error(error);
    });
}

showGlobe().catch((error) => {
    globeStatus.textContent = "Impossibile caricare il globo CesiumJS.";
    advanceStatus.textContent = "Avanzamento non disponibile.";
    linkStatus.textContent = unavailableLinks;
    orbitStatus.textContent = unavailableOrbits;
    console.error(error);
});
