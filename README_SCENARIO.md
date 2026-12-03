# Scenario della costellazione LEOnida

[`Scenario`](src/classes/scenario.py) ricava la topologia satellitare a un istante dato e la riproduce nella VM con Containernet e Open vSwitch. Parte da un catalogo orbitale GP/OMM in JSON, calcola le posizioni dei satelliti con Skyfield e seleziona i link intersatellitari (ISL) in base alle regole configurate.

## Costellazione, posizioni e link

| Struttura | Chiave | Valore |
| --- | --- | --- |
| `Constellation.satellites` | ID NORAD (`int`) | Oggetto `Satellite` con gli elementi orbitali del catalogo |
| `ScenarioState.positions_km` | ID NORAD (`int`) | Vettore NumPy `(x, y, z)` in coordinate ECEF/ITRS, espresso in km |
| `ScenarioState.links_km` | Coppia `(norad_min, norad_max)` | Distanza in km del link intersatellitare selezionato |
| `Scenario.switches` | ID NORAD (`int`) | Oggetto `SatelliteSwitch` nella rete emulata |

[`Constellation`](src/classes/constellation.py) raccoglie i satelliti. Ogni [`Satellite`](src/classes/satellite.py) conserva l'`EPOCH` del proprio record OMM, che è l'epoca di riferimento degli elementi orbitali. Per uno stato della simulazione, `Scenario` chiede invece a tutti i satelliti la loro posizione allo stesso istante UTC. Lo switch associato a ciascun satellite usa il suo ID NORAD come DPID OpenFlow.

Ogni coppia in `links_km` compare una sola volta, con l'ID più piccolo per primo. [`select_links()`](src/classes/ISL_manager.py) calcola la distanza tra le coppie di satelliti, applica una distanza massima e, se richiesto, verifica la linea di vista rispetto all'ellissoide terrestre. Poi seleziona i link dal più corto al più lungo rispettando il limite di connessioni di entrambi i satelliti. Il valore nel dizionario è la distanza geometrica e può essere usato come costo di un arco nel grafo di routing.

[`ISLManager`](src/classes/ISL_manager.py) mantiene anche `_links`, il registro dei collegamenti Mininet effettivamente creati. La chiave è la stessa coppia di ID NORAD e il valore contiene il link Mininet, con le interfacce alle due estremità, e il flag `ready`. Durante un aggiornamento il gestore conserva i link pronti ancora selezionati, rimuove quelli usciti dalla selezione e collega a OVS le interfacce dei nuovi link. Al primo `update()` ricrea anche i link di `init()` ancora selezionati, perché erano stati registrati prima dell'avvio con `ready=False`.

## Timeline e ciclo dello scenario

`Scenario.timeline` è un **`dict[datetime, ScenarioState]`**. La chiave è l'epoch di simulazione normalizzata in UTC. Il valore contiene `utc`, `positions_km` e `links_km` per quell'istante. La timeline contiene quindi una fotografia delle posizioni e della topologia a ogni passo.

1. **`precalculate(inizio, fine, passo)`** calcola tutta la timeline in memoria prima di toccare la rete. Include entrambi gli estremi, anche quando l'ultimo intervallo è più corto del passo.
2. **`init(epoch)`** recupera lo stato iniziale, crea un `SatelliteSwitch` per ogni satellite, aggiunge gli ISL e avvia la rete. Richiede i privilegi di Mininet nella VM. Con `ryu_port`, gli switch puntano a un controller in ascolto su `127.0.0.1` nella VM.
3. **`update(epoch)`** recupera lo stato richiesto e applica le differenze agli ISL della rete in esecuzione. Aggiorna anche `scenario.epoch` e `scenario.positions_km`. Sia `init()` sia `update()` restituiscono il dizionario dei link applicati.
4. **`close()`** arresta la rete e conserva la timeline in memoria per un nuovo avvio.

Quando la timeline è popolata, `init()` e `update()` richiedono un epoch presente esattamente nel dizionario. Con la timeline vuota, calcolano lo stato dell'istante richiesto al momento della chiamata.

### Esempio nella VM

Esegui il codice dalla directory di LEOnida. La parte da `init()` in poi richiede `sudo`.

```python
from datetime import datetime, timedelta, timezone

from src.classes.ISL_manager import ISLRules
from src.classes.scenario import Scenario

inizio = datetime(2026, 11, 18, tzinfo=timezone.utc)
passo = timedelta(seconds=30)
scenario = Scenario(
    "assets/iris2_scenario_test.json",
    ISLRules(
        max_distance_km=1500,
        max_connections_per_satellite=3,
        require_line_of_sight=True,
    ),
)

timeline = scenario.precalculate(inizio, inizio + timedelta(seconds=65), passo)
print(timeline[inizio].links_km)

try:
    scenario.init(inizio)
    link_attivi = scenario.update(inizio + passo)
    print(link_attivi)
finally:
    scenario.close()
```

## Da implementare

- **Integrare i gateway nello scenario.** Le classi [`Gateway` e `GatewaySwitch`](src/classes/gateway.py) esistono già e la [demo](main_test_concept.py) usa collegamenti fissi. `Scenario` dovrà ricevere i gateway da usare e creare i relativi switch nel ciclo di avvio della rete.
- **Gestire i collegamenti gateway–satellite in un file dedicato.** A ogni epoch, questo modulo determinerà quali satelliti sono raggiungibili da ogni gateway in base alla posizione e all'elevazione minima. Selezionerà i collegamenti attivi nel rispetto del numero di antenne e del limite di satelliti contemporanei. Gestirà la creazione e la rimozione dei link al cambiare dell'epoch.
- **Integrare il routing in Ryu.** Il controller userà il grafo dei link attivi, inclusi quelli dei gateway, per calcolare il percorso secondo la metrica scelta. Per ogni switch lungo il percorso installerà una regola OpenFlow che associa la destinazione alla porta del prossimo salto e aggiornerà le regole al cambiare della topologia.
