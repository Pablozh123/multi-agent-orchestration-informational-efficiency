# BTC 5m, verfügbare Stückzahlen und Wartezeit

## Ergebnis auf acht Tagen mit 60-Sekunden-TWAP

**Keine der untersuchten Grössen belegt einen stabilen, ausführbaren Vorteil.** Die frühere Zehnerregel verlor im Modell nach Gebühren 281.53 USD. Die grösste positive Schätzung stammt von einer seltenen Auswahl besonders tiefer Bücher. Ihr Vorzeichen kippt, wenn wir nur die Hälfte der Menge als verfügbar annehmen. Das ist eine einseitige BTC-Position bis zur Abrechnung und damit keine abgesicherte Arbitrage.

![Sichtbare Mengen zum selben Preis](../../data/results/updown_sizes_20261220.png)

Die Grundgesamtheit umfasst 1’536 Starts vom 14. bis 21. August 2026 UTC. In 34 Fällen fehlten frische Kurse im Entscheidungsfenster. Von den 1’502 auswertbaren Märkten boten 24 kein Paar für die Zehnerregel. Die Tabelle zeigt je eine Alternative auf den übrigen 1’478 Signalen. Der Nenner für die Prozentwerte bleibt gleich. Ein Kurs zählt nur, wenn die Menge zum Zeitpunkt der Entscheidung und 200 ms später zum ursprünglichen Limit verfügbar war. **Das ist eine Beobachtung der Buchmenge, keine eigene Ausführungsquote.**

| Stück | Beim Entscheid | Auch nach 200 ms | Anteil | Unklar | Gebühren USD | Modellnetto USD |
|---:|---:|---:|---:|---:|---:|---:|
| 5 | 1’255 | 1’067 | 72.2 % | 153 | 59.92 | −104.11 |
| 10 | 1’478 | 1’255 | 84.9 % | 177 | 131.26 | −281.53 |
| 20 | 1’410 | 1’199 | 81.1 % | 162 | 249.83 | −394.57 |
| 25 | 1’383 | 1’173 | 79.4 % | 155 | 305.04 | −445.90 |
| 50 | 1’254 | 1’054 | 71.3 % | 129 | 547.34 | −661.16 |
| 100 | 1’037 | 855 | 57.8 % | 102 | 880.24 | −1’630.80 |
| 200 | 720 | 593 | 40.1 % | 74 | 1’211.34 | −2’288.01 |
| 250 | 614 | 491 | 33.2 % | 67 | 1’243.77 | −3’413.70 |
| 500 | 215 | 163 | 11.0 % | 26 | 782.90 | +4’066.79 |
| 1’000 | 19 | 14 | 0.9 % | 2 | 112.33 | −2’148.02 |

