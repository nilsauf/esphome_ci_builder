# ESPHome GitHub Bridge 0.5.1

Das Home-Assistant-Add-on stellt einen dauerhaft erreichbaren ESPHome-Buildserver bereit. Du koppelst ihn einmal mit dem originalen Device Builder. Danach wählst du dort wie gewohnt **Installieren** und die gewünschte Methode. Sobald der Device Builder den Kompilierauftrag an die Brücke sendet, startet die Brücke den GitHub-Workflow. Die Installation bleibt beim sendenden Device Builder.

**Stand des Prototyps**  
Der Netzwerkempfänger ist der offizielle ESPHome Device Builder im Modus `--remote-build-only`. Die Brücke leitet dessen Compiler-Prozess an GitHub weiter. Dieser Teil hängt von internen Aufrufen und Dateipfaden der ESPHome-Version ab. Die Offline-Tests simulieren die externen Dienste. Ein durchgängiger Test mit echtem ESPHome-Pairing, HA OS, Tailscale und GitHub Actions steht aus. Teste zuerst die beiliegende Probe per manuellem Download.

| Was du tust | Was passiert |
| --- | --- |
| Add-on starten, Netzwerkverbindung herstellen oder koppeln | Nur der lokale Empfänger läuft. |
| Installationsdialog öffnen und wieder schließen | Ohne Kompilierauftrag wird kein Runner angefordert. |
| In ESPHome einen Remote-Build für Download, OTA oder USB auslösen | GitHub kompiliert. Der lokale Empfänger stellt die zurückgeladenen Dateien per ESPHome bereit. |
| In ESPHome die Build-Dateien eines Geräts bereinigen | Wenn die Brücke den Clean-Auftrag erhält, löscht sie beide Cache-Gruppen dieser YAML. Dafür startet kein Runner. |
| Weitere Builds direkt anschließen | Die Brücke verarbeitet sie nacheinander in derselben offenen Sitzung. |
| Keine Aufträge mehr senden | Nach fünf Sekunden endet die automatische Sitzung. Die Action sichert geänderte Cache-Gruppen. Der lokale ESPHome-Server bleibt erreichbar. |

## Repo-Vorlage im Add-on

Wenn du bei null anfängst, kannst du zuerst das Add-on wie in Abschnitt 3 installieren und die Zugangsdaten zunächst leer lassen. Öffne **Eigenes Build-Repo einrichten → Repo-Vorlage herunterladen** in der Weboberfläche. Die [Anleitung im Add-on](bridge/DOCS.md) zeigt alle Schritte mit GitHub Desktop oder GitHub CLI. Der Download enthält direkt die Repo-Dateien einschließlich des versteckten Ordners `.github/`. Die App liest dafür ausschließlich mitgelieferte Dateien. Sie legt kein GitHub-Repo an.

## Update von 0.4.0 oder 0.5.0

Beende die Sitzung und aktualisiere `runner.py`, `build_cache.py` und den vollständigen Ordner `bridge/` inklusive `repo-assets.zip` gemeinsam im privaten Build-Repo. Übernimm auch die Tests und die README. Kopiere `bridge/` in den bisherigen lokalen Add-on-Ordner, lade den Store neu und baue das Add-on neu. Kopplung, Zugangsdaten, Cache-Schlüssel und bereits gespeicherte YAML-Caches bleiben verwendbar. Das Workflow-Protokoll ist unverändert.

## Update von 0.2.0 oder 0.3.0

Beende die laufende Sitzung und sichere die Add-on-Daten. Aktualisiere `.github/workflows/esphome-remote.yml`, den neuen Ordner `.github/actions/remote/`, `runner.py`, `build_cache.py`, `examples` und den vollständigen Ordner `bridge` im privaten Repo. Kopiere `bridge` in den bisherigen lokalen App-Ordner auf HA OS, lade den Store neu und aktualisiere bzw. baue die App neu. Behalte die App-Daten. Die Brücke liest die bisherige `/data/identity.json` und den bestehenden Cache-Schlüssel. Die neue Version benötigt den neuen Workflow und umgekehrt. Aktiviere **Beim Booten starten**.

