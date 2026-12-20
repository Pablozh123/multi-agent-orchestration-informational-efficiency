# BTC 5m, Perpetual gegen Halten bei 500 sichtbaren Stücken

## Ergebnis

In der [lokalen Gegenprobe](../../data/results/updown_exit_cex_20261220.json) kostete die zusätzliche BTC-Position bei Binance und OKX im Mittel Geld. Sie verringerte nach Kosten keinen der drei beobachteten Polymarket-Verluste. **Es gibt nur fünf passende Märkte.** Für die Augusttage und die zwei Dezemberfenster vom 19. Dezember 23:45 bis 20. Dezember 01:45 sowie 20. Dezember 02:00 bis 03:00 UTC fehlen lokal zeitgleiche ausführbare CEX-Buchseiten. Die folgende Kontrolle betrifft die bereits bekannte frühere Dezemberaufnahme.

Die Aufnahmen überschnitten sich am 19. Dezember 2026 von 21:48:50 bis 22:51:49 UTC. Acht kurze Runden ohne gleichzeitigen 15m-Start lagen vollständig im Zeitbereich. In fünf waren beim ersten Zehnersignal mindestens 500 Stück bis zum jeweiligen Preislimit sichtbar. Das waren die Starts um 21:50, 21:55, 22:05, 22:35 und 22:40 UTC. In allen fünf reichte das spätere PM-Buch bei 200 ms für sämtliche geprüften Stückzahlen.

Die Zahlen summieren jeweils dieselben fünf Märkte. Die CEX-Spalten zeigen den **zusätzlichen** Beitrag des Perpetuals nach beiden Gebühren und Spread. Die Position beginnt frühestens zwei Sekunden nach dem Signal.

| Stück auf PM | Halten USD | Binance klein USDT | OKX klein USDT | Binance gross USDT | OKX gross USDT |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10 | +2.26 | −0.65 | −0.10 | −7.16 | −6.79 |
| 25 | +5.66 | −0.65 | −0.19 | −17.46 | −16.93 |
| 50 | +11.31 | −0.65 | −0.35 | −34.71 | −33.85 |
| 100 | +22.62 | −0.98 | −0.70 | −69.20 | −67.71 |

Beim Zehnerkauf kostete die PM-Position insgesamt 17.73770 USD einschliesslich 0.53770 USD Takergebühr. Zwei Gewinne zahlten zusammen 20 USD aus. Die kleine Binance-Position ergab vor Gebühren −0.17920 USDT und kostete 0.47160 USDT Gebühren. Die entsprechende OKX-Position ergab vor Gebühren −0.02499 USDT und kostete 0.07073 USDT Gebühren. Nur bei angenommener Parität der Abrechnungseinheiten sinkt damit das Halteergebnis von +2.26230 auf +1.61150 bzw. +2.16658.

## Ausführung und Abgrenzung

Die [bekannte Dezemberauswahl](../../data/results/updown_depth_december_20261220.json) stammt aus den beidseitigen Büchern ab Sekunde 60 bis vor Sekunde 62. Die Auswahl verwendet die günstigere Seite für zehn Anteile einschliesslich Gebühren. Der Mengenfilter prüft nur das anfängliche Buch am Zehnerlimit. Er verwirft keine Signale anhand der späteren Tiefe. Die PM-Position verwendet real beobachtete Angebote nach 200 ms bis zum gleichen Limit, zehn, 25, 50 oder 100 Stück. Für die PM-Gebühr gilt der vertragliche Faktor 0.05. Bei Gewinn beträgt die modellierte Auszahlung einen USD je Anteil zum Nennwert, bei Verlust ist der Anspruch wertlos.

Nur nach modelliert vollständigem PM-Kauf wird dessen Risiko bis zum Rundenende mit einem linearen BTC-Perpetual ergänzt. Gegen Up short, gegen Down long. Der Einsatz orientiert sich am früheren [Vergleich der beiden Börsen mit Quellen und Kontraktdaten](BTC10_CEX_2026-12-19.md). Kleines Nominalziel ein USDT pro Anteil, grosses Ziel 100 USDT pro Anteil. Die Stückelung basiert auf dem zuletzt vor dem Signal bekannten Mittelkurs, dem Mindestwert und den Mengenschritten der Börse. Beim Zehnerkauf lag der kleine Nominalwert nach Aufrundung im Median bei 94.30 USDT auf Binance und 14.14 USDT auf OKX. Das grosse Ziel entsprach im Median 1’037.26 bzw. 1’002.45 USDT. Diese Zielgrössen liefern keine exakte Deckung einer binären Auszahlung.

Ein- und Ausstieg verwenden die erste unabhängige Buchabfrage nach der jeweiligen Wartezeit und nach Rundenende plus 100 ms. Das Ende ist vorab bekannt. Das spätere PM-Ergebnis dient ausschliesslich der Abrechnung. Maximal fünf Stufen werden je Seite durchlaufen. Angenommen sind fünf Basispunkte Takerkosten je CEX-Seite. Im Zeitraum gab es laut den gespeicherten Historien keinen Fundingtermin. Der Empfang des ersten CEX-Buchs lag bei zwei Sekunden Sollwartezeit im Median 2’322 ms bzw. 2’515 ms nach Signal. Für 600 ms Sollwartezeit waren es 1’275 bzw. 1’169 ms. Gemessen wurde der Datenabruf. Die Ausführung einer echten Order ist ungeprüft.

Beim grossen Ziel für 100 Stück und 600 ms reichte auf jeder Börse einmal die Einstiegstiefe nicht. Da es verschiedene Fälle waren, blieben nur drei gemeinsame Käufe. Halten ergab dort −16.36950 USD, der zusätzliche Beitrag betrug −39.98097 USDT bzw. −39.90317 USDT. Auf genau denselben drei Fällen mit zwei Sekunden Sollwartezeit betrug der Zusatzbeitrag −38.23524 bzw. −38.56697 USDT. Der Vergleich mit Ausstieg nach Rundenende setzt genügend vorfinanzierte Margin voraus. Liquidationskosten, Sperren, eigene Preiswirkung, Wechselkosten und Ausfälle werden nicht simuliert.

Für die Diagnose des Basisrisikos wurde der Perpetual-Mittelkurs der letzten Minute an 60 jeweils vor dem Sekundenbeginn verfügbaren Punkten gegen die Polymarket-Schwelle gehalten. Bei angenommener Parität wich diese Seite auf Binance einmal in fünf vollständigen Minuten und auf OKX einmal in vier vollständigen Minuten von der tatsächlichen Auflösung ab. Einem OKX-Fenster fehlte mindestens eine frische Beobachtung. Diese Diagnose ersetzt den Chainlink-Referenzwert nicht.

## Reproduktion

`python -m operations.analysis.updown_exit_cex` liest ausschliesslich lokale Eingaben der beiden früheren Studien und prüft ihre Zeitanker, Buch- und Abrechnungshashes. Mit `python -m pytest -q tests/test_updown_exit_cex.py` lassen sich die Auszahlungsgrössen, Richtungen, Zeitgrenzen, Kosten und gemeinsamen Stichproben prüfen. Je Variante enthält das JSON sämtliche Versuche und den Vergleich mit Halten ausschliesslich für die auf beiden Terminbörsen modellierbaren Käufe. Die Varianten sind dieselben Marktbeobachtungen und dürfen nicht als unabhängige Stichproben gezählt werden.
