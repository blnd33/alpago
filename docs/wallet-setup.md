# Membership card in Apple Wallet and Google Wallet

The member's card page (`/card/<link>`) shows **Add to Apple Wallet** and **Save to Google Wallet**
buttons once the accounts below are set up on the server. Until then the buttons are hidden and
the links return "not found". Nothing else changes.

What goes on the pass: venue name, member name, card type (Silver / Gold / Platinum), the Card ID
and the same Code 128 barcode as the card page, so the POS scanner reads it from the phone. The
balance is not on the pass, because a saved pass is not updated afterwards; the pass links back to
the card page for the live balance.

Keep every key and certificate in `instance/wallet/` on the server. That folder is not in git.

## Apple Wallet

You need an Apple Developer account (paid yearly).

1. Go to developer.apple.com → Certificates, Identifiers & Profiles → Identifiers → **+** →
   *Pass Type IDs*. Create one, for example `pass.iq.alpago.member`.
2. Open it → *Create Certificate*. Make a certificate signing request on a Mac (Keychain Access →
   Certificate Assistant) or with OpenSSL, upload it and download the `.cer` file.
3. Convert the certificate and its private key to PEM:
   ```
   openssl x509 -inform DER -in pass.cer -out instance/wallet/pass-cert.pem
   openssl pkcs12 -in pass.p12 -nocerts -out instance/wallet/pass-key.pem
   ```
   (If you export a `.p12` from Keychain, the second command takes the key out of it.)
4. Download Apple's **WWDR intermediate certificate (G4)** from apple.com/certificateauthority and
   convert it the same way to `instance/wallet/AppleWWDRCAG4.pem`.
5. Add to the server's `.env`:
   ```
   APPLE_PASS_TYPE_ID=pass.iq.alpago.member
   APPLE_TEAM_ID=<your 10-character Team ID>
   APPLE_PASS_CERT=instance/wallet/pass-cert.pem
   APPLE_PASS_KEY=instance/wallet/pass-key.pem
   APPLE_PASS_KEY_PASSWORD=<only if the key has a password>
   APPLE_WWDR_CERT=instance/wallet/AppleWWDRCAG4.pem
   ```
6. Restart the app and open a member's card page on an iPhone.

## Google Wallet

You need a Google Wallet issuer account (free) and a Google Cloud project.

1. pay.google.com/business/console → *Google Wallet API* → note your **Issuer ID**.
2. In Google Cloud: enable the *Google Wallet API*, create a **service account**, add a JSON key
   and save it as `instance/wallet/google-wallet-key.json`.
3. In the Wallet console, add the service account's email as a user of the issuer account.
4. Add to the server's `.env`:
   ```
   GOOGLE_WALLET_ISSUER_ID=<your Issuer ID>
   GOOGLE_WALLET_KEY_FILE=instance/wallet/google-wallet-key.json
   ```
5. Restart the app. While the issuer account is in demo mode only the test users you add in the
   console can save passes; ask Google for publishing access to open it to everyone.
   The pass logo is loaded from `https://<your site>/wallet-logo.png`, so the site must be on HTTPS.

## Phone tap at the counter (like Apple Pay, for the membership card)

With this on, members hold their phone near the reader: the Alpago card pops up by itself and the
reader receives their Card ID, encrypted. The reader types it into the POS like a barcode scanner or
the NFC key ring, so the POS works exactly as now (the PIN still protects the credit). This is not a
bank payment: the money is the member's Alpago credit.

It needs the Wallet setup above first, and then:

1. **A reader that supports Apple VAS and Google Smart Tap**, set to keyboard mode (for example the
   dot-origin VTAP100). An ordinary NFC reader cannot read phones.
2. **The key pair.** On the server run:
   ```
   flask --app wsgi wallet-tap-keys
   ```
   It makes `instance/wallet/tap-private-key.pem` (goes into the reader only, keep it secret) and
   `instance/wallet/tap-public-key.pem`.
3. **Apple:** ask Apple to enable NFC for your Pass Type ID (developer.apple.com, contact the Wallet /
   PassKit team; they approve each business). Once approved, re-download the pass certificate if Apple
   tells you to, then add to `.env`:
   ```
   APPLE_NFC_PUBLIC_KEY=instance/wallet/tap-public-key.pem
   ```
   Load the private key into the reader with its own setup tool, with your Pass Type ID as the
   merchant ID.
4. **Google:** in the Google Wallet console request Smart Tap for the issuer, upload the public key and
   note the **Collector ID**. Put the collector ID and the private key into the reader. Then add to `.env`:
   ```
   GOOGLE_WALLET_SMART_TAP=1
   ```
   Google decides which pass types may use Smart Tap for your account; the card uses Google's
   *generic* pass. If Google asks for a *loyalty* pass instead, that is a small change in
   `app/services/wallet.py`.
5. Restart the app. Members who already saved the card must remove it and add it again once, so the
   new pass carries the tap data. The card page then tells members to hold their phone near the reader.

## Free alternative that already works

On the card page, members can use the browser's **Add to Home Screen**. The card then opens like an
app, with its own icon, without any developer account.
