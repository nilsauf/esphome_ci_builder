# ESPHome GitHub Bridge 0.9.0

Kopple den ESPHome Device Builder mit dem lokalen Home-Assistant-Add-on. Wähle im Device Builder **Installieren**. Sobald ein Kompilierauftrag beim Empfänger eintrifft, startet das Add-on einen eigenen GitHub-Actions-Lauf. Nach der Kompilierung schickt die Brücke die Firmware an ESPHome zurück. OTA, USB und der manuelle Download bleiben lokal.

Für die Verbindung zwischen Add-on und Runner genügen ausgehende HTTPS-Anfragen an GitHub. Du brauchst ein privates GitHub.com-Repo und einen darauf beschränkten Token. Ein weiteres Konto, ein VPN, eine öffentliche IP und Portweiterleitungen entfallen.

**Stand des Prototyps**

Die Offline-Tests verbinden Add-on und Runner über eine lokale Simulation der GitHub-API. Ein vollständiger Durchlauf mit GitHub, HA OS und einem echten ESPHome-Paar steht aus. Prüfe zuerst den Selbsttest und anschließend die Probe per manuellem Download. Der Adapter hängt von den internen CLI-Aufrufen und Projektpfaden der ESPHome-Version ab.

## Dashboard

- **Übersicht** zeigt den Empfänger, das Repository, den aktuellen oder letzten Build, die Cache-Belegung und die letzten vier Ergebnisse. **Neuer Build** öffnet die Geräteauswahl, wenn der Direktbuild aktiviert und der Empfänger gekoppelt ist.
- **Verlauf** zeigt die letzten 100 abgeschlossenen Builds dieser Brücke. Suche nach YAML, Kennung oder GitHub-Lauf und filtere nach Ergebnis. Der Link öffnet den zugehörigen Lauf in GitHub Actions.
- **Cache** zeigt Größe, Anzahl und letzten Zugriff je YAML auf dem Standardbranch. Die Anzeige trennt Toolchains und Compiler-Objekte. Soweit GitHub die Werte meldet, zeigt der Ring auch den übrigen Cache des Repos und den freien Speicher. Bei fehlender Zuordnung zum lokalen Verlauf steht am Eintrag eine kurze Kennung.
- **Einstellungen** enthält die aktiven Werte, den Verbindungstest, die Kopplungsverwaltung und die Anleitung mit Repo-Vorlage. Ohne eingetragenes Repo öffnet die Anleitung auch auf der Übersicht.

**Fortschritt lesen**

Der Balken zählt abgeschlossene Phasen. Die Markierungen stehen für Runner-Start, Projektübertragung, Vorbereitung mit Cache-Abruf, Kompilierung und Rückgabe. Der aktuelle Schritt ist hervorgehoben. Die Kompilierung kann deutlich länger dauern als die anderen Schritte. Die Uhr zeigt die bisherige Laufzeit. Der Countdown darunter bezieht sich auf das Übertragungslimit. Die Compiler-Ausgabe bleibt in ESPHome.

Die Ansicht fragt den lokalen Status alle zwei Sekunden ab. Kurze Phasen können zwischen zwei Abfragen liegen. Die Cache-Daten werden bei geöffneter Übersicht oder Cache-Ansicht etwa jede Minute aktualisiert. **Aktualisieren** fordert frühestens nach zehn Sekunden neue Daten von GitHub an. Nach erfolgreichem Build oder Clean fragt die Brücke beim nächsten Abruf erneut an. GitHub kann die Cache-Sicherung erst später anzeigen. Bei einem Fehler bleiben verfügbare Messwerte mit Zeitstempel und Warnung sichtbar.

**Cache im Dashboard löschen**

1. Öffne **Cache** und wähle in der Zeile einer YAML **Löschen**. Bei gleichnamigen Dateien hilft die kurze Kennung aus dem Verlauf. **Gesamten Cache löschen** betrifft alle YAMLs dieser Brücke auf dem angezeigten Standardbranch. Die als **Sonstige** ausgewiesenen GitHub-Caches bleiben erhalten.
2. Prüfe im Dialog die Auswahl, das Repository, den Branch, die Anzahl der Einträge und die Speichergröße. Bestätige die Löschung oder wähle **Abbrechen**. Während eines Builds, einer Bereinigung oder bei fehlenden aktuellen Daten ist die Aktion gesperrt. Bei einer veralteten Auswahl wähle **Aktualisieren** und prüfe sie erneut.
3. Das Add-on setzt die Cache-Kennung zurück und löscht alle gespeicherten Versionen der betroffenen Toolchains und Compiler-Objekte, auch bei deaktiviertem Cache. Die Ansicht aktualisiert sich automatisch. GitHub kann die Belegung verzögert melden. Bei einer unvollständigen Löschung bleibt der alte Cache gesperrt. Prüfe die Actions-Schreibrechte und wiederhole die Löschung.

