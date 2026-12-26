# The web app on your phone and Mac

[Deutsch](phone.de.md)

The control room runs on a small computer at home, the Pi. Your phone does not know it yet. So you first
give your phone the **certificate** of the Pi, a small file. With it, your phone can recognise the Pi, and
nobody in between can read along. You do this once for each device.

- You must be at home, in your own Wi-Fi. The web app does not work anywhere else.
- The certificate contains no secret. It is only valid for the Pi, not for your bank or any other page.
- In this guide, the address is `https://raspberrypi.local`. Yours can be different. Part 1 shows it.

**Not tried on real devices yet.** The steps are from the pages of the manufacturers, linked below, as of
December 2026. The names of the menus can differ a little on your device.

1. [Get the certificate](#1-get-the-certificate): once, by the person who takes care of the Pi
2. [iPhone and iPad](#2-iphone-and-ipad)
3. [Android](#3-android)
4. [Mac](#4-mac)
5. [Remove everything again](#5-remove-everything-again)
6. [If something does not work](#6-if-something-does-not-work)

## 1. Get the certificate

You need a computer that can already connect to the Pi with SSH.

1. On the Pi, in the folder `home-control-room`, run:

   ```sh
   deploy/server.sh certificate
   ```

   It shows the name of the Pi and the **fingerprint**, a long row of letters and numbers. Leave this
   window open.

2. On your Mac, open the app **Terminal** and copy the file. Replace `USER` by your user name on the Pi, and
   `PI` by the name of the Pi:

   ```sh
   scp USER@PI:home-control-room/data/certificate/home-control-room.crt ~/Downloads/
   ```

3. Show the fingerprint of the copy:

   ```sh
   openssl x509 -in ~/Downloads/home-control-room.crt -noout -fingerprint -sha256
   ```

4. **Compare the two fingerprints.** They must be the same. If not, stop here and delete the file. Somebody
   may have replaced it.

## 2. iPhone and iPad

1. On the Mac, open the folder **Downloads**. Click the file `home-control-room.crt` with the right mouse
   button, then **Share** > **AirDrop**, and choose the iPhone. Accept it on the iPhone. If it asks for which
   device, choose **iPhone**.
2. On the iPhone, open **Settings**. At the top, tap **Profile Downloaded**. If you wait longer than 8
   minutes, the profile is gone. Then send the file again.
3. Tap **Install** at the top right, enter your code and follow the steps. The iPhone warns you, because it
   does not know the Pi. That is normal here.
4. **Do not forget this step:** go to **Settings** > **General** > **About** > **Certificate Trust
   Settings**. Turn on the switch next to **Home Control Room Local CA**.
5. Open **Safari** and enter `https://raspberrypi.local`, with `https://`. You see the login page, without a
   warning.
6. Now put it on the home screen: tap the button with the three dots, then **Share**, then **Add to Home
   Screen**. Turn on **Open as Web App** and tap **Add**.
7. Open the app with its new icon and log in. The app on the home screen has its own login.

If you use Stolen Device Protection and are not at a familiar place, the iPhone does not allow step 3.

From Apple: [install a profile](https://support.apple.com/en-us/102400),
[trust a certificate](https://support.apple.com/en-us/102390),
[add a website to the home screen](https://support.apple.com/guide/iphone/open-as-web-app-iphea86e5236/ios).

## 3. Android

1. Get the file `home-control-room.crt` onto the phone, for example with a USB cable, and save it in
   **Downloads**.
2. Open **Settings** > **Security & privacy** > **More security settings** > **Encryption & credentials** >
   **Install a certificate** > **CA certificate**. If you do not find it, search for "CA certificate" in the
   settings. Do not choose "VPN & app user certificate" or "Wi-Fi certificate".
3. Android warns that somebody could read your data. This is about certificates that are valid for all pages.
   Ours is only valid for the Pi. Tap **Install anyway**, enter your code and choose the file.
4. Go back to **Encryption & credentials** > **Trusted credentials** > **User**. Tap **Home Control Room
   Local CA** and compare the SHA-256 fingerprint with the one from part 1.
5. Open **Chrome** and enter `https://raspberrypi.local`, with `https://`. You see the login page, without a
   warning.
6. Tap the button with the three dots, then **Install and create shortcut** > **Install**. Older versions
   call it **Add to Home screen**.

From now on, Android can say that **the network may be monitored**. It says this for every certificate that
you install yourself.

**Firefox** should use the certificate too. If it shows a warning, do this: **Settings** > **About Firefox**,
tap the logo five times, go back, open **Secret Settings** and turn on **Use third party CA certificates**.

From Google: [certificates](https://support.google.com/pixelphone/answer/2844832?hl=en),
[install a web app](https://support.google.com/chrome/answer/9658361?hl=en&co=GENIE.Platform%3DAndroid).
From Mozilla: [certificates in Firefox](https://support.mozilla.org/en-US/kb/setting-certificate-authorities-firefox).

## 4. Mac

1. Open the app **Keychain Access**. To find it, press Command and Space and type its name.
2. Choose the keychain **login** and drag the file `home-control-room.crt` from **Downloads** into the window.
3. Double-click **Home Control Room Local CA** and open **Trust**. At **Secure Sockets Layer (SSL)**, choose
   **Always Trust**. Close the window and enter your password.
4. Open `https://raspberrypi.local` in Safari or Chrome. Restart the browser if you still see a warning.
5. In Safari, **File** > **Add to Dock** makes an app of its own.

**Firefox** should use the certificate too. If it does not: **Settings** > **Privacy & Security** >
**Certificates**, and turn on **Allow Firefox to automatically trust third-party root certificates you
install**.

From Apple: [add a certificate](https://support.apple.com/guide/keychain-access/kyca2431/mac),
[change its trust](https://support.apple.com/guide/keychain-access/kyca11871/mac),
[web apps on the Mac](https://support.apple.com/en-us/104996).

## 5. Remove everything again

Do this before you give a device away, or if the Pi gets a new certificate.

| Device | The app | The certificate |
|---|---|---|
| iPhone | Hold the icon, then **Remove App** | **Settings** > **General** > **VPN & Device Management** > **Home Control Room Local CA** > **Delete Profile** |
| Android | Hold the icon, then **Uninstall** | **Encryption & credentials** (as above) > **Trusted credentials** > **User** > **Home Control Room Local CA** > **Uninstall** |
| Mac | Delete it from the folder **Applications** in your home folder | In **Keychain Access**, click **Home Control Room Local CA** with the right mouse button, then **Delete** |

Log out in the app first. If a phone is lost, choose a new password in the web app on another device. This
ends the logins on all other devices.

The browser remembers for a year that this address needs a secure connection. To forget this too, delete
the website data of `raspberrypi.local` in the settings of the browser.

## 6. If something does not work

| What you see | What helps |
|---|---|
| The page is not found | Are you in your own Wi-Fi, not in the guest network, and without mobile data or a VPN? On an Android phone without updates since 2021, names with `.local` do not work |
| A warning about the certificate | iPhone: step 4 of part 2. All others: is it the certificate of this Pi? Compare the fingerprint. Never tap "continue anyway" |
| It worked before, and now there is a warning | The Pi may have a new certificate. Ask the person who takes care of it. Then remove the old one (part 5) and start again |
| "Home Control Room is not ready" | The Pi is still starting. Wait a minute |
| "No connection" in the app | The Pi is off, or you are not at home |
