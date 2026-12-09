1. Con mininet si creano tutti i possibili collegameni tra GW e satelliti
così che si possano mappare le porte di uscita (verso i satelliti) dei GW.
Si devono creare anche quelli tra GW e Controller, che saranno collegamenti anche loro per
la sola comunicazione tra GW-Controller. E collegamenti tra Satellite-Controller.
[
    Tutto questo si fa in automatico quando si aggiunge il Controller.
]
2. Lo stesso per i satelliti: si mappano le porta di uscita per ogni GW, per gli altri satelliti
e una per il Controller**.
[**
    Il link emula quella che nella reltà verrebbe gestito da canali Radio
    non sempre attivi, nell'emulazione si tengono sempre attivi.
    Il link non viene usato per inoltrare dati, infatti il Controller:
    - ignorerà la porta quando si dovrà calcolare il path
    - userà questo link per comunicare direttamente con il satellite:
    il Controller installerà le flows, e il satellite comunicherà i PortStatus, PacketIn
]
[ 
    Per evitare troppi calcoli o l'utilizzo di troppe porte tramite le orbite si possono escludere alcuni
    collegamenti ISL e tra GW-SAT.
]
3. Il Controller guarderà lo stato della porta (su e giù). Sarà lo script
di emulazione che in basa all'epoca attiverà o disattiverà i link.
OVS poi comunica il turning on/off di una porta al Controller
con PortStatus. (I link che si accendono e spengono trasportano solo dati).
Il Controller prende i link possibili e definisce quali usare con Dijkstra e 
poi comunica il path alle postazioni.

Quindi lo script dice al Controller cosa esiste il Controller come usare quelle
info (path da usare).
