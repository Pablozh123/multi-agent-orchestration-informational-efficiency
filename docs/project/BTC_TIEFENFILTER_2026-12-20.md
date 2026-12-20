# Gegenprobe zur sichtbaren Tiefe auf BTC 5m

## Ergebnis

**Die 500er-Schwelle bleibt eine Suchhypothese.** In acht Augusttagen mit derselben 60-Sekunden-Abrechnung wie heute erwirtschaftete der kleine Kauf auf besonders tiefen Büchern +52.10 USD. Die Schätzung schliesst unklare Ausführungen aus. Werden unter diesen nur die späteren Verlierer ausgeführt, fällt sie auf −9.74 USD. Der 95-%-Bereich des Blockverfahrens reicht von −65.98 bis +172.53 USD. Die Daten reichen für eine Freigabe nicht aus.

| Modell bei 200 ms, USD nach Gebühren | 14. bis 17. August | 18. bis 21. August | 8. bis 13. August, andere Abrechnung |
|---|---:|---:|---:|
| Abrechnungsdurchschnitt | 60 s | 60 s | 30 s |
| Alle Kaufsignale | 742 | 736 | 1’133 |
| Mindestens 500 sichtbar | 88 | 127 | 212 |
| Zehn Stück ohne Filter | −326.69 | +45.16 | −302.23 |
| Zehn bei mindestens 500 | +17.81 | +34.29 | −62.98 |
| 500 bei mindestens 500 | +1’310.06 | +2’756.73 | −3’799.70 |
| 50 Lose zu zehn mit Teilmengen | +1’022.26 | +2’162.72 | −3’494.63 |

