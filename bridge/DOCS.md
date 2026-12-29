# ESPHome GitHub Bridge 0.6.0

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

| Option | Inhalt |
| --- | --- |
| `repository` | `https://github.com/DEIN-NAME/DEIN-REPO` oder `DEIN-NAME/DEIN-REPO` |
| `github_token` | Auf das Build-Repo beschränkter Token mit beiden Schreibrechten |
| `listen_lan` | Standardmäßig aktiv. TCP 16055 im LAN. Ausschalten für Zugang nur über 127.0.0.1. |
| `cache_enabled` | Toolchains und Compiler-Objekte pro YAML getrennt und verschlüsselt sichern. |
| `esphome_slug` | Kennung des lokalen Device Builders. Standard ist `5c53de3b_esphome`. |

Speichere die Einstellungen und starte die App neu. **GitHub prüfen** liest Repo, Workflow und Releases. Der erste Build prüft den Schreibzugriff.

## Einmal koppeln

1. Aktiviere den App-Start beim Booten. Öffne in ESPHome **Settings → Send builds → Pair with a build server** und gib die LAN-IP des HA-Hosts sowie Port **16055** ein. Auf demselben HA-Host mit Host-Netz geht auch **127.0.0.1**.
2. Vergleiche den Fingerabdruck und gib den Einmalschlüssel aus der App nur bei Übereinstimmung ein. Bei abgelaufenem Kopplungsfenster starte die ungekoppelte App neu.
3. Aktiviere die automatische Weiterleitung, wähle nur diese Brücke als aktiven Empfänger, setze die Versionsregel auf `exact_required` und deaktiviere den lokalen Pool. Device Builder, Add-on und Workflow brauchen dieselbe ESPHome-Version.

## Installieren und Logs verfolgen

Wähle im ursprünglichen ESPHome Device Builder **Installieren → Manuell herunterladen** für `examples/probe.yaml`. Flashe die Probe nicht. Erst ein echter Kompilierauftrag startet einen Runner. Die Installation eines echten Geräts über OTA oder USB bleibt bei ESPHome.

Das Add-on erstellt pro Build einen unveröffentlichten Release-Entwurf. Es tauscht mit dem Runner öffentliche Einmalschlüssel aus. Projekt, Log-Blöcke und Firmware werden verschlüsselt als Dateien dieses Entwurfs übertragen. Compiler-Logs erscheinen in ESPHome blockweise. Der Runner bündelt die Ausgabe alle 12 Sekunden, die Brücke fragt alle 5 Sekunden nach neuen Dateien. Die Brücke löscht den Entwurf nach der Übertragung. Der Runner beendet sich nach dem Build und der Cache-Sicherung automatisch.

- **Build starten** fordert optional über den lokalen Device Builder eine Kompilierung ohne Flashen an. Diese Zusatzfunktion setzt eine Kopplung mit 127.0.0.1 voraus.
- **Build abbrechen** verwirft auch die bereits bei der Brücke wartenden Builds. Ein Abbruch im Device Builder betrifft nur den jeweiligen Auftrag.
- **Kopplung löschen** entfernt auch den lokalen Cache-Hauptschlüssel.
- Bei einer Warnung zur Löschung prüfe **Releases** und **Actions**. Die App versucht vor dem nächsten Build erneut, ihre bekannten Entwürfe zu entfernen. Starte fehlgeschlagene Läufe über ESPHome neu.

## Update von 0.5.x

Beende laufende Builds und sichere die Add-on-Daten. Ersetze den Workflow, die lokale Action, `runner.py`, `build_cache.py` und den vollständigen Ordner `bridge/` im privaten Repo. Aktualisiere das lokale Add-on mit dem gesamten Ordner `bridge/` und baue es neu. Füge dem Token das Contents-Schreibrecht hinzu. Entferne alte VPN- und Leerlaufoptionen sowie die alten OAuth-Secrets. Kopplung und gespeicherte YAML-Caches bleiben verwendbar.

## Cache pro Datei und Clean Build

Für jede Haupt-YAML gibt es einen eigenen GitHub-Cache. Änderungen am Inhalt derselben Datei erhalten den Cache. Nach einem Fehler oder Abbruch verwirft der Runner den aktuellen Arbeitsstand. Beim nächsten Build lädt er die letzte erfolgreiche Sicherung dieser YAML. Noch nicht hochgeladene Änderungen derselben Sitzung können verloren gehen.

Wähle bei verbundener Brücke in ESPHome **Clean Build Files** für dein Gerät. Sobald der Empfänger den Clean-Auftrag erhält, verwirft er die Arbeitsdaten dieser YAML und löscht ihre beiden Cache-Gruppen auf GitHub. Andere Geräte behalten ihre Einträge. Das Bereinigen startet keinen Runner. Ein ausdrücklicher Reset der gesamten Build-Umgebung über `clean-all` betrifft alle Geräte dieser Installation.

Wenn GitHub die Löschung ablehnt, bleibt der alte Stand gesperrt. Prüfe die Actions-Schreibberechtigung und wiederhole Clean. Ein rein lokaler Clean bei nicht verbundener Brücke erreicht das Add-on nicht.

Die Brücke verwendet den offiziellen Headless-Server mit einer versionsabhängigen Weiterleitung des Compiler-Aufrufs. Prototyp zuerst mit der Probe prüfen. Der Runner sieht die für den Build benötigten Geheimnisse. Verwende ein privates, vertrauenswürdiges Repository und schütze die HA-Backups. Beschränke Port 16055 auf vertrauenswürdige Clients. Keine Freigabe ins Internet einrichten.
