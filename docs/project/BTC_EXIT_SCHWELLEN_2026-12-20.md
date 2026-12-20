# BTC 5m, Tiefenschwellen bei Halten bis zur Abrechnung

## Festlegung vor dem ersten neuen Start

Für die prospektive Kontrolle zählen ausschliesslich Marktstarts **ab 20. Dezember 2026 um 20.05 Uhr Zürich**, entsprechend 19.05 UTC und Unixsekunde `1797793500`. Alle früher begonnenen Märkte der laufenden Aufnahme werden separat gezeigt, auch wenn sie erst später abrechnen. Die Kontrolle folgt der ursprünglichen Serie mit fünf und zehn Minuten Versatz zur Viertelstunde. Es gibt keinen vorzeitigen Verkauf. Das Archiv und die früheren Live-Beobachtungen gehören zur Suche.

Die Zehnerentscheidung legt für jede Variante Seite, Zeitpunkt und Limit fest. Nur die am Entscheid bis zu diesem Limit sichtbaren Stücke bestimmen, ob ein Markt zum jeweiligen Filter gehört. Es gibt vier Kaufmengen von 10, 25, 50 und 100 Stück und zwölf Mindesttiefen von 0, 100, 250, 400, 450, 500, 550, 600, 750, 1'000, 1'500 und 2'000 Stück. Null bedeutet kein Tiefenfilter. Für den modellierten Kauf gelten weiterhin die Mindestanforderungen sowie das unveränderte Limit. Primär wird der Nettobetrag in USD nach Gebühren bei 200 ms Ankunft und Halten bis zur Abrechnung betrachtet. Verfehlte Limits sowie fehlende Ausführungsnachweise bringen in der Punktschätzung null. Als Stress stehen daneben die Belastung nur der unklaren späteren Verlierer und alternativ die volle Kostenbelastung jeder unklaren Ausführung.

## Gemeinsame Unsicherheit der 48 Varianten

Die Archivtage 14. bis 21. August 2026 verwenden 60 Sekunden Durchschnitt zur Abrechnung. Das Archiv vom 8. bis 13. August hat 30 Sekunden und bleibt getrennt. Im 60-Sekunden-Archiv werden Nettobeträge je Variante einmal nach UTC-Viertelstunden und einmal nach ganzen UTC-Tagen gruppiert. Der Kalender bleibt vollständig, auch Blöcke ohne Kauf zählen mit null. Je Gruppierung 9'999 Ziehungen mit Zurücklegen, Zufallsstartwert `20261220`. Alle Varianten haben pro Ziehung dieselben Blöcke. So bleiben Abhängigkeiten zwischen Startzeiten innerhalb eines Blocks und zwischen Filtern erhalten.

Für jede Variante wird die Abweichung der gezogenen Summe von der beobachteten Summe durch die theoretische Standardabweichung der Bootstrap-Summe geteilt. Sie ist die Wurzel aus der Summe der quadrierten zentrierten Blockbeträge. Das 95-%-Quantil des grössten absoluten standardisierten Ausschlags über alle 48 Varianten bestimmt die Breite der simultanen Bereiche. Bei fehlender Streuung wird kein Bereich geschätzt. Zusätzlich wird jeweils der stärkste Tag weggelassen.

Die Intervalle sind beschreibende Näherungen für genau dieses Variantenraster. Acht Tage sind für Aussagen über neue Marktphasen wenig. Frühere Suchläufe, systematische Datenfehler oder ungewisse Ausführungen sind durch die Mehrfachkorrektur nicht abgedeckt. Aus unsicheren Käufen entstehen im Archiv keine nachgewiesenen Gewinne.

## Archivbefund

**Keine Variante hat eine positive Untergrenze.** Von den 48 Varianten mit 60-Sekunden-Abrechnung lieferten 40 eine auswertbare Stichprobe. Bei den Schwellen 1'500 und 2'000 gab es keine Signale. 16 Punktschätzungen waren positiv. Nach Belastung sämtlicher unklarer Ausführungen waren alle 40 Ergebnisse negativ. Bei allen 40 enthalten beide simultanen 95-%-Bereiche null.

Ausgewählte Ergebnisse in USD nach Gebühren. Die Spalte «Belastet» setzt für jede unklare Ausführung die Kosten zum Limit an. Die beiden Unsicherheitsbereiche beziehen sich auf die Spalte «Netto».

| Stück | Tiefe | Signale | Modellkäufe | Unklar | Netto | Belastet | Viertelstunden | Tage |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 0 | 1'478 | 1'255 | 177 | −281.53 | −881.73 | −728.39 bis +165.33 | −851.36 bis +288.30 |
| 10 | 450 | 267 | 232 | 34 | +68.97 | −38.09 | −117.13 bis +255.08 | −46.26 bis +184.21 |
| 10 | 500 | 215 | 186 | 28 | +52.10 | −35.14 | −114.97 bis +219.17 | −58.18 bis +162.38 |
| 10 | 550 | 166 | 144 | 22 | +58.50 | −7.19 | −88.97 bis +205.96 | −58.93 bis +175.92 |
| 25 | 500 | 215 | 188 | 26 | +125.55 | −87.34 | −291.33 bis +542.42 | −148.44 bis +399.54 |
| 50 | 500 | 215 | 188 | 26 | +250.87 | −174.90 | −582.89 bis +1'084.63 | −296.95 bis +798.69 |
| 100 | 500 | 215 | 188 | 26 | +501.45 | −350.10 | −1'166.09 bis +2'168.98 | −593.99 bis +1'596.88 |
| 100 | 450 | 267 | 234 | 32 | +669.05 | −380.71 | −1'189.32 bis +2'527.42 | −485.80 bis +1'823.90 |

Der höchste Nettobetrag bei 100 Stück und Tiefe 450 wurde nach Sichtung des Rasters ermittelt. Die Varianten verwenden überlappende Signale und sind daher nicht addierbar. Der Kauf von zehn Stück bei Tiefe 500 lag an sechs der acht Tage im Plus. Nach Weglassen des stärksten Tages bleiben +24.59 USD. Werden nur die unklaren späteren Verlierer als ausgeführt behandelt, ergibt sich über alle Tage −9.74 USD. Im separaten Archiv mit 30-Sekunden-Abrechnung blieben alle 48 Punktschätzungen negativ. Die Unterschiede lassen sich nicht eindeutig dem Abrechnungsfenster zuordnen.

## Reproduktion und Live-Kontrolle

`python -m operations.analysis.updown_exit_thresholds` schreibt die [Archivauswertung](../../data/results/updown_exit_thresholds_20261220.json). Mit `--live` liest das Programm die vorhandenen Aufnahmen und schreibt `data/live/btc500_20261220/thresholds.json`. Die Auswertung verändert den laufenden Sammler nicht. Von 576 vorgesehenen Terminen entfallen zehn auf den Vorlauf und 566 auf die neue Kontrolle. `prior` und `prospective` trennen die beiden Reihen nach Marktstart. Die Liste `starts` enthält jeweils nur Termine mit abgerechneter Zehnerentscheidung. `due` umfasst auch fällige Aufnahmen mit fehlenden Büchern oder noch offener Abrechnung. Ohne Signale gibt es kein auswertbares Ergebnis.
