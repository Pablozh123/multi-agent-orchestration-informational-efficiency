# BTC 10 Stück, Wiederholung nach der ersten Gegenprobe

**Die zehn Stück über beide Börsen zusammen ergeben im Stressmodell −15.20 USD, mit passender Schwellenrichtung −4.30 USD.** Die beste Spur ist eine ungesicherte Polymarket-Wette bei BTC 5m, wenn gleichzeitig kein neuer 15m-Markt beginnt. Die Auswertung der Teilgruppe ist nachträglich hervorgehoben. Sie bleibt ein Kandidat, ohne Beleg für eine stabile eigene Ausführung.

## Die beiden getrennten Live-Fenster

Für die Arbitrage umfasst der [erste Test](BTC10_LIVE_2026-12-19.md) 64 Marktpaare. Die erste eigenständige [Polymarket-Kontrolle](BTC10_CONTROL_2026-12-20.md) verwendet daraus nur die zweite Hälfte. Die weitere Messung von 02:00 bis 03:00 UTC erbrachte zwölf 5m-Blöcke und vier überlappende 15m-Märkte. Der maximale Zeitrest lag bei 4 ms. Alle 16 Paare rechneten gleich ab. Kein Ergebnis wurde mit einer anderen Strategie addiert.

| Regel, nach Gebühren, USD | Erste Probe | Neue Stunde |
|---|---:|---:|
| Polymarket und Limitless, erste Signale | −8.49 | −6.71 |
| Davon passende Schwellenrichtung | +2.35 | −6.64 |
| Passende Richtung schon bei der Suche | +3.79 | −6.64 |
| Verschiedene Laufzeiten, gleiche Endzeit | +0.12 | kein Signal |
| Polymarket allein, alle 5m ab Sekunde 60 | +28.31 | −2.14 |
| Polymarket allein, alle 15m ab Sekunde 60 | +0.16 | −8.14 |
| Polymarket allein, 5m ohne gleichzeitigen 15m-Start | +29.61 | +7.29 |

Die Zweibörsenwerte belasten unbekannte Ausführungen mit dem Einsatz des ersten Beins. Die Polymarket-Zeilen bewerten nur modellierte Buchkäufe und weisen die zusätzliche Belastung separat aus. Bei der Wiederholung waren drei von sechs Paaren sichtbar. Bei drei fehlte der Nachweis der Gegenmenge. Bei passender Richtung waren es je zwei. Von zwölf kurzen Einzelmärkten hatten neun einen modellierten Kauf, drei davon gewannen. Zwei Märkte hatten kein passendes Startbuch, einer verfehlte das Limit. Bei 15m verloren beide modellierten Käufe.

## Wie viel auf Limitless sichtbar und gehandelt war

Über beide Aufnahmen stimmen 80 von 80 Abrechnungen überein. Es sind 60 kurze und 20 lange Marktpaare. Nach der eigenen Verzögerung waren bei 5m in 8’548 von 9’539 Fällen alle zehn Stück sichtbar, bei 15m in 19’970 von 22’698 Fällen. Das sind **89.61 % und 87.98 %** der beobachteten Starts. Die Beobachtungen sind zeitlich abhängig und können immer wieder dieselben Orders enthalten.

Von 18 gemeldeten Limitless-Käufen erreichten drei mindestens zehn Stück. Die 41 Signale der ursprünglichen Strategie ergaben 28 vollständig sichtbare Paare. Bei keinem der 28 gab es auf Limitless in den zwei Sekunden ab der modellierten Freigabe einen passenden gemeldeten Kauf. Dazu müsste ein Käufer dieselbe Seite zum Limit oder günstiger gekauft haben. Die Quote eigener Ausführungen ist unbekannt. Der Abgleich der beiden Datenwege gilt für die erste Aufnahme. [Fallprüfung mit zweiter Verbindung](BTC10_STREAM_2026-12-19.md).

## Die verbleibende Spur

Gemeint sind die 5m-Starts fünf und zehn Minuten nach Beginn jeder Viertelstunde. Beim ersten ausreichend frischen beidseitigen Buch von Sekunde 60 bis vor 62 wird einmal die für zehn Stück günstigere Seite gewählt, bei Gleichstand Up. Nach 200 ms wird dieselbe Seite mit dem ursprünglichen Limit geprüft. Keine Wiederholung. Gehalten wird bis zur Abrechnung, ohne Absicherung.

Die Aufteilung war vor der ersten eigenständigen Gegenprobe festgelegt. In den zwei getrennten Fenstern zusammen gab es 24 geeignete Starttermine. 19 modellierte Käufe mit elf Gewinnen und acht Verlusten kosteten 73.107 USD, davon 2.107 USD Gebühren. Zwei Startbücher fehlten, zwei Limits wurden verfehlt, ein Kauf war unklar. Der Wert bei vollständiger Ausführung laut Buch beträgt +36.893 USD, bei Belastung des unklaren Kaufs +32.06845 USD. Bei acht von 19 modellierten Käufen zeigte der [öffentliche Polymarket-Feed](BTC10_CONTROL_PRINTS_2026-12-20.md) innerhalb von zwei Sekunden mindestens einen passenden fremden Kauf von zehn oder mehr. Das ist keine eigene Ausführungsquote.