Beim ersten Build jeder YAML werden die Werkzeuge neu geladen. Die alten gemeinsamen Einträge mit `esp-v2-` werden nicht mehr verwendet. Sie sind keiner einzelnen Datei zugeordnet und bleiben deshalb bei einem Clean erhalten. Du kannst sie bei Bedarf in GitHub unter **Actions → Caches** entfernen.

**Netzwerkfreigabe prüfen**  
Die Option `listen_lan` ist standardmäßig aktiv. Damit lauscht der Empfänger auf allen IPv4-Schnittstellen des Hosts an TCP-Port 16055. Für einen Device Builder auf demselben HA-Host kannst du sie abschalten. Dann bleibt nur 127.0.0.1 erreichbar. Den Port niemals über den Router ins Internet freigeben. Eine vorhandene Kopplung mit 127.0.0.1 kann weiterverwendet werden.

## 1. Privates Repository einrichten

Vorausgesetzt sind GitHub.com, aktivierte GitHub Actions, ein Projekt für deine ESPHome-Firmware sowie ein aktueller ESPHome Device Builder mit Headless-Kopplung. Die HA-App ist für **amd64** oder **aarch64** und das offizielle ESPHome-Add-on im Host-Netz vorgesehen.

1. Entpacke die ZIP-Datei. Beim Gesamtpaket kopierst du den **Inhalt** von `esphome-gha/` in die Repo-Wurzel. Die Vorlage aus dem Add-on enthält die Dateien direkt auf der obersten Ebene. Nimm den gesamten versteckten Ordner `.github/` mit Workflow und lokaler Action sowie `.gitignore` mit. Führe eine bestehende `.gitignore` mit der Vorlage zusammen. Prüfe vor dem Commit, dass du keine Zugangsdaten oder privaten Gerätedateien veröffentlichst.
2. Verwende die gleiche ESPHome-Version in Device Builder, Add-on und Action. Passe bei einer Änderung `ESP_IMAGE` im Workflow, das ESPHome-Basisimage in `bridge/Dockerfile` und `IMAGE` in `bridge/remote.py` gemeinsam an. Die Vorlage enthält als Beispiel `ghcr.io/esphome/esphome:2026.12.2`. Aktualisiere das Image mit deinem lokalen ESPHome. Ein festes Release erleichtert den Vergleich. Für empfindliche Projekte kannst du das geprüfte Image per Digest fixieren.
3. Committe auf den Standardbranch. Die Brücke ermittelt dessen Namen automatisch. Starte unter **Actions → ESPHome Remote Build → Run workflow** den Testlauf mit leerem Feld `bridge_ip`. Die Ausgabe des Pairing-Banners bleibt auch im Test privat. Die Probe wird nur kompiliert. Flashe die Probe nicht auf ein Gerät.
4. Lege für die App einen **Fine-grained Personal Access Token** an. Wähle nur dieses Repo und bei **Repository permissions → Actions** die Stufe **Read and write**. GitHub fügt Leserechte für Metadaten hinzu. Nutze eine begrenzte Laufzeit. Den Token nur in der lokalen App eintragen.

Jede Sitzung verbraucht potenziell kostenpflichtige Runner-Minuten, auch während du auf dem gestarteten Runner wartest. Begrenze das Budget in GitHub. Nutze die Sitzung ausschließlich für Builds des zugehörigen Repository-Projekts. Der Job hat ein hartes Limit von 45 Minuten einschließlich Einrichtung und Cache-Sicherung. Nach dem Start wartet der Steuerdienst höchstens 3 Minuten auf die App. Der Workflow erstellt keine Firmware-Artefakte oder Releases. Die eigentliche Serverzeit ist auf 25 Minuten begrenzt. Die automatische Abschaltung beendet sie meist früher.

## 2. Tailscale auf die beiden Endpunkte begrenzen

Die App enthält ihren eigenen Tailscale-Client im Userspace-Modus. Du brauchst weder eine weitere VPN-App in HA noch Portfreigaben, MagicDNS oder Subnetz-Routing. Die Verbindung wird von der HA-Seite aufgebaut.

