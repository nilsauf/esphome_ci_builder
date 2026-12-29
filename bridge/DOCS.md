# ESPHome GitHub Bridge 0.5.1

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
| `examples/` | `probe.yaml` für den Test und `tailnet-policy.json` als Beispielregel |
| `.gitignore`, `README.md`, `tests/` | Ausschlüsse, Dokumentation und Tests |

Alternativ kannst du mit Git und der GitHub CLI ein neues privates Repo erstellen. Öffne dafür ein Terminal im frisch entpackten Ordner der Vorlage. Melde dich über `gh auth login --scopes workflow` an und erlaube GitHub CLI den Git-Zugriff. Verwende für den Upload dein eigenes GitHub-Konto mit Schreibrecht für Workflows. Der spätere Add-on-Token dient nur der Steuerung der Actions.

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

Öffne in GitHub **Actions → ESPHome Remote Build → Run workflow**. Wähle den Standardbranch und lass `bridge_ip` leer. Der Test baut das Add-on und kompiliert die ESP32-Probe zweimal. Du brauchst dafür keine Tailscale-Zugangsdaten. Die Action verbraucht Runner-Minuten. Bei fehlendem Workflow prüfe den Dateipfad, den Standardbranch und die Actions-Freigabe. Verwende für das Dashboard, die Brücke und den Runner dieselbe ESPHome-Version.

### 3. Tailscale und GitHub-Secrets

