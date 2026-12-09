# Invio dell’epoch di simulazione in LEOnida

L’epoch di simulazione è l’istante UTC comune usato da LEOnida per calcolare le
posizioni dei satelliti e i link intersatellitari. `Scenario` pubblica l’epoch
dopo aver applicato i link. L’host helper genera il pacchetto, il primo switch
lo consegna a Ryu e Ryu aggiorna la propria epoch.

```mermaid
flowchart LR
    simulator["Simulatore"] -->|"Socket Unix"| helper["Host helper Mininet"]
    helper -->|"Frame Ethernet con IPv4 e UDP"| switch["Primo switch OVS"]
    switch -->|"PacketIn OpenFlow su TCP"| ryu["Controller Ryu"]
```

## Collegamento dell’host helper

`Scenario.init()` crea gli switch satellitari in ordine crescente di ID NORAD.
Quando è configurata una porta OpenFlow per Ryu, lo scenario crea un solo host
Mininet con IP `192.0.2.1/24` e lo collega al primo switch. Nel catalogo da 100
satelliti usato dalla demo, il primo NORAD è `330002`. Il collegamento virtuale
rimane attivo per tutta la durata della rete. [Creazione dello scenario](src/classes/scenario.py#L189)

```python
epoch_host = network.addHost(f"{prefix}ep", ip=EPOCH_HOST_IP)
network.addLink(epoch_host, next(iter(switches.values())))
```

Il prefisso del nome dipende dalle prime quattro cifre esadecimali del `run_id`.
Per esempio, con un `run_id` che inizia per `c55c`, l’host si chiama `lc55cep` e
il primo switch `lc55c1`. Lo switch usa l’ID NORAD come DPID OpenFlow.
[Identità dello switch](src/classes/satellite.py#L121)

## Pubblicazione dell’epoch

`Scenario.init()` pubblica l’epoch iniziale dopo l’avvio dei bridge. A ogni passo,
`Scenario.update()` applica i link del nuovo stato e, dopo il buon esito
dell’operazione, salva il nuovo istante in `scenario.epoch` e lo pubblica.
[Aggiornamento della rete](src/classes/scenario.py#L239)

`EpochSender` passa il JSON attraverso un socket Unix a un processo Python
avviato all’interno dell’host Mininet. Il processo invia un datagramma UDP a
`192.0.2.255:7002`, il broadcast IPv4 della rete dell’helper sulla porta dedicata
all’epoch. Ogni 250 ms senza nuovi aggiornamenti, ripete l’ultimo datagramma con
lo stesso `seq`. Così Ryu può ricevere lo stato corrente dopo una connessione
tardiva o una riconnessione. [Processo mittente](src/classes/epoch_sync.py)

## Formato del messaggio

Il payload UDP contiene un oggetto JSON. Il mittente lo serializza in ASCII e
Ryu lo decodifica come UTF-8. [Serializzazione](src/classes/epoch_sync.py#L34)

```json
{
  "run_id": "c55c31c84e6e42f4bcee236abf06f10c",
  "seq": 1,
  "epoch_utc": "2026-11-18T00:00:00Z"
}
```

| Campo | Tipo | Significato |
| --- | --- | --- |
| `run_id` | Stringa | UUID in 32 caratteri esadecimali minuscoli, creato per ogni avvio della rete. |
| `seq` | Intero | Parte da `1` e aumenta a ogni pubblicazione dello scenario. |
| `epoch_utc` | Stringa | Istante simulato in formato ISO 8601. Il mittente usa `Z` per indicare UTC. |

## Ricezione in Ryu

1. Alla connessione dello switch, Ryu installa una regola OpenFlow 1.3 con
   priorità `120` per i datagrammi IPv4/UDP diretti a `192.0.2.255:7002`.
   L’azione di uscita verso `OFPP_CONTROLLER` fa inviare allo switch l’intero
   frame in un `PacketIn`. Il broadcast resta sul collegamento helper–switch.
   Il `PacketIn` viaggia invece sulla connessione TCP verso `127.0.0.1`, sulla
   porta OpenFlow configurata. [Regola OpenFlow](src/classes/ryucontroller.py#L59)
2. `receive_epoch()` controlla il marcatore della regola (`cookie`), la
   destinazione IPv4/UDP e i campi JSON. Per il run corrente accetta soltanto un
   `seq` maggiore dell’ultimo ricevuto, anche quando lo slider riporta l’epoch
   indietro. Quando accetta un nuovo run, scarta i messaggi tardivi dei run già
   sostituiti. [Gestore PacketIn](src/classes/ryucontroller.py#L72)
3. Ryu aggiorna `self.epoch`, `self.epoch_run_id` e `self.epoch_sequence`. Nel
   log stampa il NORAD ricavato dal DPID dello switch, il run, la sequenza e
   l’istante UTC. [Aggiornamento e log](src/classes/ryucontroller.py#L109)

```text
Epoch simulata ricevuta (NORAD 330002, run c55c31c84e6e42f4bcee236abf06f10c, seq 1): 2026-11-18T00:00:00Z
```

## Verifica nella VM

Dalla cartella di LEOnida avvia la demo web con Ryu automatico.

```sh
sudo python3 -m src.web.web_demo
```

Premi **Riproduci** o sposta lo slider. Il terminale della demo mostra una riga
`Epoch simulata ricevuta` per ogni nuovo messaggio accettato da Ryu. Se Ryu è
già in esecuzione, avvia la demo con `--ryu-port` e osserva il terminale del
controller. [Avvio con Ryu esterno](README.md#controller-ryu-esterno)

Per verificare soltanto l’epoch iniziale, esegui `sudo python3 main.py`. Con Ryu
avviato automaticamente, la CLI conferma a fine esecuzione il NORAD del primo
switch e l’epoch ricevuta. [Verifica da CLI](main.py#L65)