1. Richte vorzugsweise ein separates Tailnet ein. Die Datei [examples/tailnet-policy.json](examples/tailnet-policy.json) enthält die vollständige Minimalregel für ein leeres, dediziertes Tailnet. Sie erlaubt nur **tag:esp-ha → tag:esp-ci** auf TCP 6055 für die interne Compiler-Verbindung und 6056 für die Sitzungssteuerung. In einem bestehenden Tailnet zuerst die vorhandene Policy sichern und die Regeln gezielt integrieren. Breite Freigaben wie eine Standardregel für alle Geräte wirken zusätzlich. Die beiden Tags müssen exklusiv für diese Brücke und diesen Workflow reserviert sein.
2. Erzeuge für die HA-App einen **einmalig nutzbaren, nicht ephemeren** Tailscale-Auth-Key mit `tag:esp-ha`. Bei aktivierter Gerätefreigabe den Knoten genehmigen oder einen vorab autorisierten Schlüssel verwenden.
3. Erstelle für GitHub einen **OAuth-Client** mit Schreibrecht auf **Auth Keys** (`auth_keys`) und ausschließlich `tag:esp-ci`. Genehmige erforderlichenfalls auch temporäre CI-Knoten. Verwende keine gemeinsam mit anderen Projekten genutzten Tags oder OAuth-Clients.
4. Lege im privaten Repo unter **Settings → Secrets and variables → Actions** die beiden Repository-Secrets `TS_OAUTH_CLIENT_ID` und `TS_OAUTH_SECRET` an. Sie enthalten Client-ID und Client-Secret aus Schritt 3.

## 3. Lokale App installieren

Kopiere den kompletten Ordner [bridge](bridge/) in die Freigabe `local_apps` deiner HA-OS-Installation, zum Beispiel über Samba. Im Terminal der entsprechenden HA-App muss die Datei `/local_apps/bridge/config.yaml` vorhanden sein. Auf älteren Systemen heißt der bereitgestellte Ordner `/addons`. Es reicht, **nur** den Ordner `bridge` nach HA zu kopieren.

1. Öffne in Home Assistant **Einstellungen → Apps → App-Store** und lasse die Quellen neu laden. Unter den lokalen Apps installierst du **ESPHome GitHub Bridge**.
2. Fülle **Konfiguration** aus und speichere.

| Feld | Inhalt |
| --- | --- |
| `repository` | HTTPS-URL wie `https://github.com/DEIN-NAME/DEIN-REPO` oder `DEIN-NAME/DEIN-REPO`. Auch ein abschließendes `.git` oder `/` ist erlaubt. |
| `github_token` | Der auf ein Repo begrenzte Token aus Abschnitt 1 |
| `tailscale_authkey` | Einmaliger Schlüssel mit `tag:esp-ha` aus Abschnitt 2 |
| `listen_lan` | Bei Bedarf auf das lokale Host-Netz beschränken, indem du die Option ausschaltest. |
| `cache_enabled` | `true` für Toolchain- und Compiler-Cache. Zum Vergleich mit einem frischen Build auf `false` setzen. |
| `auto_stop` | `true` für automatische Abschaltung. Für mehrere Builds mit langen Pausen kann sie deaktiviert werden. |
| `idle_seconds` | `60` Sekunden Wartezeit vor dem ersten Build, wählbar von 15 bis 900. |
| `esphome_slug` | `5c53de3b_esphome` für das stabile Add-on. Bei anderen Varianten die passende Kennung eintragen. |


3. Aktiviere den automatischen Start der App und öffne ihre Weboberfläche. **GitHub prüfen** bestätigt das private Repo und den aktiven Workflow. Die Schreibberechtigung wird beim ersten Start eines Runners benötigt.
4. Nach der ersten erfolgreichen Tailscale-Anmeldung entferne den verbrauchten Auth-Key und starte die App neu. Die Tailscale-Identität bleibt in `/data/tailscaled.state` erhalten.

## 4. In ESPHome koppeln und installieren