Die Aktion startet keinen Runner. YAML-Dateien, lokale Build-Dateien, Firmware, Kopplung und Verlauf bleiben erhalten. Für die zusätzliche lokale Bereinigung verwende **Clean Build Files** in ESPHome. Der nächste Build einer bereinigten YAML kann länger dauern.

**Verlauf und Datenschutz**

Ein Build zählt als erfolgreich, sobald der lokale Empfänger die Firmware übernommen hat. Das Flashen erfolgt separat in ESPHome. Nach einem unerwarteten Neustart kennzeichnet die Brücke einen offenen Eintrag als **Unterbrochen**. Die angezeigte Mindestdauer reicht bis zur letzten gespeicherten Phase.

Die Datei `/data/build-history.json` enthält lokal den YAML-Dateinamen, den Hash des relativen Pfads, Repository, Lauf-ID, Startzeit, Dauer, Phase, Ergebnis und Cache-Status. Projektinhalt, Compiler-Ausgabe und Token bleiben aus dem Verlauf heraus. **Kopplung löschen** lässt den Verlauf bestehen. Die Repo-Vorlage enthält ausschließlich die freigegebenen Quelldateien.

## Update von 0.8.0

Ersetze nach Abschluss laufender Builds den kompletten lokalen Ordner `bridge/` einschließlich `repo-assets.zip` und baue das Add-on neu. Behalte die Add-on-Daten. Kopplung, Verlauf, Einstellungen und vorhandene Caches bleiben erhalten. Der Workflow und der Runner aus 0.8.0 sind kompatibel. Der vorhandene Token benötigt wie beim ESPHome-Clean **Actions → Read and write**.

## Update von 0.7.0

Beende laufende Builds und sichere die Add-on-Daten. Ersetze den lokalen Ordner `bridge/` vollständig einschließlich `repo-assets.zip` und baue das Add-on neu. Aktualisiere auch das private Build-Repo mit der passenden Vorlage. Der neue Runner meldet den Beginn der Kompilierung sofort nach der Cache-Vorbereitung. Der bisherige Runner meldet ihn erst mit dem ersten regulären Log-Block.

Einstellungen, Kopplung und Cache-Schlüssel bleiben verwendbar. Der Verlauf beginnt mit den ab Version 0.8.0 angenommenen Builds. Ältere GitHub-Läufe werden nicht importiert.

## Update von 0.6.0

Beende laufende Builds und sichere die Add-on-Daten. Aktualisiere den gesamten Inhalt des privaten Build-Repos und den kompletten lokalen Ordner `bridge/` einschließlich `repo-assets.zip` gemeinsam auf 0.9.0. Baue das Add-on neu. Die neue Version übermittelt Build-Optionen im verschlüsselten Projekt und setzt das Zeitlimit im Workflow. Der bisherige Workflow und das bisherige Übertragungsprotokoll sind damit inkompatibel.

Die fünf bisherigen Einstellungen, die Kopplung und die vorhandenen YAML-Caches bleiben verwendbar. Neue Optionen übernehmen ihre Standardwerte. Prüfe nach dem Neustart **Aktive Einstellungen** und teste die Probe über **Installieren → Manuell herunterladen**.

## Update von 0.5.x

1. Beende alte Builds und sichere die Add-on-Daten. Ersetze den Workflow, die lokale Action, `runner.py`, `build_cache.py`, `bridge/`, Tests und Beispiele gemeinsam durch die neue Version. Entferne die alte Netzwerk-Beispielregel aus dem Repo.
2. Erweitere den auf das Build-Repo beschränkten Token um **Contents → Read and write**. **Actions → Read and write** bleibt erforderlich. Die alte und die neue Übertragung sind inkompatibel.
3. Übernimm den kompletten Ordner `bridge/` mitsamt `repo-assets.zip` in den bisherigen lokalen App-Ordner. Lade den Store neu und aktualisiere bzw. baue das Add-on neu. Behalte die App-Daten. Die gespeicherte Kopplung und die bisherigen YAML-Cache-Schlüssel bleiben verwendbar.
4. Entferne alte Optionen für Netzwerkschlüssel, Leerlauftimer und automatischen Stopp. Entferne auch die beiden früheren OAuth-Secrets aus GitHub und widerrufe nicht mehr benötigte Tailscale-Zugänge. Das Add-on verwendet sie ab 0.6.0 nicht mehr.

## 1. Privates Build-Repo und Token