Die beiden 60-Sekunden-Zeiträume dienten zur Suche. Der Test auf den sechs anderen Tagen wurde in `a87feea` festgelegt. Bei der Vertragsprüfung fiel auf, dass Polymarket unmittelbar vorher [30 Sekunden](https://polymarket.com/event/btc-updown-5m-1786665300) und ab 14. August 00:00 UTC [60 Sekunden](https://polymarket.com/event/btc-updown-5m-1786665600) für den TWAP verwendete. Deshalb sind die 1’152 älteren Märkte eine getrennte Kontrolle zur Übertragbarkeit und keine gleichwertige unabhängige Bestätigung des heutigen Regimes. Alle 1’152 Vertragsausgänge stimmen mit dem Archiv überein. 1’143 sind zusätzlich über Start- und Endpreis geprüft. Zehn Termine ohne frischen Stand und neun ohne handelbares Paar bleiben ausserhalb der 1’133 Signale.

Bei der ersten Prüfung auf die 60-Sekunden-Quelle entstanden 303 protokollierte Ablehnungen. Die Kontrollreihe prüft die abweichende 30-Sekunden-Quelle ausdrücklich und speichert die Resultate separat in `contracts30` sowie Ausnahmen in `issues30`. Die alten Ablehnungen werden nicht nochmals vom Nenner abgezogen. Bei Schwellen von 400, 450, 550 und 600 blieben die Zehnerkäufe auf den 30-Sekunden-Tagen negativ. Die Ergebnisse erlauben keinen Schluss, dass gerade der Wechsel des TWAP die Ursache war.

## Wie viel Sicherheit gibt die Tiefe?

Im 60-Sekunden-Archiv blieben bei 215 gefilterten Entscheidungen 186 Käufe zu zehn Stück abbildbar, 28 unklar, einer verfehlte das Limit. Beim Kauf von 500 waren es 163, 26 und 26. Dabei ergaben sich +4’066.79 USD netto nach 782.90 USD Gebühren bei 24’433.21 USD kumuliertem Einsatz einschliesslich Gebühren. Es handelt sich um eine nach zehn getesteten Grössen ausgewählte Kombination. Die geschätzten mittleren 95 % der resampelten Nettoergebnisse für diese 215 Termine liegen zwischen −1’694.55 und +9’852.18 USD. Unter der strengsten Belastung unklarer Käufe beträgt das Ergebnis −190.94 USD.

Für das Blockverfahren werden die Nettoergebnisse innerhalb einer Viertelstunde zusammengefasst. 5’000 Ziehungen mit Zurücklegen, Startwert 20261220, unklare Ausführungen im sichtbaren Ergebnis mit null. Das Zeitfenster umfasst nur wenige Tage. Die Intervalle enthalten keine Korrektur für die Grössensuche. In der ungefilterten Grössentabelle enthalten die Blöcke auch die Nullergebnisse ausgelassener Märkte, in der gefilterten Analyse nur Viertelstunden mit einem passenden Signal.

Ein [separater Dezembervergleich](../../data/results/updown_depth_december_20261220.json) aus 50 bereits früher betrachteten Terminen ergab zwei unvollständige Aufnahmen und 42 Signale. 32 davon erfüllten den Filter. Zehn Stück brachten dort +33.02 USD, ohne besten Tag −8.08 USD. Bei 500 Stück waren 31 von 32 sichtbar, das Ergebnis +1’392.20 USD und ohne besten Tag −662.94 USD. Zehn ohne Filter ergaben +55.42 USD. Diese frühen Fenster zählen nicht zum neuen 576-Termine-Test.

Die [Berechnung mit allen Grössen](../../data/results/updown_depth_filter_20261220.json) trennt `search_60s` für die gemeinsame Suche und `holdout` für den abweichenden 30-Sekunden-Vertrag. Die Bezeichnung des zweiten Schlüssels verweist nur auf die zuvor ungenutzten Tage. [Anleitung für Archiv und Live-Test](BTC_GROESSEN_2026-12-20.md). Die Dezemberfenster werden mit `python -m operations.analysis.updown_depth_december` aus lokal archivierten Aufnahmen und Abrechnungen neu gerechnet.

## Festlegung vor Auswertung der übrigen Tage

In der [Grössensuche](BTC_GROESSEN_2026-12-20.md) vom 14. bis 21. August war die Variante 500 zum unveränderten Limit auffällig. Sie verändert gleichzeitig die Grösse und die ausgewählten Märkte. Deshalb vor Einlesen der weiteren Ausgänge folgende Prüfung vom 8. bis 13. August 2026 UTC. Diese Tage vom selben Anbieter sind eine frühere Zeitperiode. Sie zählen weder zu den Suchdaten noch zu den laufenden Live-Beobachtungen. Alle Varianten bleiben Paper-Tests.

* Primär die unveränderte Entscheidung über zehn Stück nehmen. Einmal zehn kaufen, falls dabei mindestens 500 Anteile zum ursprünglichen Limit oder günstiger sichtbar sind. Die Auswahl kennt nur den ersten gültigen Zeitpunkt der bestehenden Regel, niemals spätere Tiefe, Trades oder Abrechnung. Vergleich mit allen Zehnersignalen sowie mit 500 Stück bei derselben Auswahl.
* Primäre Wartezeit 200 ms insgesamt, Gebührenfaktor 0.05. Netto sichtbarer Käufe, ohne besten Tag, Stresstest bei nur unklaren Verlustkäufen und bei voller Belastung aller unklaren Käufe. 95-%-Bereich der nach Viertelstunden resampelten Ergebnisse mit 5’000 Wiederholungen. Auch bei positivem Netto kein belastbarer Vorteil, wenn die Richtung nach Weglassen des besten Tages kippt oder die Ausführbarkeit offen ist.
* Sensitivitäten für 400, 450, 550 und 600 sichtbar, 25, 50, 100 oder 500 gekaufte Stück bei der 500er-Schwelle, halbe verfügbare Menge und die bereits festgelegten Wartezeiten. Das sind Zusatzdiagnosen, keine neuen Hauptregeln. Die Auswahl bleibt auch bei einem Fehlschlag unverändert.
* Nur vorab definierte Starts ohne gleichzeitigen 15m-Start, verifizierte Vertragsergebnisse, keine Auswahl positiver Tage. Widersprüche mit den Archivausgängen offenlegen. Bei technischer Lücke alle betroffenen Termine ausweisen. Keine Vermischung der Gebühren- und Latenzszenarien mit damals gemessenen Orderkosten.
