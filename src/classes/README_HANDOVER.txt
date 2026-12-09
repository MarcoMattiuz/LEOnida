GESTIONE HANDOVER

1. lo script di emulaziona accende il nuovo link, lasciando attivo il vecchio;
2. il Controller viene avvisato che il vecchio link sta per cadere così che possa
aggiornare le flows senza quel link, (verrà ricalcolato Dijkstra);
3. dopo l'aggiornamento si spegne il vecchio link.

Per gestire quando spegnere il link si usa PacketOut:

Lo script invia l'avviso. Lo script non è un nodo della rete, quindi per mandare un frame 0x88B5 deve "entrare" da qualche parte: un'interfaccia collegata a uno switch, per esempio quella dell'host dietro gw1 o un'interfaccia dedicata. Da lì spedisce un frame con dentro "il link gw1–sat1 sta per scadere".
1. Lo switch lo inoltra al Controller. La regola a priorità alta su 0x88B5 lo trasforma in
un PacketIn. Questo passo non dipende dai link dati: il frame entra nel primo switch 
e arriva al Controller sul canale di controllo.
2. Il Controller lavora. Esclude il link, ricalcola Dijkstra e installa le nuove flow.
3. Il Controller conferma. Manda un PacketOut con dentro "fatto" sulla stessa porta 
da cui è arrivata la richiesta. Il frame torna all'interfaccia dello script.
4. Lo script resta in ascolto. Cattura i frame in arrivo su quell'interfaccia e, 
quando riconosce la conferma, spegne il vecchio link.

Oppure con una risposta alla chiamata REST:
- POST /handover: lo script dice "questi link stanno per scadere". Il Controller li esclude, ricalcola, 
installa le nuove flow e solo dopo risponde "fatto";

quindi:
1. lo script accende il nuovo link;
2. lo script chiama /handover e aspetta la risposta;
3. quando arriva il "fatto", lo script spegne il vecchio link.