1. Starte das Add-on. Es zeigt beim ersten Start den Fingerabdruck und einen Einmalschlüssel. Öffne im originalen ESPHome Device Builder **Settings → Send builds → Pair with a build server**. Der Empfänger verwendet die offizielle ESPHome-Peer-Verbindung. Eine manuelle Verbindung funktioniert auch unabhängig von der mDNS-Erkennung.
2. Gib die **LAN-IP des HA-Hosts** und Port **16055** ein. Für einen Device Builder auf demselben HA-Host mit Host-Netz kannst du **127.0.0.1** verwenden. Bei abgelaufenem Kopplungsfenster starte die ungekoppelte Brücke neu.
3. Vergleiche den Fingerabdruck. Nur bei Übereinstimmung den Einmalschlüssel eingeben. Warte auf die gespeicherte Kopplung und **Connected**. Dafür braucht die Brücke keine GitHub-Sitzung.
4. Aktiviere im Device Builder die automatische Weiterleitung. Damit die Aufträge bei GitHub landen, verwende nur die Brücke als aktiven Empfänger, halte die ESPHome-Versionen gleich, wähle `exact_required` und deaktiviere `include_local_in_pool`. ESPHome kann bei Verbindungs- oder Versionsproblemen eigene Ausweichregeln anwenden. Prüfe im Build-Dialog die ausgewählte Gegenstelle.
5. Kopiere [examples/probe.yaml](examples/probe.yaml) als Testgerät in die oberste Ebene des Device Builders. Wähle **Installieren → Manuell herunterladen**. Die Brücke sollte erst jetzt einen GitHub-Lauf anzeigen. Prüfe die Kompilierausgabe im Device Builder und lade die Firmware herunter. Flashe die Probe nicht.
6. Warte bis zum Ende der Cache-Sicherung. Der Buildserver muss in ESPHome weiter verbunden sein. Wiederhole den Download und prüfe **Cache der YAML**. Teste ein echtes Gerät erst nach erfolgreichem Rücktransport der Firmware.

## 5. Bedienung und Grenzen

**Originale Oberfläche**  
Der lokale Dienst hält den ESPHome-Peer-Link aufrecht. Die Weboberfläche von ESPHome benötigt weder eine Browsererweiterung noch einen eigenen Button. Normale Verbindungstests, das Koppeln, Logs und die Auswahl der Installationsmethode lösen keine Action aus. Nur ein tatsächlich an die Brücke gerouteter Compile-Aufruf weckt den Runner. Das gilt auch für andere ESPHome-Funktionen, die eine Kompilierung anfordern. Bei Wiederverwendung einer vorhandenen Firmware kann die Kompilierung ganz entfallen.

**Datenweg**  
Der Empfänger entpackt das native ESPHome-Paket. `receiver.py` leitet den Compiler-Unterprozess innerhalb des Add-ons an `compiler.py` um. Dieser sendet das Geräteprojekt über einen lokalen Unix-Socket an die Brücke. Sie prüft Lauf-ID, Tailscale-Tag, Protokoll und Image des Runners. Der Runner kompiliert in einem neuen Docker-Container ohne GitHub-Token oder Docker-Socket. Die Konsole geht zurück zum Device Builder. Die Brücke übernimmt die Flash-Images und die zugehörigen Metadaten unter denselben Pfaden. Scheitert ein Dateiaustausch, stellt die Brücke den bisherigen Stand wieder her. Wird der Compiler-Prozess dabei unterbrochen, prüft die nächste Übernahme im selben Datenordner das lokale Journal und holt die Wiederherstellung nach. Die eingebaute ESPHome-API liefert die Dateien dem sendenden Dashboard. Der Runner benötigt keinen Zugriff auf die Geräte im LAN.

**Kompatibilität**  
Die Vorlage ist auf vollständige Einzelbuilds im üblichen ESPHome-Layout ausgelegt. Das Testprojekt nutzt ESP32 mit ESP-IDF. Die interne Übertragung ist je Richtung auf 64 MiB und 4096 Dateien begrenzt. Zusätzlich gelten die Grenzen von ESPHome. Sonderpfade, andere Toolchains, Teilkompilierung, Speicheranalyse und Versionswechsel sind nicht abgedeckt. Bei Versionswechseln das Add-on neu bauen und den Test erneut durchführen. Die Brücke prüft beim Empfang auf ein eindeutiges Geräteverzeichnis, Firmware und idedata. Sie liefert keine ausführbaren Hostprogramme oder ELF-Dateien. Ein rein lokales Clean auf dem sendenden Dashboard erreicht die Brücke nicht. Achte beim Bereinigen darauf, dass der gekoppelte Remote-Server verbunden ist.

