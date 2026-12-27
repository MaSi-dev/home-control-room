# Die Web-App auf Handy und Mac

[English](phone.en.md)

Der Kontrollraum läuft auf einem kleinen Computer zu Hause, dem Pi. Dein Handy kennt ihn noch nicht. Darum
gibst du ihm zuerst das **Zertifikat** des Pi, eine kleine Datei. Damit erkennt dein Handy den Pi, und niemand
dazwischen kann mitlesen. Das machst du einmal für jedes Gerät.

- Du musst zu Hause sein, im eigenen WLAN. Woanders funktioniert die Web-App nicht.
- Das Zertifikat enthält kein Geheimnis. Es gilt nur für den Pi, nicht für deine Bank oder andere Seiten.
- In dieser Anleitung ist die Adresse `https://raspberrypi.local`. Deine kann anders sein. Teil 1 zeigt sie.

**Noch nicht auf echten Geräten ausprobiert.** Die Schritte stammen von den Seiten der Hersteller, die unten
verlinkt sind, Stand Dezember 2026. Auf deinem Gerät können die Menüs etwas anders heißen.

1. [Das Zertifikat holen](#1-das-zertifikat-holen): einmal, durch die Person, die sich um den Pi kümmert
2. [iPhone und iPad](#2-iphone-und-ipad)
3. [Android](#3-android)
4. [Mac](#4-mac)
5. [Alles wieder entfernen](#5-alles-wieder-entfernen)
6. [Wenn etwas nicht funktioniert](#6-wenn-etwas-nicht-funktioniert)

## 1. Das Zertifikat holen

Du brauchst einen Computer, der sich schon mit SSH mit dem Pi verbinden kann.

1. Auf dem Pi, im Ordner `home-control-room`:

   ```sh
   deploy/server.sh certificate
   ```

   Das zeigt den Namen des Pi und den **Fingerabdruck** („fingerprint“), eine lange Reihe aus Buchstaben und
   Zahlen. Lass dieses Fenster offen.

2. Öffne auf deinem Mac die App **Terminal** und kopiere die Datei. Ersetze `USER` durch deinen
   Benutzernamen auf dem Pi und `PI` durch seinen Namen:

   ```sh
   scp USER@PI:home-control-room/data/certificate/home-control-room.crt ~/Downloads/
   ```

3. Zeige den Fingerabdruck der Kopie:

   ```sh
   openssl x509 -in ~/Downloads/home-control-room.crt -noout -fingerprint -sha256
   ```

4. **Vergleiche die beiden Fingerabdrücke.** Sie müssen gleich sein. Wenn nicht, höre hier auf und lösche die
   Datei. Vielleicht hat sie jemand ausgetauscht.

## 2. iPhone und iPad

1. Öffne auf dem Mac den Ordner **Downloads**. Klicke mit der rechten Maustaste auf `home-control-room.crt`,
   dann auf **Teilen** > **AirDrop**, und wähle das iPhone. Nimm die Datei auf dem iPhone an. Wenn es fragt,
   für welches Gerät, wähle **iPhone**.
2. Öffne auf dem iPhone die **Einstellungen**. Tippe oben auf **Profil geladen**. Wenn du länger als 8 Minuten
   wartest, ist das Profil weg. Dann schicke die Datei noch einmal.
3. Tippe oben rechts auf **Installieren**, gib deinen Code ein und folge den Schritten. Das iPhone warnt dich,
   weil es den Pi nicht kennt. Das ist hier normal.
4. **Vergiss diesen Schritt nicht:** Öffne **Einstellungen** > **Allgemein** > **Info** >
   **Zertifikatsvertrauenseinstellungen**. Schalte den Schalter neben **Home Control Room Local CA** ein.
5. Öffne **Safari** und gib `https://raspberrypi.local` ein, mit `https://`. Du siehst die Anmeldung, ohne
   Warnung.
6. Jetzt kommt die App auf den Home-Bildschirm: Tippe auf den Knopf mit den drei Punkten, dann auf **Teilen**,
   dann auf **Zu Home-Bildschirm hinzufügen**. Schalte **Als Web-App öffnen** ein und tippe auf **Hinzufügen**.
7. Öffne die App mit dem neuen Symbol und melde dich an. Die App auf dem Home-Bildschirm hat eine eigene
   Anmeldung.

Mit dem „Schutz für gestohlene Geräte“ erlaubt das iPhone Schritt 3 nur an einem vertrauten Ort.

Von Apple: [Profil installieren](https://support.apple.com/de-de/102400),
[Zertifikat vertrauen](https://support.apple.com/de-de/102390),
[Website auf dem Home-Bildschirm](https://support.apple.com/de-de/guide/iphone/iphea86e5236/ios).

## 3. Android

1. Bringe die Datei `home-control-room.crt` auf das Handy, zum Beispiel mit einem USB-Kabel, und speichere sie
   unter **Downloads**.
2. Öffne **Einstellungen** > **Sicherheit & Datenschutz** > **Weitere Sicherheitseinstellungen** >
   **Verschlüsselung & Anmeldedaten** > **Ein Zertifikat installieren** > **CA-Zertifikat**. Wenn du das nicht
   findest, suche in den Einstellungen nach „CA-Zertifikat“. Wähle nicht „VPN- und App-Nutzerzertifikat“ oder
   „WLAN-Zertifikat“.
3. Android warnt, dass jemand deine Daten lesen könnte. Das gilt für Zertifikate, die für alle Seiten gültig
   sind. Unseres gilt nur für den Pi. Tippe auf **Trotzdem installieren**, gib deinen Code ein und wähle die
   Datei.
4. Gehe zurück zu **Verschlüsselung & Anmeldedaten** > **Vertrauenswürdige Anmeldedaten** > **Nutzer**. Tippe
   auf **Home Control Room Local CA** und vergleiche den SHA-256-Fingerabdruck mit dem aus Teil 1.
5. Öffne **Chrome** und gib `https://raspberrypi.local` ein, mit `https://`. Du siehst die Anmeldung, ohne
   Warnung.
6. Tippe auf den Knopf mit den drei Punkten, dann auf **Installieren und Verknüpfung erstellen** >
   **Installieren**. In älteren Versionen heißt das **Zum Startbildschirm hinzufügen**.

Ab jetzt kann Android melden, dass **das Netzwerk möglicherweise überwacht wird**. Das sagt es bei jedem
Zertifikat, das man selbst installiert.

**Firefox** sollte das Zertifikat auch benutzen. Wenn es eine Warnung zeigt: Öffne **Einstellungen** > **Über
Firefox**, tippe fünfmal auf das Logo, gehe zurück, öffne die geheimen Einstellungen („Secret Settings“) und
schalte die Zertifikate anderer Anbieter ein („Use third party CA certificates“).

Von Google: [Zertifikate](https://support.google.com/pixelphone/answer/2844832?hl=de),
[Web-App installieren](https://support.google.com/chrome/answer/9658361?hl=de&co=GENIE.Platform%3DAndroid).
Von Mozilla: [Zertifikate in Firefox](https://support.mozilla.org/de/kb/zertifizierungsstellen-firefox-einrichten).

## 4. Mac

1. Öffne die App **Schlüsselbundverwaltung**. Um sie zu finden, drücke Command und Leertaste und tippe den
   Namen ein.
2. Wähle den Schlüsselbund **Anmeldung** und ziehe die Datei `home-control-room.crt` aus **Downloads** in das
   Fenster.
3. Klicke doppelt auf **Home Control Room Local CA** und öffne **Vertrauen**. Wähle bei **Secure Sockets Layer
   (SSL)** die Einstellung **Immer vertrauen**. Schließe das Fenster und gib dein Passwort ein.
4. Öffne `https://raspberrypi.local` in Safari oder Chrome. Starte den Browser neu, wenn du noch eine Warnung
   siehst.
5. In Safari macht **Ablage** > **Zum Dock hinzufügen** daraus eine eigene App.

**Firefox** sollte das Zertifikat auch benutzen. Wenn nicht: Öffne **Einstellungen** > **Datenschutz &
Sicherheit** > **Zertifikate** und erlaube Firefox, von dir installierten Root-Zertifikaten zu vertrauen.

Von Apple: [Zertifikat hinzufügen](https://support.apple.com/de-de/guide/keychain-access/kyca2431/mac),
[Vertrauen ändern](https://support.apple.com/de-de/guide/keychain-access/kyca11871/mac),
[Web-Apps auf dem Mac](https://support.apple.com/de-de/104996).

## 5. Alles wieder entfernen

Mach das, bevor du ein Gerät weggibst, oder wenn der Pi ein neues Zertifikat bekommt.

| Gerät | Die App | Das Zertifikat |
|---|---|---|
| iPhone | Symbol gedrückt halten, dann **App entfernen** | **Einstellungen** > **Allgemein** > **VPN und Geräteverwaltung** > **Home Control Room Local CA** > **Profil löschen** |
| Android | Symbol gedrückt halten, dann **Deinstallieren** | **Verschlüsselung & Anmeldedaten** (wie oben) > **Vertrauenswürdige Anmeldedaten** > **Nutzer** > **Home Control Room Local CA** > **Deinstallieren** |
| Mac | Aus dem Ordner **Programme** in deinem Benutzerordner löschen | In der **Schlüsselbundverwaltung** mit der rechten Maustaste auf **Home Control Room Local CA** klicken, dann **Löschen** |

Melde dich vorher in der App ab. Wenn ein Handy verloren geht, wähle auf einem anderen Gerät in der Web-App ein
neues Passwort. Das beendet die Anmeldungen auf allen anderen Geräten.

Der Browser merkt sich ein Jahr lang, dass diese Adresse eine sichere Verbindung braucht. Damit er auch das
vergisst, lösche in den Einstellungen des Browsers die Websitedaten von `raspberrypi.local`.

## 6. Wenn etwas nicht funktioniert

| Was du siehst | Was hilft |
|---|---|
| Die Seite wird nicht gefunden | Bist du im eigenen WLAN, nicht im Gastnetz, und ohne mobile Daten oder VPN? Auf einem Android-Handy ohne Updates seit 2021 funktionieren Namen mit `.local` nicht |
| Eine Warnung zum Zertifikat | iPhone: Schritt 4 in Teil 2. Alle anderen: Ist es das Zertifikat dieses Pi? Vergleiche den Fingerabdruck. Tippe nie auf „trotzdem fortfahren“ |
| Es ging bisher, und jetzt kommt eine Warnung | Vielleicht hat der Pi ein neues Zertifikat. Frage die Person, die sich um ihn kümmert. Dann entferne das alte (Teil 5) und fange neu an |
| „Home Control Room is not ready“ | Der Pi startet noch. Warte eine Minute |
| „Keine Verbindung“ in der App | Der Pi ist aus, oder du bist nicht zu Hause |
