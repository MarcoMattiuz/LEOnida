<<<<<<< HEAD
const globeStatus = document.getElementById("globe-status");
const satelliteStatus = document.getElementById("satellite-status");
const showLinks = document.getElementById("show-links");
const linkStatus = document.getElementById("link-status");
const showOrbits = document.getElementById("show-orbits");
const orbitStatus = document.getElementById("orbit-status");
const configuration = document.getElementById("simulation-config");
const simulationFields = document.getElementById("simulation-fields");
const startInput = document.getElementById("simulation-start");
const endInput = document.getElementById("simulation-end");
const stepInput = document.getElementById("simulation-step");
const customStepField = document.getElementById("custom-step-field");
const customStepInput = document.getElementById("custom-step");
const playbackButton = document.getElementById("toggle-playback");
const timelineInput = document.getElementById("timeline-index");
const timelineTime = document.getElementById("timeline-time");
const timelineCount = document.getElementById("timeline-count");
const simulationMode = document.getElementById("simulation-mode");
const simulationStatus = document.getElementById("simulation-status");
const unavailableLinks = "Collegamenti non disponibili.";
const unavailableOrbits = "Orbite non disponibili.";
const sampleNumber = new Intl.NumberFormat("it-IT");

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
    if (status.textContent !== text) status.textContent = text;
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

function drawSnapshot(scene, geometry, { satellites, links, orbits }) {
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

    scene.requestRender();
}

function utcMilliseconds(iso) {
    return Date.parse(iso.replace(/(\.\d{3})\d+Z$/, "$1Z"));
}

function formattedUtc(iso, withMilliseconds) {
    const [day, clock] = new Date(utcMilliseconds(iso)).toISOString().split("T");
    const date = day.split("-").reverse().join("/");
    return `${date} ${clock.slice(0, withMilliseconds ? 12 : 8)} UTC`;
}