**Optionale Knöpfe im Add-on**  
Mit **Runner vorab starten** kannst du den Start vorziehen. Der Leerlaufzähler beginnt erst nach der Bereitschaft des Runners und steht standardmäßig auf 60 Sekunden. **Build starten** fordert für eine ausgewählte YAML einen Build ohne Flashen über den lokalen Device Builder an. Diese Zusatzfunktion nutzt den Supervisor, den lokalen WebSocket des Device Builders und aus Sicherheitsgründen eine Kopplung an 127.0.0.1. Die normale Installation über ESPHome funktioniert auch mit einer LAN-Kopplung.

**Abbruch und Zeitlimit**  
Ein aktiver Compiler-Auftrag pausiert die Leerlaufabschaltung. Wenn die letzte Compiler-Verbindung endet, wartet die App fünf Sekunden auf weitere Aufträge. Der Empfänger hat die Build-Dateien dann lokal. Ein Abbruch im Device Builder trennt die Compiler-Verbindung. **Runner beenden** bricht den laufenden Build und alle von der Brücke bereits angenommenen Builds ab. Nur ein neuer Auftrag darf danach einen weiteren Runner starten. In der Warteschlange des sendenden Device Builders können noch Aufträge liegen, die die Brücke bislang nicht erreicht haben. Das feste Limit von 25 Minuten ab Bereitschaft kann auch einen aktiven Build abbrechen. Die Brücke wartet beim Start bis zu acht Minuten auf die Runner-Verbindung. Nach einem Abbruch kann die Cache-Sicherung ausfallen. Die GitHub-Jobanzeige beschreibt die Sitzung, das Ergebnis des einzelnen Builds steht in ESPHome.

## 6. Cache und Laufzeiten prüfen

### Getrennte Caches pro YAML

Die Brücke identifiziert die Haupt-YAML über ihren relativen Pfad im empfangenen ESPHome-Projekt einschließlich Dashboard und Geräteordner. Der Dateiname steht als SHA-256-Hash im Schlüssel. Zwei gleichnamige Dateien in verschiedenen Projektordnern haben damit unterschiedliche Caches. Änderungen am Dateiinhalt behalten den Cache. Umbenennen oder Verschieben erzeugt einen neuen Schlüssel.

Der Runner wählt den Cache erst beim Auftrag. Auch ein vorab gestarteter Runner kann mehrere YAML-Dateien nacheinander bearbeiten. Bei einem Wechsel sichert er geänderte Gruppen, entfernt die bisherigen Arbeitsdaten und lädt die passenden Archive für das nächste Gerät. Für Folgeaufträge derselben Datei kann er direkt den Arbeitsordner weiterverwenden. Die getrennte Speicherung der Toolchains erhöht den Speicherbedarf und die Downloadzeit beim ersten Build jeder YAML.

Die lokale Action in `.github/actions/remote/` ruft dafür die Restore- und Save-Programme von `actions/cache` aus dem im Workflow fixierten Commit auf. Die Einträge beginnen mit `esp-v3-`. Ihre Kennung umfasst die Installation, die YAML, den letzten Clean-Stand, Docker-Image, ccache-Version, Betriebssystem, Architektur und Cache-Gruppe. Eine eindeutige Endung unterscheidet mehrere Sicherungen im selben Lauf. Die Suche nach früheren Ständen bleibt auf genau diese Kennung beschränkt.

| Gruppe | Inhalt |
| --- | --- |
| `tools` | Getrennte Installationspfade für ESP-IDF, Arduino auf ESP8266, SDK-NRF, Host sowie PlatformIO-Plattformen und -Pakete |
| `objects` | Die Compiler-Objekte von ccache, einschließlich des ESP-IDF-Unterordners. Das konfigurierte Größenlimit beträgt 512 MB je ccache-Verzeichnis. |