1. Entpacke das Gesamtpaket und kopiere den **Inhalt** von `esphome-gha/` in die Repo-Wurzel. Alternativ liefert das installierte Add-on unter **Einstellungen → Eigenes Build-Repo einrichten → Repo-Vorlage herunterladen** den kompletten Inhalt direkt. Der versteckte Ordner `.github/` muss enthalten sein. Die [Anleitung im Add-on](bridge/DOCS.md) beschreibt GitHub Desktop und GitHub CLI.
2. Prüfe das Repo und erlaube ausschließlich vertrauenswürdigen Personen Schreibzugriff. Verwende ein eigenes privates Repo für die Brücke. Veröffentliche den Code auf dem Standardbranch und aktiviere Actions. Geräte-YAMLs, `secrets.yaml`, Token und HA-Daten gehören in keinen Commit.
3. Der Workflow benötigt für den integrierten `GITHUB_TOKEN` das Recht `contents: write` für Release-Dateien. Der Workflow setzt es explizit. Organisationsrichtlinien dürfen es nicht blockieren. Du brauchst keine selbst angelegten Actions-Secrets.
4. Erstelle einen [Fine-grained Personal Access Token](https://github.com/settings/personal-access-tokens/new) nur für dieses Repo. Wähle **Actions → Read and write** für Start, Status, Abbruch und Cache-Löschung und **Contents → Read and write** für die Entwürfe. Der Token hat damit auch Schreibzugriff auf Repo-Inhalte. Verwende eine begrenzte Laufzeit und speichere ihn nur im Add-on.

## 2. Selbsttest auf GitHub

Wähle unter **Actions → ESPHome Remote Build → Run workflow** den Standardbranch. Lass die Textfelder `release_id`, `channel` und `bridge_public` leer. Der Selbsttest verbraucht Runner-Minuten und führt folgende Prüfungen aus.

- Einen unveröffentlichten Release-Entwurf anlegen, 64 KiB verschlüsselte Zufallsdaten hochladen, mit geprüftem Bot-Absender zurücklesen und den Entwurf löschen.
- Das Add-on für amd64 bauen, den offiziellen Empfänger starten, Pairing-Banner, CLI-Umleitung und Firmware-Rückgabe lokal mit Testdaten prüfen.
- `examples/probe.yaml` für ESP32 zweimal mit getrennten Arbeitsverzeichnissen kompilieren. Der zweite Durchgang lädt die verschlüsselten Cache-Archive des ersten. Die Zeiten stehen im Workflow-Log.

Dieser Selbsttest prüft den eingebauten Workflow-Token. Die Add-on-Berechtigungen, die tatsächliche Gerätekopplung und die Wiederverwendung des GitHub-Caches über mehrere Läufe prüfst du mit den nächsten Schritten.

## 3. Add-on installieren und koppeln

Kopiere den kompletten Ordner `bridge/` in die Freigabe `local_apps` deiner HA-OS-Installation. Im Terminal der entsprechenden HA-App muss `/local_apps/bridge/config.yaml` vorhanden sein. Auf älteren Systemen heißt der bereitgestellte Ordner `/addons`. Lade den App-Store neu. Installiere **ESPHome GitHub Bridge** unter den lokalen Apps und aktiviere den Start beim Booten.

Ändere die Werte in Home Assistant unter **Konfiguration**. Speichere sie und starte das Add-on nach Abschluss laufender Builds neu. In der Weboberfläche zeigt **Aktive Einstellungen** die verwendeten Werte ohne Token an. Für den ersten Build genügen Repo und Token.

| Option | Standard | Wirkung und Grenzen |
| --- | --- | --- |
| `repository` | leer | URL des privaten GitHub.com-Repos oder `Eigentümer/Repo`. |
| `github_token` | leer | Fine-grained Token nur für dieses Repo mit Lese- und Schreibzugriff auf Actions und Contents. |
| `workflow_file` | `esphome-remote.yml` | Dateiname in `.github/workflows/` auf dem Standardbranch, ohne Pfad. Bei Umbenennung auch im Repo ändern. |
| `listen_lan` | `true` | Empfang auf allen IPv4-Schnittstellen. Bei `false` nur auf `127.0.0.1`. |
| `build_port` | `16055` | Freier TCP-Port von 1024 bis 65535. 18099 ist für Ingress reserviert. Port auch in der ESPHome-Kopplung ändern. |
| `direct_build_enabled` | `true` | Geräteliste und **Neuer Build** im Add-on. Bei `false` bleiben Builds aus der ESPHome-Oberfläche möglich. |
| `esphome_slug` | `5c53de3b_esphome` | Kennung des lokalen Device Builders für Geräteliste und Direktbuild. |
| `runner_start_timeout_minutes` | `10` | 1 bis 30 Minuten ab Workflow-Startanforderung bis zum Runner-Schlüssel, einschließlich GitHub-Warteschlange. |
| `build_timeout_minutes` | `25` | 5 bis 60 Minuten für Cache-Abruf, Kompilierung und Ergebnis-Upload. |
| `compile_process_limit` | `0` | 0 für automatische Auswahl durch ESPHome. 1 bis 16 als Vorgabe für parallele Compiler-Prozesse im selben Build. Eine explizite Einstellung in der Geräte-YAML hat Vorrang. |
| `cache_enabled` | `true` | Verschlüsselte GitHub-Caches je Haupt-YAML wiederherstellen und sichern. |
| `cache_mode` | `all` | Bei aktivem Cache beide Gruppen, mit `tools` nur Toolchains oder mit `objects` nur Compiler-Objekte übertragen. Clean entfernt immer beide Gruppen der betroffenen YAML. |
| `ccache_size_mb` | `512` | 64 bis 2048 MB je ccache-Verzeichnis auf dem Runner. Für den gesamten GitHub-Speicher gilt eine separate Grenze. |
| `log_interval_seconds` | `12` | Alle 10 bis 60 Sekunden neue Compiler-Ausgabe hochladen. Startmeldung und letzter Block gehen sofort an GitHub. |
| `poll_interval_seconds` | `5` | Alle 3 bis 30 Sekunden nach neuen Dateien auf GitHub sehen. Kürzere Intervalle verbrauchen mehr API-Anfragen. |

**Beispiele für die Anpassung**

- **Schnellere Rückmeldung** – Mit `log_interval_seconds: 10` und `poll_interval_seconds: 3` beträgt die reguläre Wartezeit für neue Zeilen bis zu etwa 13 Sekunden zuzüglich API-Laufzeit. Die Kompilierung selbst läuft unverändert.
- **Langer erster Build** – Mit `build_timeout_minutes: 40` wartet das Add-on ab Projektübertragung bis zu 45 Minuten. Das GitHub-Joblimit beträgt 60 Minuten einschließlich Vorbereitung und Cache-Sicherung. Die Zeitlimits sind Obergrenzen. Ein fertiger Build geht sofort zurück.
- **Wenig Arbeitsspeicher auf dem Runner** – Probiere `compile_process_limit: 1`, damit ESPHome nur einen Compiler-Prozess gleichzeitig startet.
- **Kleinere Cache-Übertragungen** – Mit `cache_mode: tools` bleiben die Toolchains im GitHub-Cache und die Compiler-Objekte werden pro Build neu erzeugt.
- **Nur ein HA-Host** – Bei lokaler Kopplung mit `127.0.0.1` kannst du `listen_lan: false` wählen. Falls du ausschließlich aus ESPHome installierst, kannst du zusätzlich `direct_build_enabled: false` setzen.

### Verbinden und testen

1. Wähle nach dem Neustart **Einstellungen → GitHub prüfen**. Dies bestätigt Leserechte, privates Repo und aktiven Workflow. Die Schreibrechte werden beim ersten Build benötigt.
2. Öffne im originalen Device Builder **Settings → Send builds → Pair with a build server**. Verbinde die LAN-IP des HA-Hosts und den angezeigten TCP-Port (Standard **16055**). Auf demselben Host im Host-Netz geht auch **127.0.0.1**. Vergleiche den Fingerabdruck vor der Eingabe des Einmalschlüssels. Bei abgelaufenem Kopplungsfenster starte die ungekoppelte App neu.
3. Warte auf **Connected**. Aktiviere die automatische Weiterleitung, nur die Brücke als aktiven Empfänger, `exact_required` und keinen lokalen Pool. Device Builder, Add-on und Workflow müssen dieselbe ESPHome-Version verwenden. Passe das Basisimage in `bridge/Dockerfile`, `IMAGE` in `bridge/remote.py` und `ESP_IMAGE` im Workflow bei Bedarf gemeinsam an und teste erneut.
4. Kopiere [examples/probe.yaml](examples/probe.yaml) als Testgerät in die oberste Ebene des Device Builders. Wähle **Installieren → Manuell herunterladen** und prüfe die Build-Ausgabe. Flashe die Probe nicht. Wiederhole den Download nach Ende des Workflows und prüfe den Cache.

### Welche Werte bleiben fest?

Die Brücke prüft ein privates GitHub.com-Repo und verwendet dessen Standardbranch. Das begrenzt, welcher Workflow das entschlüsselte Projekt erhält. API-Host, Docker-Image und Befehlszeile sind im Code vorgegeben. ESPHome-Version, Protokoll und Pfade müssen zwischen Empfänger und Runner übereinstimmen. Schlüsselverwaltung, Prüfung des Absenders, Löschung der Entwürfe und Größenlimits schützen die Übertragung und bleiben aktiv.

Die Brücke wartet fünf Minuten über das Build-Limit hinaus auf die Übertragung. Der GitHub-Job erhält insgesamt zwanzig Minuten zusätzlich zum Build-Limit. Für den manuellen Selbsttest gilt die Workflow-Voreinstellung von 45 Minuten. Er bezieht keine persönlichen Einstellungen aus Home Assistant.

## 4. Wie die Dateiübertragung funktioniert

Für jeden Auftrag erzeugt das Add-on einen unveröffentlichten **Release-Entwurf** mit zufälligem Namen `esp-build-…`. Die Teilnehmer verwenden ausschließlich die GitHub-API und die von GitHub signierten Downloadadressen. Zwischen den beiden Rechnern wird keine direkte Verbindung aufgebaut.

| Schritt | Daten und Zweck |
| --- | --- |
| Start | Die Brücke prüft das private Repo und startet per `workflow_dispatch` den Standardbranch mit Entwurfs-ID, zufälliger Kennung, öffentlichem Einmalschlüssel, Job-Zeitlimit und Cache-Schalter. GitHub liefert die Lauf-ID. |
| Schlüsselaustausch | Der Runner legt seinen öffentlichen Schlüssel mit Lauf-ID, Protokoll und ESPHome-Image als `hello-<run>.json` ab. Die Brücke prüft den Bot-Absender und die Zuordnung. Beide Seiten nutzen X25519 und HKDF-SHA-256 für einen gemeinsamen Schlüssel pro Auftrag. |
| Projekt | `project.enc` enthält den relativen Pfad, das Datenverzeichnis, die geprüften Build-Optionen, bei aktivem Cache die YAML-spezifischen Cache-Angaben sowie das gepackte Projekt. Der Runner lädt und entschlüsselt das Paket, prüft die Pfade und kompiliert in einem neuen Docker-Container. |
| Logs | `log-0000.enc`, `log-0001.enc` usw. enthalten die Ausgabe in Reihenfolge. Die Brücke leitet die Zeilen an ESPHome weiter. |
| Rückgabe | `result.enc` enthält Ergebniscode, Log-Anzahl und bei Erfolg ein Archiv aus Firmware und Metadaten. Die Brücke verifiziert das Paket. Der lokale Empfänger prüft die Dateien und stellt sie über die native ESPHome-API bereit. |
| Abschluss | Die Brücke löscht den eigenen Entwurf. Der Runner sichert geänderte Cache-Gruppen und endet automatisch. Die Firmware kann bereits vor Ende des Cache-Uploads verfügbar sein. |

Projekt, Logs und Ergebnis werden einzeln mit AES-256-GCM verschlüsselt und an den jeweiligen Dateinamen gebunden. Der private Schlüssel verlässt den jeweiligen Prozess nicht. Der GitHub-Token der Brücke wird weder im Workflow noch im Compiler-Container benötigt. Die Brücke lädt ausschließlich die Dateien dieses Auftrags. Sie legt keine Geräte-Commits an und veröffentlicht kein Release.

**Logs und Laufzeit**

Der Runner meldet den Kompilierstart sofort und bündelt die weitere Ausgabe standardmäßig alle 12 Sekunden und am Ende. Die Brücke fragt alle 5 Sekunden nach neuen Blöcken. Rechne während der Kompilierung mit bis zu etwa 17 Sekunden Verzögerung plus API-Laufzeit. Je Intervall werden höchstens 1 MiB gepuffert. Fehlt ein Block oder ist er beschädigt, leitet die Brücke spätere Blöcke weiter und zeigt einen Hinweis an. Ein beschädigtes Firmwarepaket lehnt sie ab. Der normale Actions-Log enthält Betriebsinformationen. Die eigentliche Compiler-Ausgabe wird verschlüsselt übertragen. Die zusätzliche API-Nutzung unterliegt den GitHub-Limits.

**Ein Auftrag pro Runner**

Die Brücke verarbeitet Aufträge nacheinander. Die lokale Wartezeit vor dem Start eines Auftrags zählt nicht zum Start- oder Build-Zeitlimit. Öffnen des Installationsdialogs, Pairing und Logs ohne Kompilierung lösen keine Action aus. **Neuer Build → Gerät auswählen → Build starten** fordert optional über den lokalen Device Builder eine Kompilierung ohne Flashen an. Das setzt eine Kopplung mit 127.0.0.1 voraus. Vorabstart und Leerlaufbetrieb entfallen.

| Zeitlimit | Standard |
| --- | --- |
| Warten auf Runner-Schlüssel | 10 Minuten |
| Warten des Runners auf das Projekt | 5 Minuten |
| Cache-Vorbereitung, Kompilierung und Ergebnis-Upload auf dem Runner | 25 Minuten |
| Projekt-Upload bis Ergebnis-Download im Add-on | 30 Minuten |
| Gesamter Actions-Job inklusive Einrichtung und Cache-Sicherung | 45 Minuten |

**Abbruch und Aufräumen**

Der Abbruch eines einzelnen Builds in ESPHome lässt wartende Aufträge bestehen. **Build abbrechen** im Add-on verwirft auch die bereits bei der Brücke wartenden Builds. Die Brücke fordert über die GitHub-API den Abbruch eines noch laufenden Auftrags an. Falls das Löschen fehlschlägt, zeigt die App eine Warnung. Vor dem nächsten Build prüft sie anhand lokal vermerkter IDs, ob der passende Entwurf noch unveröffentlicht ist, und versucht die Löschung erneut. Prüfe bei einem Prozessabsturz, einer unterbrochenen API-Antwort oder fehlenden Rechten die Workflow-Läufe und übrig gebliebene Entwürfe unter **Releases**. Ein vorhandener Auftrag lässt sich wegen der flüchtigen Schlüssel nicht per „Re-run“ fortsetzen. Starte in ESPHome neu.

## 5. Cache pro YAML und Clean Build

Die Brücke identifiziert die Haupt-YAML über ihren relativen Pfad im empfangenen ESPHome-Projekt einschließlich Dashboard und Geräteordner. Der Dateiname steht als SHA-256-Hash im Schlüssel. Zwei gleichnamige Dateien in verschiedenen Projektordnern haben damit unterschiedliche Caches. Änderungen am Dateiinhalt behalten den Cache. Umbenennen oder Verschieben erzeugt einen neuen Schlüssel.

Die lokale Action in `.github/actions/remote/` ruft dafür die Restore- und Save-Programme von `actions/cache` aus dem im Workflow fixierten Commit auf. Die Einträge beginnen mit `esp-v3-`. Ihre Kennung umfasst die Installation, die YAML, den letzten Clean-Stand, Docker-Image, ccache-Version, Betriebssystem, Architektur und Cache-Gruppe. Eine eindeutige Endung unterscheidet die Sicherungen verschiedener Builds. Die Suche nach früheren Ständen bleibt auf genau diese Kennung beschränkt.

| Gruppe | Inhalt |
| --- | --- |
| `tools` | Getrennte Installationspfade für ESP-IDF, Arduino auf ESP8266, SDK-NRF, Host sowie PlatformIO-Plattformen und -Pakete |
| `objects` | Die Compiler-Objekte von ccache, einschließlich des ESP-IDF-Unterordners. Das voreingestellte Größenlimit beträgt 512 MB je ccache-Verzeichnis. |

Die Sicherung berücksichtigt nur festgelegte Verzeichnisse im Mount `/cache`. Geräteprojekt und fertige Firmware liegen separat in einem temporären Verzeichnis unter `/config`. Die Kopplungsdateien bleiben in Home Assistant. Da kompilierte Objekte vertrauliche Werte enthalten können, verschlüsselt der Runner jedes ausgewählte komprimierte Archiv mit AES-256-GCM. Die App erzeugt einmal einen lokalen Hauptschlüssel in `/data/build-cache.key`. Sie leitet mit HMAC-SHA-256 je YAML und Clean-Stand einen eigenen Verschlüsselungsschlüssel ab. Der Runner erhält nur den benötigten abgeleiteten Schlüssel im verschlüsselten Projektpaket. Weder der Schlüssel noch der GitHub-Token werden als Workflow-Eingaben versendet. Es ist kein zusätzliches GitHub-Secret für den Cache nötig.

Bei unbekanntem Schlüssel oder beschädigtem Archiv startet der Runner mit leerem Cache. Nach einem erfolgreichen Build werden nur geänderte Gruppen gesichert. Der Vergleich nutzt Dateinamen und Größen, bei Werkzeugen zusätzlich Änderungszeiten. Unveränderte Stände und reine ccache-Statistikänderungen lösen normalerweise keinen Upload aus. Eine andere ESPHome-Version, ein neues Image, ein gelöschter Cache oder ein Wechsel des Schlüssels kann wieder einen vollständigen Download erfordern. GitHub kann alte Cache-Einträge entfernen und Speicher berechnen. Die Laufzeit hängt auch vom Download der Archive und der Wiederverwendbarkeit der Objekte ab.

Bei Fehlercode, Ausnahme oder abgebrochenem Build verwirft der Runner den beschreibbaren Cache der betroffenen YAML. Der nächste Build lädt den letzten auf GitHub gesicherten Stand oder startet mit leerem Cache.

### Clean Build

1. Prüfe, dass die Brücke in ESPHome als **Connected** angezeigt wird. Wähle im Gerätemenü **Clean Build Files** bzw. **Build-Dateien bereinigen**. Der Empfänger führt den normalen ESPHome-Clean aus. Erhält er `esphome clean <datei.yaml>`, meldet er die betroffene Datei an das Add-on.
2. Das Add-on speichert sofort eine neue Kennung in `/data/cache-generations.json`. Es löscht über die GitHub-API die zugehörigen Toolchain- und Compiler-Einträge auf dem Standardbranch. Das gilt auch für ältere Image-Versionen. Andere YAMLs und andere Installationen bleiben erhalten. Beim Clean aus ESPHome setzt nur ein eindeutig erkanntes `esphome clean-all` ohne Argument oder mit dem Stammverzeichnis des Empfängers alle YAMLs dieser Installation zurück. Bei expliziten YAML-Pfaden bleibt das Bereinigen auf diese Dateien beschränkt. Ein gleichnamiges Argument eines anderen Programms löst keine Bereinigung aus.
3. Warte auf die Clean-Bestätigung. Beim nächsten **Installieren** beginnt die Datei mit leerem Cache. Danach wird der neue Stand wiederverwendet. Ein Clean allein startet keine Action.
4. Bei einer fehlgeschlagenen GitHub-Löschung meldet die Brücke den Fehler. Der gespeicherte neue Stand verhindert trotzdem die Wiederherstellung der alten Einträge. Prüfe die **Actions**-Schreibberechtigung und wiederhole Clean für die physische Löschung. Ein ausschließlich lokaler Clean bei getrennter Brücke kann keinen Remote-Cache löschen.

**Messung zwischen zwei Actions-Läufen**

Starte nach dem Pairing einen manuellen Download der Probe im Device Builder. Warte, bis der gesamte Workflow einschließlich Cache-Upload beendet ist. Starte dieselbe Konfiguration erneut. **Cache beim Build** zeigt die tatsächlich geladenen Gruppen. In GitHub unter **Actions → Caches** findest du die Einträge mit `esp-v3-`. Vergleiche die Laufzeiten beider Jobs einschließlich Cache-Transfer. Mit `cache_enabled: false` überspringt die Brücke Wiederherstellung und Sicherung. Vorhandene GitHub-Einträge bleiben beim Deaktivieren erhalten. Ein ausdrücklicher Clean löscht sie weiterhin.

## 6. Vertrauen und Grenzen

- Der Runner verarbeitet das Geräteprojekt **im Klartext**. Es kann WLAN-Passwörter, OTA- und API-Schlüssel sowie private Komponenten enthalten. Nutze nur ein vertrauenswürdiges Build-Repo und geprüfte Komponenten. Personen mit Schreibrechten können den Workflow verändern. Die Verschlüsselung der Dateien setzt die Vertrauenswürdigkeit von GitHub und des Workflow-Codes voraus.
- Der lokale Pairing-Schlüssel und der Cache-Hauptschlüssel bleiben auf Home Assistant. Schütze die privaten App-Daten und Backups. Erlaube den eingestellten TCP-Port nur in einem vertrauenswürdigen Netz. Die Brücke benötigt keine Portweiterleitung aus dem Internet.
- Die Übertragung ist je Richtung auf 64 MiB Projektdaten bzw. Firmware-Archiv und 4096 Dateien begrenzt. Die App verarbeitet Archive im Arbeitsspeicher. Große Projekte brauchen entsprechend mehr freien RAM. Unterstützt sind vollständige Einzelbuilds im üblichen ESPHome-Layout. Testprojekt ist ein ESP32 mit ESP-IDF.
- Die Brücke ersetzt lokale Firmware samt Metadaten gemeinsam. Bei einem Schreibfehler stellt sie den vorherigen Stand wieder her. Nach einem unterbrochenen Austausch wird das Journal vor der nächsten Übernahme im selben Verzeichnis ausgewertet.
- Runner-Minuten und GitHub-Cache können Kosten verursachen. Beschränke das Budget. Verwende diese Einrichtung nur für Builds des zugehörigen Repository-Projekts.

## Fehler eingrenzen

| Symptom | Prüfung |
| --- | --- |
| HTTP 403 oder 404 | Repo privat, Token auf das richtige Repo beschränkt, beide Schreibrechte vergeben, Workflow auf Standardbranch und Actions zugelassen? |
| Kein Runner-Schlüssel | Lauf in GitHub öffnen. Image, Berechtigungen für Release-Entwürfe und gleiche Version von Add-on und Workflow prüfen. |
| Keine Logs | Runner-Start und Cache-Download abwarten. GitHub-API-Limits und Netzwerkzugriff auf API, Uploads und Download-Hosts prüfen. |
| Cache bleibt leer | Ende der Cache-Sicherung abwarten. YAML-Pfad, Image, ccache und Schlüsseldaten auf Änderungen prüfen. |
| Kopplung scheitert | Lokalen Port, Fingerabdruck und gespeicherte Identität überprüfen. Kopplung löschen entfernt auch den lokalen Cache-Hauptschlüssel. |

## Entwicklung

| Modul | Aufgabe |
| --- | --- |
| `bridge/settings.py` | `Settings` prüft die Home-Assistant-Optionen. `BuildOptions` begrenzt die Einstellungen, die im Projekt zum Runner gelangen, und prüft sie dort erneut. |
| `bridge/session.py` | `BuildSession` verarbeitet die Aufträge einzeln und wartet auf die Bestätigung der lokalen Firmware-Übernahme. |
| `bridge/history.py` | `BuildHistory` führt den lokalen Verlauf und speichert Phasenwechsel sowie Ergebnisse. |
| `bridge/cache_overview.py` | `CacheOverview` fasst die GitHub-Cache-Einträge je YAML zusammen und ordnet die Löschaktionen der aktuellen Übersicht zu. |
| `bridge/index.html`, `bridge/ui.js` und `bridge/ui.css` | Dashboard mit relativen Ingress-Pfaden. Die Daten kommen über `/status`, `/history` und `/cache`. Bestätigte Löschungen gehen per POST an `/cache/clear`. |
| `bridge/remote.py` | `Remote` startet den Lauf, ruft Logs ab und verwaltet den Entwurf. |
| `bridge/github_api.py` und `bridge/exchange.py` | Die GitHub-API, Entwürfe und verschlüsselten Dateien werden auf beiden Seiten gleich behandelt. |
| `build_cache.py` | `Workspace.for_build()` stellt ein isoliertes Projekt und den Cache bereit. Erst `commit()` und das fehlerfreie Verlassen des Kontexts erlauben die Sicherung. |
| `bridge/transfer.py` | `FirmwareStore.publish()` prüft das Archiv und übernimmt Firmware und Metadaten unter einer gemeinsamen Sperre. |
| `bridge/command.py` | `ESPHomeCommand.parse()` prüft Programmeinstieg, Unterbefehl und Argumente vor der Umleitung. |
| `bridge/dashboard.py` | `Dashboard.request_compile()` verwaltet WebSocket und Auftragsbestätigung. Nur vor dem Senden ist ein erneuter Versuch zulässig. |

Die Python- und JavaScript-Prüfungen verwenden dieselben Beispiele in `tests/cache_keys.json`. Damit bleibt das Schlüsselformat von Runner, GitHub-Action und Löschfilter konsistent.

Für die Vorlage enthält der Add-on-Ordner ein Archiv mit den freigegebenen Dateien außerhalb von `bridge/`. Nach Änderungen am Workflow, am Runner, an den Tests oder an der README aktualisierst du das Archiv aus einer geprüften Arbeitskopie mit dem folgenden Befehl.

```sh
python3 bridge/repo_template.py
```

Die Dateiliste steht in `bridge/repo_template.py`. Prüfe neue Dateien vor der Aufnahme auf vertrauliche Daten. Der Test vergleicht den Download mit den Quelldateien. Baue das Add-on nach einer Änderung der Vorlage neu.

Für die Offline-Tests werden Python 3.11 oder neuer mit `aiohttp`, `cryptography` und `PyYAML`, Linux mit Git, GNU tar und zstd und für den Test der Oberflächenlogik Node.js benötigt. Im Repo-Wurzelordner ausführen.

```sh
python3 -m unittest discover -s tests -v
node tests/ui.cjs
node tests/cache_action.cjs
```

Die Tests simulieren die GitHub-API per lokalem HTTP-Server, den GitHub-Cache und die Kompilierung. Sie verwenden echte lokale Verbindungen, Schlüssel, verschlüsselte Pakete und temporäre Verzeichnisse. In eingeschränkten Umgebungen kann die Teststrecke für den Unix-Socket auf TCP-Loopback ausweichen.

## Dokumentation der verwendeten Schnittstellen

- [Home-Assistant-Konfiguration](https://contributors.home-assistant.io/apps/reference/configuration/), [Compiler-Prozesse in ESPHome](https://esphome.io/components/esphome/) und [Workflow-Kontexte](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts)
- [ESPHome Device Builder und Pairing](https://github.com/esphome/device-builder#send-builds-to-another-dashboard)
- [ESPHome-Architektur und Receiver-Zustand](https://github.com/esphome/device-builder/blob/main/docs/ARCHITECTURE.md)
- [ESPHome-Bundles und Secrets](https://esphome.io/blog/2026/04/15/esphome-2026-4/)
- [GitHub REST API für Workflow-Starts](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event) und [Nutzungsbedingungen für Actions](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions)
- [GitHub-API zum Auflisten und Löschen der Caches](https://docs.github.com/en/rest/actions/cache) und [ESPHome CLI](https://esphome.io/guides/cli/)
- [GitHub-Abhängigkeitscache](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching), [ESP-IDF](https://esphome.io/guides/esp_idf/) und [ESPHome-WebSocket-API](https://github.com/esphome/device-builder/blob/main/docs/API.md)
- [GitHub Releases](https://docs.github.com/en/rest/releases/releases), [Release Assets](https://docs.github.com/en/rest/releases/assets) und [API-Limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)
- [Lokale Home-Assistant-App](https://contributors.home-assistant.io/apps/first-app/) und [Ingress](https://developers.home-assistant.io/docs/apps/presentation/)