1. Richte eine Tailscale-Regel von `tag:esp-ha` zu `tag:esp-ci` für TCP 6055 und 6056 ein. Nutze `examples/tailnet-policy.json` als Vorlage. In bestehende Richtlinien nur die passenden Regeln integrieren. Prüfe, ob weitere Regeln den Zugriff ausweiten.
2. Erstelle in der Tailscale-Verwaltung unter **Trust credentials** einen OAuth-Client mit **Auth Keys → Write** und `tag:esp-ci`.
3. Lege unter **Settings → Secrets and variables → Actions → New repository secret** die Client-ID als `TS_OAUTH_CLIENT_ID` und das Client-Secret als `TS_OAUTH_SECRET` an.
4. Erstelle einen einmaligen, nicht ephemeren Auth-Key mit `tag:esp-ha` für die App. Falls dein Tailnet Gerätefreigaben verlangt, genehmige beide Knoten.
5. Erstelle einen [Fine-grained Personal Access Token](https://github.com/settings/personal-access-tokens/new) nur für das private Repo. Er braucht **Repository permissions → Actions → Read and write**. Speichere den Token ausschließlich in der App-Konfiguration.

## Konfiguration

| Option | Inhalt |
| --- | --- |
| `repository` | `https://github.com/DEIN-NAME/DEIN-REPO` oder die Kurzform `DEIN-NAME/DEIN-REPO` |
| `github_token` | Fine-grained Personal Access Token nur für dieses Repo mit **Actions → Read and write** |
| `tailscale_authkey` | Einmaliger, nicht ephemerer Auth-Key mit **tag:esp-ha**. Nach der ersten Anmeldung entfernen. |
| `listen_lan` | Standardmäßig aktiv. TCP 16055 auf allen IPv4-Schnittstellen des Hosts. Ausschalten für Zugang nur über 127.0.0.1. |
| `cache_enabled` | Standardmäßig aktiv. Toolchains und Compiler-Objekte pro YAML getrennt verschlüsselt zwischenspeichern. |
| `auto_stop` | Standardmäßig aktiv. Nach erkannten Aufträgen oder bei Leerlauf beenden. |
| `idle_seconds` | Wartezeit vor dem ersten Auftrag, standardmäßig 60 Sekunden. Erlaubt sind 15 bis 900 Sekunden. |
| `esphome_slug` | Kennung des lokalen Device Builders. Standard ist `5c53de3b_esphome`. |

Speichere die Einstellungen und starte die App neu. **GitHub prüfen** liest das Repo und den Workflow. Bei der ersten Kompilierung wird die Action ausgelöst. Entferne nach erfolgreicher Tailscale-Anmeldung den verbrauchten Auth-Key und starte die App neu.

## Einmal koppeln

1. Aktiviere den App-Start beim Booten. Öffne in ESPHome **Settings → Send builds → Pair with a build server** und gib die LAN-IP des HA-Hosts sowie Port **16055** ein. Auf demselben HA-Host mit Host-Netz geht auch **127.0.0.1**.
2. Vergleiche den Fingerabdruck und gib den Einmalschlüssel aus der App nur bei Übereinstimmung ein. Bei abgelaufenem Kopplungsfenster starte die ungekoppelte App neu.
3. Aktiviere die automatische Weiterleitung, wähle nur diese Brücke als aktiven Empfänger, setze die Versionsregel auf `exact_required` und deaktiviere den lokalen Pool. Device Builder, Add-on und Workflow brauchen dieselbe ESPHome-Version.

## Update von 0.4.0 oder 0.5.0

Beende die Sitzung. Aktualisiere im privaten Repo gemeinsam `runner.py`, `build_cache.py` und das vollständige Verzeichnis `bridge/` inklusive `repo-assets.zip`. Ersetze den lokalen Add-on-Ordner durch die neue Version von `bridge/` und baue das Add-on neu. Die bestehende Kopplung und die gespeicherten YAML-Caches bleiben verwendbar.

## Installieren

Wähle im originalen ESPHome **Installieren**. Zum Test zuerst die Probe aus dem Repo manuell herunterladen. Der lokale Server bleibt verbunden. Sobald er einen Kompilierauftrag erhält, startet GitHub automatisch. Der Device Builder übernimmt die lokale Installation.

- **Runner vorab starten** ist optional. Der Leerlaufzähler pausiert bei laufenden Aufträgen. Das Zeitlimit von 25 Minuten gilt auch bei laufendem Build. Nach fünf Sekunden ohne Folgeauftrag kann der Runner den Cache sichern und sich beenden.
- **Build starten** fordert optional über den lokalen Device Builder eine Kompilierung ohne Flashen an. Diese Zusatzfunktion setzt eine Kopplung mit 127.0.0.1 voraus.
- **Runner beenden** bricht auch die bereits bei der Brücke wartenden Builds ab. Ein neuer Auftrag kann wieder automatisch starten.
- **Kopplung löschen** entfernt auch den lokalen Cache-Schlüssel.

## Cache pro Datei und Clean Build

Für jede Haupt-YAML gibt es einen eigenen GitHub-Cache. Änderungen am Inhalt derselben Datei erhalten den Cache. Nach einem Fehler oder Abbruch verwirft der Runner den aktuellen Arbeitsstand. Beim nächsten Build lädt er die letzte erfolgreiche Sicherung dieser YAML. Noch nicht hochgeladene Änderungen derselben Sitzung können verloren gehen.

Wähle bei verbundener Brücke in ESPHome **Clean Build Files** für dein Gerät. Sobald der Empfänger den Clean-Auftrag erhält, verwirft er die Arbeitsdaten dieser YAML und löscht ihre beiden Cache-Gruppen auf GitHub. Andere Geräte behalten ihre Einträge. Das Bereinigen startet keinen Runner. Ein ausdrücklicher Reset der gesamten Build-Umgebung über `clean-all` betrifft alle Geräte dieser Installation.

Wenn GitHub die Löschung ablehnt, bleibt der alte Stand gesperrt. Prüfe die Actions-Schreibberechtigung und wiederhole Clean. Ein rein lokaler Clean bei nicht verbundener Brücke erreicht das Add-on nicht.

Die Brücke verwendet den offiziellen Headless-Server mit einer versionsabhängigen Weiterleitung des Compiler-Aufrufs. Prototyp zuerst mit der Probe prüfen. Der Runner sieht die für den Build benötigten Geheimnisse. Verwende ein privates, vertrauenswürdiges Repository und schütze die HA-Backups. Beschränke Port 16055 auf vertrauenswürdige Clients. Keine Freigabe ins Internet einrichten.