Die Sicherung berücksichtigt nur festgelegte Verzeichnisse im Mount `/cache`. Geräteprojekt und fertige Firmware liegen separat in einem temporären Verzeichnis unter `/config`. Die Kopplungsdateien bleiben in Home Assistant. Da kompilierte Objekte vertrauliche Werte enthalten können, verschlüsselt der Runner beide komprimierten Archive mit AES-256-GCM. Die App erzeugt einmal einen lokalen Hauptschlüssel in `/data/build-cache.key`. Sie leitet mit HMAC-SHA-256 je YAML und Clean-Stand einen eigenen Verschlüsselungsschlüssel ab. Der Runner erhält über die geprüfte Tailscale-Verbindung nur den jeweils benötigten Schlüssel. Weder der Schlüssel noch der GitHub-Token werden als Workflow-Eingaben versendet. Es ist kein zusätzliches GitHub-Secret für den Cache nötig.

Bei unbekanntem Schlüssel oder beschädigtem Archiv startet der Runner mit leerem Cache. Beim YAML-Wechsel und beim normalen Sitzungsende werden nur geänderte Gruppen gesichert. Der Vergleich nutzt Dateinamen und Größen, bei Werkzeugen zusätzlich Änderungszeiten. Unveränderte Stände und reine ccache-Statistikänderungen lösen normalerweise keinen Upload aus. Eine andere ESPHome-Version, ein neues Image, ein gelöschter Cache oder ein Wechsel des Schlüssels kann wieder einen vollständigen Download erfordern. GitHub kann alte Cache-Einträge entfernen und Speicher berechnen. Die Laufzeit hängt auch vom Download der Archive und der Wiederverwendbarkeit der Objekte ab.

Bei Fehlercode, Ausnahme oder abgebrochenem Build verwirft der Runner den beschreibbaren Cache der betroffenen YAML. Der nächste Build lädt den letzten auf GitHub gesicherten Stand oder startet mit leerem Cache. Änderungen eines vorherigen erfolgreichen Builds in derselben Sitzung können dabei verloren gehen, wenn sie noch nicht hochgeladen waren. So entfällt ein zusätzlicher Upload nach jedem erfolgreichen Build.

### Clean Build

1. Prüfe, dass die Brücke in ESPHome als **Connected** angezeigt wird. Wähle im Gerätemenü **Clean Build Files** bzw. **Build-Dateien bereinigen**. Der Empfänger führt den normalen ESPHome-Clean aus. Erhält er `esphome clean <datei.yaml>`, meldet er die betroffene Datei an das Add-on.
2. Das Add-on speichert sofort eine neue Kennung in `/data/cache-generations.json`. Es verwirft den Cache dieser YAML auf einem aktiven Runner und löscht über die GitHub-API die zugehörigen Toolchain- und Compiler-Einträge auf dem Standardbranch. Das gilt auch für ältere Image-Versionen. Andere YAMLs und andere Installationen bleiben erhalten. Nur ein eindeutig erkanntes `esphome clean-all` ohne Argument oder mit dem Stammverzeichnis des Empfängers setzt alle YAMLs dieser Installation zurück. Bei expliziten YAML-Pfaden bleibt das Bereinigen auf diese Dateien beschränkt. Ein gleichnamiges Argument eines anderen Programms löst keine Bereinigung aus.
3. Warte auf die Clean-Bestätigung. Beim nächsten **Installieren** beginnt die Datei mit leerem Cache. Danach wird der neue Stand wiederverwendet. Ein Clean allein startet keine Action.
4. Bei einer fehlgeschlagenen GitHub-Löschung meldet die Brücke den Fehler. Der gespeicherte neue Stand verhindert trotzdem die Wiederherstellung der alten Einträge. Prüfe die **Actions**-Schreibberechtigung und wiederhole Clean für die physische Löschung. Ein ausschließlich lokaler Clean bei getrennter Brücke kann keinen Remote-Cache löschen.

**Messung ohne Heimnetz**  
Ein manueller Workflow-Lauf mit leerem `bridge_ip` baut die App für amd64, prüft den Headless-Start, die Weiterleitung und die Rückgabe mit Testdaten, prüft bei aktiviertem Cache die Einstiegspunkte der GitHub-Action und kompiliert `examples/probe.yaml` zweimal in getrennten Verzeichnissen. Der zweite Durchgang lädt die verschlüsselten Archive aus dem ersten. Das Protokoll nennt Zeiten für Wiederherstellung, Kompilierung und Sicherung. Der Test verwendet nur lokale Archive im Runner und prüft keine Tailscale-Verbindung und keinen Upload in GitHubs Cache-Dienst.

