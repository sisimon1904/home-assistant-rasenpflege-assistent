# Entwicklungsplan 3.22.0

## Umfang und Nachweise

Ausgangspunkt ist Version 3.21.5, Commit
`9a8b7452c9eb7d49c92e5c5fa65d86ac4d4cdba9`. Der freigegebene Plan umfasst
Winterbewertung, Datenqualität, Pflegeempfehlungen, Schnittstellen und CI.
Die vollständige Abnahme erfordert die Prüfungen des resultierenden Commits.
Ein implementiertes Paket ohne erfolgreichen Pflichtnachweis bleibt offen.

| Paket | Ziel | Nachweis |
| --- | --- | --- |
| R01 | Saisonale Wachstumsentscheidung mit stabilen Übergängen | Winter-, Frühjahr-, Sommer- und Herbstgrenzen in `test_growth_model.py` |
| R02 | Datierte Temperaturhistorie und tatsächliche Entscheidungsquelle | Wachstums- und Coordinator-Tests einschließlich fehlender Historie |
| R03 | GTS und Jahreswechsel | Gewichtung, Jahresreset und fehlende Tage in Berechnungs- und Coordinator-Tests |
| R04 | Mähstatus und Zeitfenster beachten Saison, Frost und Nässe | `test_mowing.py`, `test_coordinator.py` |
| R05 | Frostschutz in Empfehlungen und unabhängige Ventilsicherheit | `test_weather_water_regressions.py`, `test_irrigation.py` |
| R06 | Prognoseabdeckung berücksichtigt Zeitstempel und Widersprüche | Wetterregressionen einschließlich lokaler Tagesgrenzen |
| R07 | Wasserbilanz und Modellgrenzen nachvollziehbar halten | Bilanz-, Wiederanlauf- und Kalibrierungsregressionen |
| R08 | Dünge- und Pflegeempfehlungen prüfen | Berechnungs-, Planungs- und Wetterregressionen |
| R09 | Fachliche Berechnungen in Wachstum, Wetter, Boden, Mähen und Pflege trennen | Modultests und bestehende Verbraucherprüfungen |
| R10 | Daten- und Sicherheitsverträge dokumentieren | `model-contracts.md`, Übersetzungs- und Integrationstests |
| R11 | Betroffene Tests und Verbraucher auf Push prüfen | `test_ci_plan.py`, vollständige Versionsprüfung einschließlich Browser und Coverage |
| R12 | Wachstum und verwendete Temperatur erklären | Sensor-, Übersetzungs- und Dashboard-Prüfungen |

Die Reihenfolge folgt den Abhängigkeiten der Modelle. Änderungen an
Wachstumsentscheidungen betreffen auch Mäh- und Bewässerungsempfehlungen.
Die Versionsabnahme umfasst die vollständigen Python- und Browsertests sowie
die separate Home-Assistant-/HACS-Validierung. Ein Hardwaretest bleibt
gesondert nachzuweisen.

## CI

Pushes wählen betroffene Tests anhand einer expliziten Zuordnung und der
Python-Importabhängigkeiten. Unbekannte Produktionsmodule, fehlende zugeordnete
Tests und Änderungen an der CI-Auswahl starten die vollständige Prüfung.
Eine Änderung am Manifest startet ebenfalls die vollständige Prüfung.
`[ci full]` in der letzten Commit-Nachricht fordert sie ausdrücklich an.
Reine Dokumentationsänderungen benötigen keine Regressionstests.

Der Pytest-Fortschritt zeigt nach der Sammlung die Testzahl, Fortschritt und
den aktuellen Testnamen. Bei längeren Wartezeiten erscheint ein Lebenszeichen
im Minutenabstand. Die Coverage-Grenze gilt für die vollständige Prüfung.
Vor einer Versionsfreigabe sind die Ergebnisse des Versionscommits zu prüfen.

## Umsetzung in 3.22.1

| Paket | Stand und Nachweis |
| --- | --- |
| R01–R06 | Bestehende saisonale Bewertung und Wetter-/Frostverträge bleiben durch die vollständige Regression abgedeckt. |
| R07 | Saisonkoeffizient zentralisiert. Tageslicht- und Nachtanteile über Zeitgrenzen integriert. `test_soil_contracts.py` prüft Saison, Zeitumstellung und wiederhergestellte Kalibrierung. |
| R08 | Düngeentscheidung berücksichtigt Frost, Hitze, modellierte Trockenheit und hohe Bodenfeuchte sowie fehlende Eingaben. `test_care_safety_contracts.py` prüft Grenzwerte und Zeitfenster. |
| R09 | Lesende Coordinator- und Bewässerungsdiagnosen in eigene Module ausgelagert. Zustandswechsel und Ventilsteuerung bleiben in ihren bisherigen Zuständigkeiten. |
| R10 | Modellverträge und Quelldokumentation ergänzt. `test_diagnostics_contracts.py` prüft Schnittstellengleichheit und ausbleibende Schreib-/Geräteaktionen. |
| R11 | CI-Zuordnungen und Regression für die neuen Module ergänzt. Versionsabnahme erfolgt anhand der Prüfungen des Versionscommits. |
| R12 | Webdiagnose zeigt verwendete Wachstumstemperatur, Quelle, Historientage, Saison und Grund. Browserprüfung für Deutsch und Englisch ergänzt. |

Eine physische Bewässerungsprüfung bleibt für die jeweilige Installation
gesondert erforderlich. Modellwerte ersetzen keine Bodenmessung.
