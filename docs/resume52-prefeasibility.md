# Prefattibilità della ripresa dal database con 52 nuovi settori

La prossima prova ripartirà dal checkpoint accettato con 61 regioni, 76 settori
originali e 52 settori aggiunti. Il profilo
`config/model-trials/quadratic-gurobi-resume52.json` cambia soltanto
`check_feasibility` da `true` a `false` rispetto a `quadratic-gurobi.json`.
Il rilancio è rinviato: questa modifica prepara impostazioni e compatibilità
di ripresa, senza avviare una prova né produrre un nuovo database.

## Motivo della scelta

MCU, HVC, ICH, ICL e RAL si erano fermati alla verifica LP preliminare.
La diagnostica salvata identifica residui domestici inferiori alle prenotazioni
iniziali dopo gli split precedenti: circa 2.162 USD per MCU/SSA, 3.194 per
HVC/IRL, 2.295 per ICH/AUT, 5.160 per ICL/BGR e 1.755 per RAL/ARE.
I budget iniziali erano quasi interamente impegnati; gli scostamenti sono
compatibili con la deriva numerica documentata della sequenza.

Quel test LP usa una banda esplicita di `1e-6` nelle unità monetarie originali
(`M USD`), cioè 1 USD, con controlli numerici propri. Non coincide con il
criterio di accettazione del solver principale. Per questa ripresa il test
preliminare non deve impedire il tentativo del problema principale soltanto
in base al suo esito più restrittivo. Si usa quindi l'opzione già disponibile
`check_feasibility=false`, senza introdurre una nuova soglia arbitraria in USD.
Il profilo ordinario mantiene il preflight attivo.

## Comportamento della ripresa

MARIO consente ora di cambiare `check_feasibility` e `feasibility_solver` su un
checkpoint esistente senza trattarli come modifiche alla formulazione. Le
variazioni sono registrate nel report della chiamata, anche se nessun nuovo
settore riesce, e nella storia dei checkpoint eventualmente accettati.
Il confronto della definizione matematica rimane richiesto.

Output, trade, inventari, contabilità ereditata, funzione obiettivo e controlli
di accettazione del risultato rimangono quelli della prova precedente. Nessun
target viene ridotto, nessuna matrice viene riequilibrata e nessun punto
subottimo viene promosso ad accettato da questa modifica. Il bypass del test
LP non certifica la fattibilità né garantisce il recupero dei cinque settori;
un eventuale arresto del problema principale rimane un esito distinto.

Quando verrà autorizzato il rilancio, si caricherà il checkpoint con i 52
settori già riusciti e si userà una copia esterna del workbook rimanente con
la selezione concordata. Non si riparte dalla baseline originale. I file del
checkpoint e gli inventari sorgente rimangono immutabili. Il nuovo output
andrà in una directory locale separata, con pubblicazione condivisa rinviata.

I dodici precedenti fallimenti nel solver principale restano da affrontare
separatamente. Il GDX corrente continua a rappresentare i 52 split accettati.