**Messung zwischen zwei Actions-Läufen**  
Starte nach dem Pairing einen manuellen Download der Probe im Device Builder. Warte, bis der gesamte Workflow einschließlich Cache-Upload beendet ist. Starte dieselbe Konfiguration erneut. **Cache der YAML** zeigt die tatsächlich geladenen Gruppen. In GitHub unter **Actions → Caches** findest du die Einträge mit `esp-v3-`. Vergleiche die Laufzeiten beider Jobs einschließlich Cache-Transfer. Mit `cache_enabled: false` überspringt die Brücke Wiederherstellung und Sicherung. Vorhandene GitHub-Einträge bleiben beim Deaktivieren erhalten. Ein ausdrücklicher Clean löscht sie weiterhin.

## Vertrauen und Grenzen

- Der Runner verarbeitet das Konfigurationspaket **im Klartext**. Es kann WLAN-Passwörter, API- und OTA-Schlüssel, Zertifikate, lokale Includes oder private Komponenten enthalten. Der verschlüsselte Transport schützt nur den Weg. Verwende keine Konfiguration, deren Inhalte den HA-Host nicht verlassen dürfen.
- Der Empfänger läuft im Add-on unter einer eigenen Benutzerkennung. Beim ersten Pairing sichert die App den Peer-Schlüssel, die Dashboard-ID und die zugelassenen Peers lokal in `/data/identity.json`. Die GitHub-VM erhält keine Kopie dieser Identität. Der Hauptschlüssel bleibt lokal. Der jeweilige YAML-Schlüssel wird über Tailscale an den Runner gesendet. Schütze die Ingress-Oberfläche, die privaten App-Daten, die auf dem Empfänger liegenden Build-Dateien und HA-Backups.
- Erlaube nur vertrauenswürdigen Dashboards den Zugriff. Ein gekoppeltes Dashboard kann Builds auslösen und damit Runner-Minuten verbrauchen. Beschränke die Erreichbarkeit auf dein vertrauenswürdiges Netz. Das Add-on bereinigt seinen Arbeitsordner beim Start.
- Allein die private Sichtbarkeit des Repos schützt nicht vor manipuliertem Code. Beschränke Schreibrechte, schütze den Standardbranch, prüfe Änderungen am Workflow und verwende nur vertrauenswürdige ESPHome-Komponenten. Diese können Code auf dem Build-Rechner ausführen. Die App setzt ein Tailnet mit exklusiven Tags voraus.
- HA erhält keine eingehenden Verbindungen vom Runner. Die App bindet ihre Ingress-Seite auf `172.30.32.1:18099` und akzeptiert dort nur den Supervisor `172.30.32.2`. Die Ermittlung der Runner-Adresse benötigt eine Tailscale-IPv4. Bei anderen Installationsarten, benutzerdefinierten Netzen oder Portkonflikten ist Anpassung nötig.
- ESPHome optimiert Remote Build für LAN-Verbindungen. Ein VPN, hohe Latenz und große Pakete können die Verbindung stören. Der Start und ein frischer Toolchain-Download können bei kleinen Geräten länger als ein lokaler Build dauern.
## Fehler eingrenzen

