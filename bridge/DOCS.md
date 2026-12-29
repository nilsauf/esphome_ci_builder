# ESPHome GitHub Bridge 0.7.0

Das Add-on nimmt Builds von ESPHome entgegen und startet GitHub Actions bei Bedarf. Der GitHub-Runner verarbeitet das Konfigurationspaket mit den für die Firmware benötigten Geheimnissen.

## Eigenes Build-Repo einrichten

Du kannst die App bereits ohne Repo-URL und Token starten. Öffne die Weboberfläche und klappe **Eigenes Build-Repo einrichten** auf. **Repo-Vorlage herunterladen** liefert die zum Add-on passende Datei `esphome-build-repo.zip`. Die App erstellt dabei kein GitHub-Repo und lädt keine Daten hoch.

### 1. Vorlage und privates Repo

1. Erstelle mit [GitHub Desktop](https://desktop.github.com/) unter **File → New repository** ein lokales Repo, zum Beispiel `esphome-build`.
2. Entpacke die Vorlage direkt in den neuen Repo-Ordner. Prüfe, dass `runner.py` und der versteckte Ordner `.github` auf der obersten Ebene liegen. Ein zusätzlicher Unterordner verhindert, dass GitHub den Workflow findet.
3. Überprüfe unter **Changes** die Dateien. Committe auf dem Standardbranch und wähle **Publish repository** mit aktivierter Option **Keep this code private**. Lass `secrets.yaml`, echte Geräte-YAMLs, Tokens und HA-Daten außerhalb des Repos.

| Pfad im Repo | Inhalt |
| --- | --- |
| `.github/workflows/esphome-remote.yml` | Manuell und vom Add-on startbarer Workflow |
| `.github/actions/remote/` | Lokale Action mit `action.yml`, `main.cjs` und `cache.cjs` |
| `runner.py` und `build_cache.py` | Compiler-Steuerung und Cache pro YAML |
| `bridge/` | Vollständiges Add-on für den Testbuild. Die enthaltene `repo-assets.zip` bleibt unverändert. |
| `examples/` | `probe.yaml` für den Test |
| `.gitignore`, `README.md`, `tests/` | Ausschlüsse, Dokumentation und Tests |

Alternativ kannst du mit Git und der GitHub CLI ein neues privates Repo erstellen. Öffne dafür ein Terminal im frisch entpackten Ordner der Vorlage. Melde dich über `gh auth login --scopes workflow` an und erlaube GitHub CLI den Git-Zugriff. Verwende für den Upload dein eigenes GitHub-Konto mit Schreibrecht für Workflows. Der Add-on-Token steuert später die Actions und den Dateiaustausch über Release-Entwürfe.

```sh
git init -b main
git add .github .gitignore README.md runner.py build_cache.py bridge examples tests
git status --short
```

Prüfe die Dateiliste, bevor du den Commit erstellst und das neue Repo veröffentlichst.

```sh
git commit -m "ESPHome Buildserver einrichten"
gh repo create esphome-build --private --source=. --remote=origin --push
```

### 2. Repo testen

Öffne **Actions → ESPHome Remote Build → Run workflow** im privaten Repo. Wähle den Standardbranch. Lass die drei Textfelder `release_id`, `channel` und `bridge_public` leer. Der Selbsttest legt einen Release-Entwurf mit verschlüsselten Testdaten an, liest ihn zurück und löscht ihn. Er baut außerdem das Add-on und kompiliert die ESP32-Probe zweimal. Der Test verbraucht Runner-Minuten. Der eingebaute Workflow-Token braucht Schreibzugriff auf Releases. Die Workflow-Datei fordert `contents: write` an. Prüfe bei Fehlern auch die Organisationsrichtlinien.

### 3. GitHub-Token erstellen

Erstelle einen [Fine-grained Personal Access Token](https://github.com/settings/personal-access-tokens/new) für genau dieses private Repo. Aktiviere **Actions → Read and write** für Builds und Clean sowie **Contents → Read and write** für die unveröffentlichten Release-Entwürfe. Der Token hat auch Schreibzugriff auf Repo-Inhalte. Bewahre ihn ausschließlich in der App-Konfiguration auf. Ein zusätzliches Konto, manuelle Actions-Secrets und eine öffentliche Portfreigabe sind nicht erforderlich.

## Konfiguration

Ändere die Werte in Home Assistant unter **Konfiguration**. Speichere sie und starte das Add-on nach Abschluss laufender Builds neu. In der Weboberfläche zeigt **Aktive Einstellungen** die verwendeten Werte ohne Token an. Für den ersten Build genügen Repo und Token.

| Option | Standard | Wirkung und Grenzen |
| --- | --- | --- |
| `repository` | leer | URL des privaten GitHub.com-Repos oder `Eigentümer/Repo`. |
| `github_token` | leer | Fine-grained Token nur für dieses Repo mit Lese- und Schreibzugriff auf Actions und Contents. |
| `workflow_file` | `esphome-remote.yml` | Dateiname in `.github/workflows/` auf dem Standardbranch, ohne Pfad. Bei Umbenennung auch im Repo ändern. |
| `listen_lan` | `true` | Empfang auf allen IPv4-Schnittstellen. Bei `false` nur auf `127.0.0.1`. |
| `build_port` | `16055` | Freier TCP-Port von 1024 bis 65535. 18099 ist für Ingress reserviert. Port auch in der ESPHome-Kopplung ändern. |
| `direct_build_enabled` | `true` | Geräteliste und **Build starten** im Add-on. Bei `false` bleiben Builds aus der ESPHome-Oberfläche möglich. |
| `esphome_slug` | `5c53de3b_esphome` | Kennung des lokalen Device Builders für Geräteliste und Direktbuild. |
| `runner_start_timeout_minutes` | `10` | 1 bis 30 Minuten ab Workflow-Startanforderung bis zum Runner-Schlüssel, einschließlich GitHub-Warteschlange. |
| `build_timeout_minutes` | `25` | 5 bis 60 Minuten für Cache-Abruf, Kompilierung und Ergebnis-Upload. |
| `compile_process_limit` | `0` | 0 für automatische Auswahl durch ESPHome. 1 bis 16 als Vorgabe für parallele Compiler-Prozesse im selben Build. Eine explizite Einstellung in der Geräte-YAML hat Vorrang. |
| `cache_enabled` | `true` | Verschlüsselte GitHub-Caches je Haupt-YAML wiederherstellen und sichern. |
| `cache_mode` | `all` | Bei aktivem Cache beide Gruppen, mit `tools` nur Toolchains oder mit `objects` nur Compiler-Objekte übertragen. Clean entfernt immer beide Gruppen der betroffenen YAML. |
| `ccache_size_mb` | `512` | 64 bis 2048 MB je ccache-Verzeichnis auf dem Runner. Für den gesamten GitHub-Speicher gilt eine separate Grenze. |
| `log_interval_seconds` | `12` | Alle 10 bis 60 Sekunden neue Compiler-Ausgabe hochladen. Der letzte Block geht sofort nach dem Build an GitHub. |
| `poll_interval_seconds` | `5` | Alle 3 bis 30 Sekunden nach neuen Dateien auf GitHub sehen. Kürzere Intervalle verbrauchen mehr API-Anfragen. |

**Beispiele für die Anpassung**

- **Schnellere Rückmeldung** – Mit `log_interval_seconds: 10` und `poll_interval_seconds: 3` beträgt die reguläre Wartezeit für neue Zeilen bis zu etwa 13 Sekunden zuzüglich API-Laufzeit. Die Kompilierung selbst läuft unverändert.
- **Langer erster Build** – Mit `build_timeout_minutes: 40` wartet das Add-on ab Projektübertragung bis zu 45 Minuten. Das GitHub-Joblimit beträgt 60 Minuten einschließlich Vorbereitung und Cache-Sicherung. Die Zeitlimits sind Obergrenzen. Ein fertiger Build geht sofort zurück.
- **Wenig Arbeitsspeicher auf dem Runner** – Probiere `compile_process_limit: 1`, damit ESPHome nur einen Compiler-Prozess gleichzeitig startet.
- **Kleinere Cache-Übertragungen** – Mit `cache_mode: tools` bleiben die Toolchains im GitHub-Cache und die Compiler-Objekte werden pro Build neu erzeugt.
- **Nur ein HA-Host** – Bei lokaler Kopplung mit `127.0.0.1` kannst du `listen_lan: false` wählen. Falls du ausschließlich aus ESPHome installierst, kannst du zusätzlich `direct_build_enabled: false` setzen.

**GitHub prüfen** liest Repo, Workflow und Releases. Der erste Build prüft den Schreibzugriff.

## Einmal koppeln

1. Aktiviere den App-Start beim Booten. Öffne in ESPHome **Settings → Send builds → Pair with a build server** und gib die LAN-IP des HA-Hosts sowie den angezeigten Port (Standard **16055**) ein. Auf demselben HA-Host mit Host-Netz geht auch **127.0.0.1**.
2. Vergleiche den Fingerabdruck und gib den Einmalschlüssel aus der App nur bei Übereinstimmung ein. Bei abgelaufenem Kopplungsfenster starte die ungekoppelte App neu.
3. Aktiviere die automatische Weiterleitung, wähle nur diese Brücke als aktiven Empfänger, setze die Versionsregel auf `exact_required` und deaktiviere den lokalen Pool. Device Builder, Add-on und Workflow brauchen dieselbe ESPHome-Version.

## Installieren und Logs verfolgen

Wähle im ursprünglichen ESPHome Device Builder **Installieren → Manuell herunterladen** für `examples/probe.yaml`. Flashe die Probe nicht. Erst ein echter Kompilierauftrag startet einen Runner. Die Installation eines echten Geräts über OTA oder USB bleibt bei ESPHome.

Das Add-on erstellt pro Build einen unveröffentlichten Release-Entwurf. Es tauscht mit dem Runner öffentliche Einmalschlüssel aus. Projekt, Log-Blöcke und Firmware werden verschlüsselt als Dateien dieses Entwurfs übertragen. Compiler-Logs erscheinen in ESPHome blockweise. Standardmäßig bündelt der Runner die Ausgabe alle 12 Sekunden, die Brücke fragt alle 5 Sekunden nach neuen Dateien. Die Brücke löscht den Entwurf nach der Übertragung. Der Runner beendet sich nach dem Build und der Cache-Sicherung automatisch.

- **Build starten** fordert optional über den lokalen Device Builder eine Kompilierung ohne Flashen an. Diese Zusatzfunktion setzt eine Kopplung mit 127.0.0.1 voraus.
- **Build abbrechen** verwirft auch die bereits bei der Brücke wartenden Builds. Ein Abbruch im Device Builder betrifft nur den jeweiligen Auftrag.
- **Kopplung löschen** entfernt auch den lokalen Cache-Hauptschlüssel.
- Bei einer Warnung zur Löschung prüfe **Releases** und **Actions**. Die App versucht vor dem nächsten Build erneut, ihre bekannten Entwürfe zu entfernen. Starte fehlgeschlagene Läufe über ESPHome neu.

## Update von 0.6.0

Beende laufende Builds und sichere die Add-on-Daten. Aktualisiere den gesamten Inhalt des privaten Build-Repos und den kompletten lokalen Ordner `bridge/` einschließlich `repo-assets.zip` gemeinsam auf 0.7.0. Baue das Add-on neu. Die neue Version übermittelt Build-Optionen im verschlüsselten Projekt und setzt das Zeitlimit im Workflow. Der bisherige Workflow und das bisherige Übertragungsprotokoll sind damit inkompatibel.

Die fünf bisherigen Einstellungen, die Kopplung und die vorhandenen YAML-Caches bleiben verwendbar. Neue Optionen übernehmen ihre Standardwerte. Prüfe nach dem Neustart **Aktive Einstellungen** und teste die Probe über **Installieren → Manuell herunterladen**.

## Update von 0.5.x

Beende laufende Builds und sichere die Add-on-Daten. Ersetze den Workflow, die lokale Action, `runner.py`, `build_cache.py` und den vollständigen Ordner `bridge/` im privaten Repo. Aktualisiere das lokale Add-on mit dem gesamten Ordner `bridge/` und baue es neu. Füge dem Token das Contents-Schreibrecht hinzu. Entferne alte VPN- und Leerlaufoptionen sowie die alten OAuth-Secrets. Kopplung und gespeicherte YAML-Caches bleiben verwendbar.

## Cache pro Datei und Clean Build

Für jede Haupt-YAML gibt es einen eigenen GitHub-Cache. Änderungen am Inhalt derselben Datei erhalten den Cache. Nach einem Fehler oder Abbruch verwirft der Runner den aktuellen Arbeitsstand. Beim nächsten Build lädt er die letzte erfolgreiche Sicherung dieser YAML. Noch nicht hochgeladene Änderungen derselben Sitzung können verloren gehen.

Wähle bei verbundener Brücke in ESPHome **Clean Build Files** für dein Gerät. Sobald der Empfänger den Clean-Auftrag erhält, verwirft er die Arbeitsdaten dieser YAML und löscht ihre beiden Cache-Gruppen auf GitHub. Andere Geräte behalten ihre Einträge. Das Bereinigen startet keinen Runner. Ein ausdrücklicher Reset der gesamten Build-Umgebung über `clean-all` betrifft alle Geräte dieser Installation.

Wenn GitHub die Löschung ablehnt, bleibt der alte Stand gesperrt. Prüfe die Actions-Schreibberechtigung und wiederhole Clean. Ein rein lokaler Clean bei nicht verbundener Brücke erreicht das Add-on nicht.

Die Brücke verwendet den offiziellen Headless-Server mit einer versionsabhängigen Weiterleitung des Compiler-Aufrufs. Prototyp zuerst mit der Probe prüfen. Der Runner sieht die für den Build benötigten Geheimnisse. Verwende ein privates, vertrauenswürdiges Repository und schütze die HA-Backups. Beschränke den eingestellten Build-Port auf vertrauenswürdige Clients. Keine Freigabe ins Internet einrichten.