async function requestSnapshot(path, body) {
    const options = body === undefined ? { cache: "no-store" } : {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    };
    const response = await fetch(path, options).catch(() => {
        throw new Error("Impossibile raggiungere il server.");
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
        throw new Error(payload?.error || `Richiesta non riuscita (HTTP ${response.status}).`);
    }
    if (!payload?.timeline || !Array.isArray(payload.satellites)) {
        throw new Error("Il server non ha restituito lo stato della simulazione.");
    }
    return payload;
}

function showCustomStep() {
    const show = stepInput.value === "custom";
    customStepField.hidden = !show;
    customStepInput.disabled = !show;
}

function populateConfiguration(timeline) {
    startInput.value = new Date(utcMilliseconds(timeline.start_utc)).toISOString().slice(0, -1);
    endInput.value = new Date(utcMilliseconds(timeline.end_utc)).toISOString().slice(0, -1);
    const step = String(timeline.step_ms);
    stepInput.value = Array.from(stepInput.options).some((option) => option.value === step)
        ? step
        : "custom";
    customStepInput.value = step;
    showCustomStep();
}

function showStatus(message, isError = false) {
    if (simulationStatus.textContent !== message) {
        simulationStatus.textContent = message;
    }
    simulationStatus.dataset.error = String(isError);
}

async function showSimulation() {
    let scene;
    let geometry;
    let snapshot;
    let previewIndex = null;
    let busy = false;
    let pollFailed = false;
    let requestVersion = 0;
    let pollTimer;

    showGlobe().then((viewer) => {
        scene = viewer.scene;
        geometry = scene.primitives.add(new Cesium.PrimitiveCollection());
        if (snapshot) drawSnapshot(scene, geometry, snapshot);
    }).catch((error) => {
        globeStatus.textContent = "Impossibile caricare il globo CesiumJS.";
        linkStatus.textContent = unavailableLinks;
        orbitStatus.textContent = unavailableOrbits;
        console.error(error);
    });

    function updateControls() {
        const { timeline } = snapshot;
        const lastIndex = timeline.sample_count - 1;
        const start = utcMilliseconds(timeline.start_utc);
        const end = utcMilliseconds(timeline.end_utc);
        const index = previewIndex ?? timeline.index;
        const epoch = previewIndex === null ? snapshot.epoch_utc
            : new Date(Math.min(start + index * timeline.step_ms, end)).toISOString();
        const showMilliseconds = timeline.step_ms % 1000 !== 0 || start % 1000 !== 0 || end % 1000 !== 0;
        const clock = formattedUtc(epoch, showMilliseconds);
        const position = sampleNumber.format(index + 1);
        const count = sampleNumber.format(timeline.sample_count);

        simulationFields.disabled = busy;
        playbackButton.disabled = busy;
        playbackButton.textContent = timeline.playing ? "Pausa" : "Riproduci";
        timelineInput.disabled = busy || lastIndex === 0;
        timelineInput.max = lastIndex;
        timelineInput.value = index;
        timelineInput.setAttribute("aria-valuetext", `${clock}, campione ${position} di ${count}`);
        timelineTime.dateTime = epoch;
        timelineTime.textContent = clock;
        timelineCount.textContent = `${position} / ${count}`;
    }

    function display(next) {
        if (scene && next.epoch_utc !== snapshot?.epoch_utc) {
            drawSnapshot(scene, geometry, next);
        }
        snapshot = next;
        simulationMode.hidden = snapshot.can_advance !== false;
        const count = snapshot.satellites.length;
        const text = `${count} ${count === 1 ? "satellite" : "satelliti"}`;
        if (satelliteStatus.textContent !== text) satelliteStatus.textContent = text;
        satelliteStatus.hidden = false;
        updateControls();
    }

    function schedulePoll() {
        clearTimeout(pollTimer);
        if (snapshot.timeline.playing && !busy) {
            pollTimer = setTimeout(poll, 200);
        }
    }

    async function poll() {
        const version = requestVersion;
        try {
            const next = await requestSnapshot("/api/satellites");
            if (version !== requestVersion) return;
            display(next);
            if (next.timeline.error) {
                showStatus(next.timeline.error, true);
            } else if (!next.timeline.playing) {
                showStatus(next.timeline.index === next.timeline.sample_count - 1
                    ? "Fine dell’intervallo."
                    : "Simulazione in pausa.");
            } else if (pollFailed) {
                showStatus("Riproduzione in corso.");
            }
            pollFailed = false;
        } catch (error) {
            if (version === requestVersion) {
                pollFailed = true;
                showStatus(error.message, true);
            }
        } finally {
            if (version === requestVersion) schedulePoll();
        }
    }

    async function changeTimeline(path, body, progress, success) {
        if (busy) return;
        const focusedControl = document.activeElement;
        requestVersion += 1;
        clearTimeout(pollTimer);
        busy = true;
        updateControls();
        showStatus(progress);

        try {
            const next = await requestSnapshot(path, body);
            previewIndex = null;
            display(next);
            if (path === "/api/configure") populateConfiguration(next.timeline);
            showStatus(next.timeline.error || success(next.timeline), Boolean(next.timeline.error));
        } catch (error) {
            showStatus(error.message, true);
        } finally {
            busy = false;
            previewIndex = null;
            updateControls();
            if (focusedControl !== document.body && document.activeElement === document.body) {
                focusedControl?.focus();
            }
            schedulePoll();
        }
    }

    try {
        display(await requestSnapshot("/api/satellites"));
        populateConfiguration(snapshot.timeline);
        const message = snapshot.can_advance === false
            ? "Avvia il server con sudo per aggiornare la rete."
            : "";
        showStatus(snapshot.timeline.error || message, Boolean(snapshot.timeline.error));
        schedulePoll();
    } catch (error) {
        showStatus(error.message, true);
        return;
    }

    stepInput.addEventListener("change", showCustomStep);
    configuration.addEventListener("submit", (event) => {
        event.preventDefault();
        const start = utcMilliseconds(`${startInput.value}Z`);
        const end = utcMilliseconds(`${endInput.value}Z`);
        const values = stepInput.value === "custom" ? customStepInput.value : stepInput.value;
        const step_ms = Number(values);
        if (!(end >= start)) {
            showStatus("La fine deve coincidere con l’inizio o essere successiva.", true);
            endInput.focus();
            return;
        }
        if (!Number.isSafeInteger(step_ms) || step_ms < 1) {
            showStatus("Inserisci un passo di almeno 1 millisecondo.", true);
            customStepInput.focus();
            return;
        }
        changeTimeline("/api/configure", {
            start_utc: new Date(start).toISOString(),
            end_utc: new Date(end).toISOString(),
            step_ms,
        }, "Precalcolo dell’intervallo in corso…", () => "Intervallo pronto.");
    });

    playbackButton.addEventListener("click", () => {
        const playing = !snapshot.timeline.playing;
        changeTimeline("/api/playback", { playing },
            playing ? "Avvio in corso…" : "Pausa in corso…",
            (timeline) => {
                if (!playing) return "Simulazione in pausa.";
                if (timeline.playing) return "Riproduzione in corso.";
                return timeline.sample_count === 1 ? "Campione caricato." : "Fine dell’intervallo.";
            });
    });

    timelineInput.addEventListener("input", () => {
        previewIndex = timelineInput.valueAsNumber;
        updateControls();
    });
    timelineInput.addEventListener("change", () => {
        changeTimeline("/api/seek", { index: timelineInput.valueAsNumber },
            "Spostamento nella timeline…", () => "Campione caricato.");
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
    return viewer;
}

showSimulation();
=======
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
>>>>>>> calcolo_GW