| Symptom | Prüfung |
| --- | --- |
| Workflow übersprungen oder HTTP 403/404 | Ist das Repo privat, liegt die Workflow-Datei auf dem Standardbranch und gilt der Token noch? Sind Actions sowie beide verwendeten Actions freigegeben? |
| Direktbuild nicht verfügbar | ESPHome-App-Kennung, Ingress und lokalen Device Builder prüfen. Nur die Brücke als aktiven Empfänger verwenden, automatische Weiterleitung einschalten und `exact_required` wählen. |
| Cache bleibt leer | Prüfen, ob der erste GitHub-Job normal endete, die Action die Toolchains und Compiler-Objekte gespeichert hat und sich Image, Cache-Schlüssel oder Architektur geändert haben. |
| Test scheitert vor dem Beispiel-Build | Prüfe Image-Tag, verfügbaren Speicher, die Unterstützung für `--remote-build-only` und das Bannerformat. Den ungefilterten Serverstart nur auf einem vertrauenswürdigen lokalen Terminal ansehen. |
| Runner nicht erreichbar | Namen `esp-<Lauf-ID>`, Tags, Freigaben und Ports 6055/6056 kontrollieren. Tailscale-Gerätefreigabe, Token und CI-Warteschlange prüfen. Hängenden Job im Repo abbrechen. |
| TCP-Verbindung, aber kein „Connected“ | TCP allein bestätigt keine erfolgreiche ESPHome-Kopplung. Lokalen Port, Version, Fingerabdruck und gespeicherte Kopplung prüfen. Nach einem Neustart kann der Wiederverbindungsversuch etwas dauern. |
| Nach dem Koppeln bleibt „Offen“ stehen | Die Brücke konnte die drei Identitätsdateien nicht bestätigen. Versionen und das Speicherformat prüfen. Keine echten Secrets übertragen, bis der Test mit zwei Sitzungen erfolgreich war. |
| Kopplung muss erneuert werden | Runner beenden, Server in ESPHome entfernen, in der Brücke **Kopplung löschen** (entfernt auch den lokalen Cache-Schlüssel), neu starten und Fingerabdruck erneut prüfen. Bei Verdacht auf Missbrauch zusätzlich Tokens widerrufen und betroffene Geräteschlüssel wechseln. |

## Entwicklung

| Modul | Aufgabe |
| --- | --- |
| `bridge/session.py` | `BuildSession` nimmt Aufträge an, steuert die Warteschlange und beendet die Sitzung manuell oder bei Leerlauf. |
| `bridge/remote.py` | `Remote` startet und prüft GitHub-Läufe. `Runner` kapselt die Steuer- und Datenkanäle über Tailscale. |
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

Für die Offline-Tests werden Python 3.11 oder neuer mit `aiohttp` und `cryptography`, Linux mit Git, GNU tar und zstd und für den Test der Oberflächenlogik Node.js benötigt. Im Repo-Wurzelordner ausführen.

```sh
python3 -m unittest discover -s tests -v
node tests/ui.cjs
node tests/cache_action.cjs
```

Die Tests simulieren GitHub, Tailscale und den ESPHome-Container. In Umgebungen ohne Unix-Sockets verwendet der Test für diese eine Strecke TCP-Loopback. Sie prüfen echte lokale TCP-Verbindungen, zwei Sitzungen, das Speichern und Wiederherstellen der Identität, die Auswahl der Gegenstelle sowie die Ingress- und Bedienlogik. Sie emulieren keinen vollständigen ESPHome-Handshake.

## Dokumentation der verwendeten Schnittstellen

- [ESPHome Device Builder und Pairing](https://github.com/esphome/device-builder#send-builds-to-another-dashboard)
- [ESPHome-Architektur und Receiver-Zustand](https://github.com/esphome/device-builder/blob/main/docs/ARCHITECTURE.md)
- [ESPHome-Bundles und Secrets](https://esphome.io/blog/2026/04/15/esphome-2026-4/)
- [GitHub REST API für Workflow-Starts](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event) und [Nutzungsbedingungen für Actions](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions)
- [GitHub-API zum Auflisten und Löschen der Caches](https://docs.github.com/en/rest/actions/cache) und [ESPHome CLI](https://esphome.io/guides/cli/)
- [GitHub-Abhängigkeitscache](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching), [ESP-IDF](https://esphome.io/guides/esp_idf/) und [ESPHome-WebSocket-API](https://github.com/esphome/device-builder/blob/main/docs/API.md)
- [Tailscale GitHub Action](https://tailscale.com/docs/integrations/github/github-action) und [Grants](https://tailscale.com/docs/features/access-control/grants/grants-explained)
- [Lokale Home-Assistant-App](https://contributors.home-assistant.io/apps/first-app/) und [Ingress](https://developers.home-assistant.io/docs/apps/presentation/)