Das Netto zählt die vollständig sichtbaren Käufe. Verfehlte Limits, unnutzbare Mengen und unklare Ausführungen zählen in dieser Spalte mit null. Die Untergrenze von 1 USD erklärt, weshalb fünf Stück seltener als zehn zugelassen sind. Der modellierte Preis läuft über die nötigen Stufen, einschliesslich der [Gebühren](https://docs.polymarket.com/trading/fees) pro verbrauchter Menge. Das sind Szenarien mit heutigem Faktor 0.05. Der [Marktkauf per API](https://docs.polymarket.com/trading/place-orders) verwendet für Käufe ein Dollarbudget. Eine Stückzahl im Modell entspricht keinem identischen API-Auftrag. Teilmengen, Priorität und Rundung können abweichen.

## Grössere Position oder mehrere Orders

* **500 Stück.** Im Fenster 18. bis 21. August ergaben sich +2’756.73 USD, vom 14. bis 17. August +1’310.06 USD. Von 215 zunächst ausreichenden Angeboten blieben 163 vollständig sichtbar. 26 verfehlten die nötige Menge oder das Limit, weitere 26 waren unklar. Bei halber Ankunftstiefe blieben 22 mit −527.04 USD. Die volle Belastung der 26 unklaren Käufe mit dem maximalen Einsatz ergibt −190.94 USD. Der 95-%-Bereich der Viertelstunden-Stichproben schliesst null ein.
* **Mehrere Zehnerorders.** Bei 50 Aufträgen zu je zehn auf denselben 215 Signalen waren nach 200 ms in 161 Fällen alle Lose, in 25 eine Teilmenge und in einem Fall keine sichtbar. 28 Fälle blieben unklar. Das Modell verbraucht jede Stufe einmal, ohne Nachschub und ohne zusätzlichen Zeitversatz zwischen den Teilorders. Es fasst die Gebühren auf der Gesamtmenge zusammen. Bei 9’029 sichtbaren Zehnerlosen bleiben +3’184.98 USD. Die Mindestgrenze für den ersten Zehner erklärt die abweichende Zahl unklarer Fälle. Warteschlange und echte Teilabrechnungen sind unbekannt.
* **Höhere Preisgrenze.** Mit einer vorher gesetzten, für 500 Stück über bis zu acht Stufen ausreichenden Preisgrenze steigt die Zahl der sichtbaren Käufe auf 1’109 und das Ergebnis fällt auf −19’397.61 USD. Dabei ändern sich auch die beteiligten Märkte. Die Differenz ist kein reiner Preisaufschlag. Entsprechend ergeben sich bei 100 Stück −3’101.87 USD, bei 1’000 Stück −33’366.44 USD.
* **Öffentliche Abschlüsse.** Bei den 215 Signalen wurde in den ersten 250 ms nach modellierter Ankunft kein vergleichbarer Kauf von 500 Stück gemeldet, auch kumuliert keiner. Innerhalb von zwei Sekunden gab es vier passende Einzelkäufe und in sieben Märkten kumuliert 500 Stück. Bei zehn Stück waren es 44 bzw. 168 passende Einzelkäufe in den zwei Fenstern. Geprüft wurden dieselbe Seite und das vorher festgelegte Limit. Gleiche Handelsmeldungen sind zusammengefasst. Das zeigt, wie häufig jemand anderes diese Menge tatsächlich nachfragte. Es sagt wenig darüber aus, ob wir sie hätten kaufen können. [Belege der Tiefenprüfung](../../data/results/updown_depth_prints_20261220.json) und [Ausgangsstichprobe](../../data/results/updown_size_prints_20261220.json).

Die Grössenwahl verändert die Marktauswahl. Die [gesonderte Gegenprobe](BTC_TIEFENFILTER_2026-12-20.md) prüft deshalb die Zehnerregel bei mindestens 500 angebotenen Anteilen.

## Welche Beschleunigung lohnt sich im Modell?

Die [Ankündigung von Polymarket](https://docs.polymarket.com/changelog/predictions) nennt 150 ms zum NEX-Start und eine geplante Senkung auf 100 ms. Die tatsächlich aktive Dauer blieb ohne Order unbestätigt. Wir rechnen mit Gesamtdauern ab lokaler Entscheidung. Die künstliche Verzögerung ist darin schon enthalten. Im August galten zeitweise andere Wartezeiten. Ein Replay von 110 ms ist ein Szenario und keine im August gemessene Laufzeit.

Für den Vergleich mit 200 ms zählt jeweils nur dieselbe Menge entscheidbarer Signale bei **beiden** Wartezeiten. Beim Kauf von zehn mit dem 500er-Tiefenfilter ergab die 110-ms-Variante auf 186 Signalen +49.34 gegenüber +53.56 USD. Bei 160 ms waren es auf 187 Signalen +52.00 gegenüber +52.10 USD. Bei 500 ms auf 160 Signalen +11.77 gegenüber +20.38 USD. Die Auswahl anhand späterer Verfügbarkeit ist ausschliesslich eine Diagnose. Auf die Annahme eines schnelleren Servers lässt sich daraus kein sicherer Gewinn übertragen.

Ein Entscheidungsraster von 5 statt 50 ms verlegte in den zwei 60-Sekunden-Fenstern nur sechs bzw. zehn Entscheidungen nach vorne. Keine davon wechselte die Seite. Das Netto der Zehnerregel veränderte sich vom 14. bis 17. August von −326.69 auf −319.18 USD und blieb vom 18. bis 21. August bei +45.16 USD. Ein bereits vor Sekunde 60 gültiges Buch löst in beiden Varianten bei Sekunde 60 aus.

## Lokale Messung am 20. Dezember

In sieben vollständigen neuen Märkten lag das Alter der 8’880 verglichenen Zeitstempel beim Empfang im Median bei 18 ms. Das 95. Perzentil lag bei 460 ms. Von 1’113 Meldungen über 100 ms entfielen 1’063 auf einen Markt. Die Restabweichung beim Zeitabgleich betrug höchstens 3 ms. In allen sieben Fällen war der erste zulässige Zehnerentscheid schon bei Sekunde 60 möglich. Die direkte Auswertung jeder Meldung hätte hier 0 ms gewonnen. [Empfang und Raster](../../data/results/updown_size_latency_20261220.json) mit `python -m operations.analysis.updown_size_latency --through 1797792000`.

In einem [zweiten Versuch mit zwei öffentlichen WebSockets](../../data/results/updown_dual_20261220.json) wurden in sechs begrenzten Zeitfenstern in zwei BTC-Märkten 98’540 eindeutig zuordenbare Buchmeldungen verglichen. Gleich sein mussten Token, Börsenzeit und die gespeicherten acht besten Stufen beider Seiten. Identische Wiederholungen je Verbindung entfielen. Der absolute Empfangsabstand hatte einen Median von 2 ms und ein 95. Perzentil von 116 ms. Die frühere Meldung zu verwenden hätte im Durchschnitt 18.803 ms gegenüber A und 1.123 ms gegenüber B gespart. Die Verbindungen werden je Fenster neu aufgebaut. Die 98’540 Meldungen sind keine unabhängigen Märkte. Lokale CPU-Last, Netz und Server lassen sich nicht trennen. Die laufende Hauptmessung wurde nicht auf den schnelleren Feed umgestellt.

Lokal reproduzierbar mit `python -m operations.collectors.updown_dual` auf den Aufnahmen unter `data/live/btc_dual_20261220`. Die explizite Option `--capture` fügt drei neue Fenster zu je 18 Sekunden hinzu. Beide Verbindungen verwenden dieselbe monotone Zeitbasis. Nur die relative Differenz ist hier aussagekräftig.

Am ehesten lohnt sich eine zweite, separat synchronisierte Verbindung zum Erkennen verspäteter Bücher. Beide Bücher sollten vollständig und gültig sein. Einzelne Änderungen aus zwei Streams ohne geprüfte Reihenfolge zu mischen kann falsche Tiefe erzeugen. Ein [näherer Standort](https://docs.polymarket.com/api-reference/geoblock) wurde nicht gemietet oder getestet. Vor einer Standortentscheidung braucht es parallele Empfangsmessungen an beiden Orten. Die Messung hier enthält weder die Signierung noch den Versand oder die Antwort einer eigenen Order.

## Reproduktion

Für die ursprünglichen Archivdateien gilt die [Anleitung zum Zehnertest](BTC500_2026-12-20.md). Die zusätzlichen Tage stammen aus derselben [festen PMData-Version](https://huggingface.co/datasets/mileswangs/polymarket-btc-updown-5m-orderbook-tick-data/tree/f846bf0a142e3697b463b28f327542d315ea0d7f). Die Up-Seite stammt aus dem Archiv. Die Down-Angebote entsprechen den komplementären Up-Geboten. Die Empfangsuhr gehört dem Datenanbieter. Ältere Bücher als 100 ms, Unterbrüche und widersprüchliche Stände werden nicht als ausführbar behandelt.

1. Unter Python 3.14 im Projektstamm `python -m operations.collectors.updown_size_history` für 14. bis 17. August und `python -m operations.collectors.updown_depth_history` für die getrennte 30-Sekunden-Kontrolle. Eigene Datenordner `data/live/btc_size_history` und `data/live/btc_depth_history`.
2. `python -m operations.analysis.updown_size_books` nacheinander ohne Option, mit `--earlier` und mit `--holdout`. Die kompakten Bücher unter `data/live/btc_size_books` enthalten keine Ausgänge. Die ursprünglichen 736 Entscheidungen müssen zeitlich und preislich exakt passen.
3. `python -m operations.analysis.updown_sizes` für [beide 60-Sekunden-Fenster](../../data/results/updown_sizes_20261220.json), `python -m operations.analysis.updown_size_chart` für die Abbildung. `python -m operations.analysis.updown_depth_filter` für [Gesamttabelle, Teilorders und Kontrollreihe](../../data/results/updown_depth_filter_20261220.json). Einzelne öffentliche Käufe mit `python -m operations.analysis.updown_size_prints` und `python -m operations.analysis.updown_depth_prints` prüfen.
4. Den laufenden 576-Termine-Test nicht duplizieren. `python -m operations.analysis.updown_sizes --live` und `python -m operations.analysis.updown_depth_filter --live` werten ausschliesslich abgeschlossene, gültige Termine offline aus. Ergebnisse in `data/live/btc500_20261220/sizes.json` und `depth.json`. Die Hauptprüfung mit `python -m operations.analysis.updown_offset_live` bleibt unverändert.

## Prüfplan vor dem Grössenvergleich

Der [Zehnertest](BTC500_2026-12-20.md) war vom besten Tag abhängig. Für den Grössenvergleich bleiben Entscheidung, Richtung und ursprünglicher Zeitpunkt der Zehnerregel unverändert. Jeweils ein hypothetischer Kauf von 5, 10, 20, 25, 50, 100, 200, 250, 500 oder 1’000 Anteilen. Alternativen werden niemals addiert. Mehrere Aufträge auf dieselbe Liquidität dürfen diese nur einmal verbrauchen. Keine echte Ausführung.

1. Primär zum unveränderten Zehnerlimit prüfen, bei welchen Signalen die Menge sowohl beim Entscheid als auch 200 ms später zum Limit sichtbar war. 0.05 Gebührenfaktor, mindestens fünf Stück und 1 USD, je höchstens acht Preisstufen. Keine Teilfüllungen. Unklare Fälle gesondert ausweisen. Vergleich mit halber Menge im Buch und mit je Grösse selbst gewähltem gerade ausreichendem Limit aus dem ursprünglichen Buch. Beim tieferen Einstieg die Zusatzkosten durch den Preiswechsel ausweisen.
2. Das bekannte Fenster vom 18. bis 21. August 2026 separat auswerten. Unberührte Gegenprobe vom 14. bis 17. August 2026 UTC mit identischem Ausschnitt und strikt denselben Regeln. Die Zehnerregel bei 200 ms bleibt der Massstab. Zusätzliche Grössen und Geschwindigkeiten sind explorativ. Keine nachträgliche Auswahl des besten Tages. Kein Ergebnis aus diesen Fenstern zählt für den laufenden Live-Test.
3. Gesamtdauern von 100, 110, 125, 150, 155, 160, 175, 200, 250, 350, 500 und 1’000 ms als Szenarien. Zusätzlich dieselben Entscheidungen vergleichen, wenn für alle verglichenen Zeitpunkte frische Mengen vorliegen. Gewinne nach Gebühren, ohne besten Tag sowie unter ungünstiger Ausführung unklarer Käufe prüfen. Die Empfangszeit des Archivs und die lokal gemessene Latenz bleiben getrennt. Mit dem ursprünglichen 50-ms-Raster vergleichen wir eine Entscheidung auf einem 5-ms-Raster.
4. Grössere beobachtete Einzelkäufe bei späteren Handelsmeldungen dienen als Plausibilitätsprüfung. Fremde Trades, eigene Modellkäufe und echte Ausführungen auseinanderhalten.