Neun der zwölf Viertelstunden waren nach Belastung des unklaren Kaufs positiv. Ohne die beste Viertelstunde verbleiben +16.3224 USD, ohne die besten zwei +4.24815 USD. Explorativ wurden aus den zwölf belasteten Blockergebnissen 100’000 Stichproben zu je zwölf Blöcken mit Zurücklegen gezogen, Startwert 20261220. Die mittleren 95 % der Summen reichen von −7.46 bis +75.24 USD. Die Blöcke liegen nah beieinander und die Teilgruppe wurde nach Sichtung mehrerer Varianten hervorgehoben. Diese diagnostische Spanne berücksichtigt weder die Auswahl noch zeitliche Abhängigkeiten.

| Rückblick, UTC | 5m alle | 5m ohne gleichzeitigen 15m-Start | 15m alle |
|---|---:|---:|---:|
| 18.12. 11:15 bis 12:15 | +0.27 | −5.29 | −13.17 |
| 18.12. 12:15 bis 12:30 | +5.84 | −1.36 | −3.82 |
| 19.12. 22:55 bis 23:45 | −1.45 | +8.55 | −12.86 |

Die schwächeren älteren Ergebnisse sprechen gegen eine vorschnelle Verallgemeinerung. Nächster Test ist die isolierte 5m-Regel mit festen Zeitpunkten auf getrennten Tagen und mit gemeldeten Käufen, ohne Auswahl neuer Varianten anhand der Ergebnisse. Die Aufnahmen sind beendet. Kein Auftrag wurde platziert.

## Reproduktion

1. Die neue Aufnahme liegt in `data/live/btc10_check_20261220/`, erhoben wie [im Hauptlauf](BTC10_LIVE_2026-12-19.md) mit zwölf Blöcken. Weitere Eingaben liegen in `data/live/btc_depth_20261218/`, dessen Unterordner `last/` und `data/live/btc10_20261219/`. Verwendet werden jeweils die synchronisierten `extended/data/live/` mit abgeschlossenen Audits. Vom Projektstamm erzeugt `python -m operations.analysis.updown_ten_repeat` die [Wiederholung](../../data/results/updown_ten_repeat_20261220.json). Fehlende Abrechnungen oder unvollständige Zeitreihen der neuen Märkte müssen geklärt werden.
2. `python -m operations.analysis.updown_control_prints` prüft die öffentlichen Meldungen. `python -m operations.analysis.updown_ten_evidence` verknüpft anschliessend ausschliesslich die vier versionierten Ergebnisdateien der ersten Kontrolle, des Hauptlaufs, der Wiederholung und der öffentlichen Polymarket-Vergleiche zum [Gesamtergebnis](../../data/results/updown_ten_evidence_20261220.json). Der letzte Schritt benötigt keine Rohbücher. Prüfen mit `python -m pytest -q tests/test_updown_ten_repeat.py tests/test_updown_ten_evidence.py tests/test_updown_control_prints.py`.

## Festlegung vor 02:00 UTC am 20. Dezember 2026

Die positive [erste Gegenprobe](BTC10_CONTROL_2026-12-20.md) fiel in nur acht Viertelstunden. Frühere Buchvergleiche zeigten zudem hohe Ausfälle zweiter Beine. Geprüft wird, ob die unveränderte ungesicherte Kontrollregel auf Polymarket in einer neuen Stunde positiv bleibt. Primär BTC 5m, erster beidseitig gültiger Zeitpunkt zwischen Sekunde 60 und vor Sekunde 62, günstigere Seite, zehn Stück am ursprünglichen Preislimit, 200 ms Wartezeit und die bisherigen Gebühren. Alle zwölf 5m ab 02:00 bis vor 03:00 UTC, vier überlappende 15m separat. Zusätzliche Diagnosen mit sämtlichen bisherigen Verzögerungen, halber Tiefe und Ausfall der besten Viertelstunde. Keine Nachjustierung. Auch ein positives Ergebnis in vier weiteren Viertelstunden belegt noch keine dauerhaft profitable Regel.

Zusätzlich bei gleichen Märkten die ursprüngliche und die nach Schwellenrichtung gefilterte [Zweibörsenregel](BTC10_LIVE_2026-12-19.md) sowie die beiden vorher festgelegten Varianten im neuen Fenster erneut prüfen. Fehlende Absicherungen und fehlende Zeitdaten nach denselben Regeln belasten. Keine neue parallele Limitless-WebSocket-Erhebung in dieser Stunde.

Die Polymarket-Kontrolle zusätzlich rückblickend in allen vollständigen Aufnahmeblöcken des 18. Dezember von 11:15 bis 12:30 UTC und dem ausgelassenen Intervall vom 19. Dezember von 22:55 bis 23:45 UTC prüfen. Diese Märkte wurden für andere Strategien bereits betrachtet. Sie sind keine unabhängige neue Live-Probe. Alle Zeitfenster und beide Laufzeiten getrennt ausweisen. Tests als Paper-Modell, keine Orders.
