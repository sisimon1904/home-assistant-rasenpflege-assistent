# Verträge der Berechnungsmodelle

Diese Übersicht beschreibt die Grenzen der reinen Berechnungen und ihrer
Anbindung an Home Assistant. Die Implementierung und ihre Tests bleiben die
maßgebliche Quelle für konkrete Grenzwerte.

| Bereich | Eingaben und Einheiten | Ergebnis und Verhalten bei fehlenden Daten |
| --- | --- | --- |
| `growth.py` | Lokales Datum, GTS in °C·d, Luft- und Bodentemperatur in °C, Bodenfeuchte in %, datierte Tageswerte mit Quelle | Wachstumszustand, verwendete Temperatur und Quelle, Anzahl der Historientage, Saison und Grund. Fehlende Lufttemperatur führt zu `collecting_data`. |
| `weather.py` | Normalisierte Prognosen mit Zeitstempeln, Temperaturen in °C, Niederschlag in mm, Wind in m/s | Zeitlich passende Prognosen und Abdeckung. Fehlende oder widersprüchliche Werte bleiben unbekannt. |
| `soil_model.py` | Bodenprofil, Wurzelraum und Wasserflüsse in mm | Begrenzter Wasservorrat mit getrennten Zu- und Abflüssen. |
| `watering.py` | Boden- und Wetterwerte, Fläche in m², Saison und Wachstum | Bewässerungsempfehlung. Frost, fehlende Lufttemperatur und Winter pausieren die reguläre Empfehlung. Ein mm auf einem m² entspricht einem Liter. |
| `mowing_rules.py`, `care_rules.py` | Wachstumsphase, Datum, GTS und letzte Pflegeereignisse | Mäh- und Düngeempfehlungen mit saisonalen Grenzen. Unvollständige GTS verhindert die Frühjahrsdüngung. |
| `calculations.py` | Bestehende Funktionsnamen | Kompatibilitätsmodul für bisherige Aufrufer. |
| `mowing_plan.py` | Lokale Zeitfenster, Wetterprognosen, Nässe- und Frostinformationen | Bedingte Mähfenster mit Sperrgründen. Fenster lösen keine Mäheraktion aus. |
| `planning.py` | Lokale Zeitpläne und Verbrauchsdatensätze mit Zeitzone | Zeitfenster und periodische Summen. Unbekannte Mengen und geschätzte Tageszuordnungen bleiben gekennzeichnet. |
| `irrigation.py` | Gültige HA-Eingänge, Ventilstatus, Zeitplan, Messung und gespeicherter Sitzungszustand | Der Controller prüft eigene Sicherheitsbedingungen vor Start und Fortsetzung sowie während der Sitzung. Nur das eigene Ventil wird geschaltet. |
| `coordinator.py` | HA-Entitäten, zwischengespeicherte Prognosen und persistierter Zustand | Normalisiert Eingaben, aktualisiert Modelle und veröffentlicht Entitäten. Die tatsächlich zur Wachstumsentscheidung verwendete Quelle wird gesondert angezeigt. |
| `storage.py` | Serialisierte Zustandsmomentaufnahme | Bestätigt gespeicherte Daten durch erneutes Lesen. Fehler bleiben für die aufrufende Transaktion sichtbar. |

## Wasser- und Düngeverträge

Der saisonale Pflanzenkoeffizient berücksichtigt Monat, Temperatur und
Exposition. Die geschätzte tägliche Verdunstung wird zu 85 % dem Tageslicht
und zu 15 % der Nacht zugeordnet. Lokaler Sonnenmittag ist eine Näherung.
Zeitintervalle werden über Mitternacht und Zeitumstellungen integriert.
Bei längeren Datenunterbrechungen ist die zeitliche Verteilung eines kumulierten
Regenzuwachses unbekannt. Die begrenzte Bilanzintegration kann dadurch den
Abfluss überschätzen. Die Datenlücke bleibt in der Diagnose ausgewiesen.
Kalibrierungen verwenden denselben gespeicherten Sensorzeitpunkt nach einem
Neustart nicht erneut.

Eine fällige Düngung wird bei Frost, mindestens 28 °C Lufttemperatur,
unter 35 % oder ab 95 % modelliertem pflanzenverfügbarem Bodenwasser
zurückgestellt. Hohe Modellwerte beweisen keine Staunässe. Fehlende
erforderliche Eingaben verhindern eine Empfehlung. Die zusätzliche
Bewässerungsprüfung berücksichtigt Regen und den aktuellen Wasserbedarf.

Lesende Diagnosen liefern Erklärungen und Schätzungen. Ausschließlich
der Bewässerungscontroller darf Sitzungen verändern oder das eigene
Ventil schalten.

## Wachstum und Saison

Die saisonale Bewertung gilt für gemäßigte Rasenstandorte. Ein kurzer milder
Winterabschnitt kann langsames Wachstum ergeben. Reguläres aktives Wachstum
erfordert eine ausreichend lange Folge warmer abgeschlossener Tage. Im
Frühjahr werden zusätzlich GTS und vorhandene Frostinformationen berücksichtigt.
Eine Bodentemperatur kann die aktuelle Entscheidung begrenzen. Die Historie
verwendet datierte Tageswerte derselben Lufttemperaturquelle. Alte gespeicherte
Werte ohne solche Nachweise ersetzen keine bestätigte Historie.

## Zeit und Fehlerfälle

Kalendertage und Zeitpläne richten sich nach der HA-Zeitzone. Verstrichene
Zeit wird über tatsächliche Zeitpunkte berechnet. Fehlende, veraltete oder
widersprüchliche Daten bleiben in der Diagnose erkennbar. Eine Empfehlung
schaltet keine Geräte. Die Sicherheitsprüfung des Bewässerungscontrollers
bleibt für manuelle und automatische Sitzungen eigenständig wirksam.

## Prüfungen bei Änderungen

Änderungen an einem Modell benötigen Tests für Normalfälle, Grenzwerte,
fehlende Eingaben und betroffene Verbraucher. Besonders relevant sind
Jahreswechsel, Zeitumstellungen, Frost, fehlende Historie und Wiederanlauf.
Öffentliche Entitäten, Aktionsfelder und gespeicherte Daten bleiben kompatibel.
Die [Quellcode-Übersicht](source-code.md) beschreibt die Zuständigkeiten.
