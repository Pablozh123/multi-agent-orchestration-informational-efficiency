# BTC 10 Stück, Vergleich mit öffentlichen Polymarket-Abschlüssen

## Ergebnis

In **13 von 39** simulierten Kaufzeitfenstern meldete Polymarket mindestens einen passenden fremden Einzelkauf über zehn oder mehr Stück. Bei BTC 5m waren es 12 von 30 und bei BTC 15m einer von neun. In einem weiteren 5m-Fenster erreichten mehrere kleinere Meldungen zusammen zehn Stück. Das sind Beobachtungen fremder Nachfrage. Sie erlauben keine Aussage darüber, welcher Anteil eigener Aufträge ausgeführt worden wäre.

Die [Auswertung](../../data/results/updown_control_prints_20261220.json) umfasst 86’946 öffentliche Meldungen aus 36 Aufnahmeblöcken. Als Einzelkauf zählt eine BUY-Meldung. Die sichtbare Tiefe ist der Median der angebotenen Stücke bis einschliesslich des ursprünglichen Limits, jeweils im Moment des Signals und 200 ms später.

| Zeitraum UTC | Laufzeit | Modellierte Käufe | Davon mit Einzelkauf ≥ 10 | Nur kumuliert ≥ 10 | Sichtbar am Signal | Sichtbar bei Ankunft |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 23:45 bis 01:45 | 5m | 21 | 9 | 1 | 1’856.63 | 1’926.63 |
| 23:45 bis 01:45 | 15m | 7 | 1 | 0 | 1’099.06 | 1’132.00 |
| 02:00 bis 03:00 | 5m | 9 | 3 | 0 | 1’791.82 | 1’703.28 |
| 02:00 bis 03:00 | 15m | 2 | 0 | 0 | 772.97 | 1’095.97 |
| Zusammen | beide | 39 | 13 | 1 | 1’509.67 | 1’650.27 |

Alle 39 Fenster erfüllten die Zeit- und Verbindungsprüfung. Ausserhalb der maximalen Verzögerung lagen acht sonst passende BUY-Meldungen beliebiger Grösse. Zwölf identische Wiederholungen wurden höchstens einmal pro Kombination berücksichtigt. Nach diesen Prüfungen blieben 71 BUY-Meldungen mit zusammen 979.667763 Stück, darunter 33 Meldungen über je mindestens zehn Stück. Sie verteilten sich auf die genannten 13 Zeitfenster. Die erste passende Einzelmeldung in diesen Fenstern lag im Median 379 ms nach der erwarteten Ankunft. Sowohl mit engeren Zeitgrenzen als auch bei zusätzlicher Prüfung des lokalen Eingangs blieben es 13 Treffer.

## Prüfregel vom 20. Dezember 2026 um 01:51 UTC

Die [festgelegte Kontrollstrategie](BTC10_CONTROL_2026-12-20.md) entscheidet anhand des Buchs ab Sekunde 60. Der folgende Vergleich ist eine nachträgliche Diagnose für das bereits bekannte zweistündige Testfenster vom 19. Dezember 23:45 bis 20. Dezember 01:45 UTC. Die Wiederholung vom 20. Dezember 02:00 bis 03:00 UTC bleibt getrennt. Alle Zeitangaben sind UTC. Dieser Abgleich ändert weder die Kaufregel noch das finanzielle Ergebnis.

Der Nenner umfasst alle nach 200 ms im Buchmodell vollständig erhältlichen Zehnerkäufe. Für jeden solchen Kauf prüfen wir den [öffentlichen Polymarket-Kanal](https://docs.polymarket.com/market-data/realtime-data). Eine Meldung vom Typ `last_trade_price` muss BUY melden, exakt denselben Up- oder Down-Token betreffen, höchstens das ursprüngliche Limit kosten und mindestens zehn Stück umfassen. Erforderlich ist ein gemeldeter Zeitstempel ab der modellierten Ankunft bis einschliesslich zwei Sekunden danach. Der Empfang auf unserem Rechner ist separat ausgewiesen.

Zuerst werden passende Einzelmeldungen nach gemeldetem Zeitpunkt gezählt. Für die zeitlich geprüfte Variante gelten die vorhandenen Grenzen aus `updown_pm_prints`. Höchstens 100 ms vom gemeldeten Ereignis bis zum Empfang, keine negativen Zeiten. Das Zeitfenster muss im selben Verbindungsabschnitt liegen. Die Aufnahme darf ihr Datenlimit nicht erreicht haben und derselbe Token muss vor und nach dem Fenster eine zeitlich gültige Handelsmeldung aufweisen. Zusätzlich wird das Fenster beidseitig um 10 ms gekürzt, passend zur maximal akzeptierten Abweichung der Schlussprüfung der Uhr. Die Kontrolle des lokalen Eingangs im ursprünglichen Fenster wird separat ausgewiesen.

Kleine BUY-Meldungen werden separat summiert. Pro Token, gemeldeter Millisekunde, Preis und Menge zählt ein identischer Datensatz höchstens einmal. Die Aufnahme enthält keine Transaktionskennung. Zwei gleich grosse echte Abschlüsse in derselben Millisekunde können dadurch zusammenfallen. Die sichtbare Menge im Buch bezeichnet die verfügbaren Verkaufsangebote bis zum Preislimit. Sie kann sich während der zwei Sekunden ändern. Weder die Zahl der Meldungen noch die Summe der Mengen misst die eigene Ausführungschance. Ein ausbleibender öffentlicher Kauf beweist keinen Liquiditätsmangel.

## Reproduktion

`python -m operations.analysis.updown_control_prints` vergleicht offline die lokalen Dateien `btc.pm.prints` mit den Kaufentscheidungen in `updown_btc10_control_20261220.json` und dem Schlüssel `live` in `updown_ten_repeat_20261220.json`. Solange die zweite Datei fehlt, kann die gleiche Kontrollfunktion die zweite Stunde aus dem vorhandenen Mitschnitt rekonstruieren. Die Prüfsummen beziehen sich auf die erste Datei, den Inhalt der zweiten Kontrollauswertung und die einzelnen Tradefeeds. Vor der Verknüpfung werden die Prüfsummen der Zeit- und Marktdaten, der Token, die Handelsseite und die Zahl der gespeicherten Meldungen kontrolliert. Die Tests laufen mit `python -m pytest -q tests/test_updown_control_prints.py`.
