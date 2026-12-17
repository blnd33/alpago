"""Membership card in Apple Wallet and Google Wallet.

Both stay switched off (no buttons, the links return 404) until the venue's own developer accounts are
set up in the server's .env. See docs/wallet-setup.md. Nothing here is stored in the database.

  Apple:  APPLE_PASS_TYPE_ID, APPLE_TEAM_ID, APPLE_PASS_CERT, APPLE_PASS_KEY, APPLE_WWDR_CERT
          (+ APPLE_PASS_KEY_PASSWORD if the key has one). Paths are PEM files, e.g. in instance/wallet/.
  Google: GOOGLE_WALLET_ISSUER_ID, GOOGLE_WALLET_KEY_FILE (the service account's JSON key).

The pass shows the member's name, card type and Card ID, and the same Code 128 barcode as the card page,
so the POS scanner reads it. The balance is left off on purpose: a saved pass is not updated afterwards.

Phone tap at the counter (like Apple Pay, but for the membership card). Off until approved and set:
  Apple VAS:        APPLE_NFC_PUBLIC_KEY  (PEM of the reader's P-256 public key; Apple must have approved
                    NFC for the Pass Type ID). The pass sends the Card ID to the reader, encrypted.
  Google Smart Tap: GOOGLE_WALLET_SMART_TAP=1 (after Google approved Smart Tap for the issuer and the
                    reader's collector ID and key are set up in the Wallet console).
A VAS / Smart Tap reader in keyboard mode then types the Card ID into the POS, like the NFC key ring.
"""
import base64
import hashlib
import io
import json
import os
import re
import time
import zipfile

from app.services.card_design import PALETTES


def _env(name):
    return (os.getenv(name) or '').strip()


def _read(path):
    with open(path, 'rb') as fh:
        return fh.read()


def apple_configured():
    need = ('APPLE_PASS_TYPE_ID', 'APPLE_TEAM_ID', 'APPLE_PASS_CERT', 'APPLE_PASS_KEY', 'APPLE_WWDR_CERT')
    return all(_env(n) for n in need) and all(os.path.isfile(_env(n)) for n in need[2:])


def apple_nfc_public_key_b64():
    """The reader's public key as Apple wants it: Base64 X.509 SubjectPublicKeyInfo, EC P-256."""
    path = _env('APPLE_NFC_PUBLIC_KEY')
    if not path or not os.path.isfile(path):
        return None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = serialization.load_pem_public_key(_read(path))
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != 'secp256r1':
        raise ValueError('APPLE_NFC_PUBLIC_KEY must be an EC P-256 public key (see docs/wallet-setup.md).')
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode('ascii')


def apple_tap_on():
    return apple_configured() and bool(apple_nfc_public_key_b64())


def google_tap_on():
    return google_configured() and _env('GOOGLE_WALLET_SMART_TAP').lower() in ('1', 'true', 'yes', 'on')


def google_configured():
    return bool(_env('GOOGLE_WALLET_ISSUER_ID')) and os.path.isfile(_env('GOOGLE_WALLET_KEY_FILE') or '-')


def _colors(member):
    style = member.plan.style if member.plan else 'espresso'
    bg1, bg2, ink, accent, soft = PALETTES.get(style, PALETTES['espresso'])
    return bg2, ink, accent


def _rgb(hex_color):
    h = hex_color.lstrip('#')
    return 'rgb({}, {}, {})'.format(*(int(h[i:i + 2], 16) for i in (0, 2, 4)))


def logo_png(size, bg='#B4532F', fg='#FFFFFF', letter='A'):
    """A plain square mark with the venue's initial (Wallet needs PNG icons)."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new('RGBA', (size, size), bg)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=int(size * 0.62))
    except TypeError:   # very old Pillow
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), letter, font=font)
    draw.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]), letter,
              fill=fg, font=font)
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Apple Wallet (.pkpass)
# ---------------------------------------------------------------------------
def apple_pass_json(member, site_name, card_url):
    bg, ink, accent = _colors(member)
    plan = member.plan.name if member.plan else ''
    data = {
        'formatVersion': 1,
        'passTypeIdentifier': _env('APPLE_PASS_TYPE_ID'),
        'teamIdentifier': _env('APPLE_TEAM_ID'),
        'serialNumber': member.card_number,
        'organizationName': site_name,
        'description': f'{site_name} membership card',
        'logoText': site_name,
        'backgroundColor': _rgb(bg), 'foregroundColor': _rgb(ink), 'labelColor': _rgb(accent),
        'storeCard': {
            'headerFields': [{'key': 'rank', 'label': 'CARD', 'value': plan}],
            'primaryFields': [{'key': 'name', 'label': 'MEMBER', 'value': member.name}],
            'secondaryFields': [{'key': 'id', 'label': 'CARD ID', 'value': member.card_number}],
            'backFields': [{'key': 'link', 'label': 'Your card, credit and bookings', 'value': card_url}],
        },
        'barcodes': [{'format': 'PKBarcodeFormatCode128', 'message': member.card_number,
                      'messageEncoding': 'iso-8859-1', 'altText': member.card_number}],
    }
    key = apple_nfc_public_key_b64()
    if key:   # tap the phone on a VAS reader: it receives the Card ID (encrypted to the reader's key)
        data['nfc'] = {'message': member.card_number, 'encryptionPublicKey': key, 'requiresAuthentication': False}
    return data


def apple_pass(member, site_name, card_url):
    """The signed .pkpass file (a zip: pass.json, images, manifest.json, signature)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.serialization import pkcs7

    letter = (site_name or 'A')[:1].upper()
    bg, ink, _ = _colors(member)
    files = {
        'pass.json': json.dumps(apple_pass_json(member, site_name, card_url), ensure_ascii=False).encode('utf-8'),
        'icon.png': logo_png(29, letter=letter), 'icon@2x.png': logo_png(58, letter=letter),
        'icon@3x.png': logo_png(87, letter=letter),
        'logo.png': logo_png(50, bg=bg, fg=ink, letter=letter), 'logo@2x.png': logo_png(100, bg=bg, fg=ink, letter=letter),
    }
    # Apple's manifest lists the SHA-1 of every file in the pass
    manifest = json.dumps({name: hashlib.sha1(data).hexdigest() for name, data in files.items()}).encode('utf-8')
    password = _env('APPLE_PASS_KEY_PASSWORD').encode() or None
    cert = x509.load_pem_x509_certificate(_read(_env('APPLE_PASS_CERT')))
    key = serialization.load_pem_private_key(_read(_env('APPLE_PASS_KEY')), password=password)
    wwdr = x509.load_pem_x509_certificate(_read(_env('APPLE_WWDR_CERT')))
    signature = (pkcs7.PKCS7SignatureBuilder().set_data(manifest).add_signer(cert, key, hashes.SHA256())
                 .add_certificate(wwdr)
                 .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary]))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
        z.writestr('manifest.json', manifest)
        z.writestr('signature', signature)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Google Wallet ("Save to Google Wallet" link with a signed JWT; no extra libraries)
# ---------------------------------------------------------------------------
def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _safe_id(text):
    return re.sub(r'[^A-Za-z0-9._-]', '_', text)


def google_payload(member, site_name, card_url, origin, logo_url=None):
    issuer = _env('GOOGLE_WALLET_ISSUER_ID')
    class_id = f'{issuer}.{_safe_id((site_name or "alpago").lower())}_member'
    bg, _, _ = _colors(member)

    def text(value):
        return {'defaultValue': {'language': 'en', 'value': value}}
    obj = {
        'id': f'{issuer}.{_safe_id(member.card_number)}',
        'classId': class_id,
        'state': 'ACTIVE',
        'cardTitle': text(site_name),
        'subheader': text(member.plan.name if member.plan else 'Member'),
        'header': text(member.name),
        'hexBackgroundColor': bg,
        'textModulesData': [{'id': 'card_id', 'header': 'Card ID', 'body': member.card_number}],
        'barcode': {'type': 'CODE_128', 'value': member.card_number, 'alternateText': member.card_number},
        'linksModuleData': {'uris': [{'uri': card_url, 'description': 'Your card, credit and bookings', 'id': 'card'}]},
    }
    if logo_url and logo_url.startswith('https://'):   # Google only fetches public HTTPS images
        obj['logo'] = {'sourceUri': {'uri': logo_url}}
    klass = {'id': class_id}
    if google_tap_on():   # tap the phone on a Smart Tap reader: it receives the Card ID
        klass.update({'enableSmartTap': True, 'redemptionIssuers': [issuer]})
        obj['smartTapRedemptionValue'] = member.card_number
    return {'genericClasses': [klass], 'genericObjects': [obj]}


def google_save_url(member, site_name, card_url, origin, logo_url=None):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key_file = json.loads(_read(_env('GOOGLE_WALLET_KEY_FILE')).decode('utf-8'))
    claims = {'iss': key_file['client_email'], 'aud': 'google', 'typ': 'savetowallet', 'iat': int(time.time()),
              'origins': [origin], 'payload': google_payload(member, site_name, card_url, origin, logo_url)}
    signing_input = (_b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode()) + '.'
                     + _b64(json.dumps(claims, ensure_ascii=False).encode('utf-8')))
    key = serialization.load_pem_private_key(key_file['private_key'].encode(), password=None)
    sig = key.sign(signing_input.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
    return 'https://pay.google.com/gp/v/save/' + signing_input + '.' + _b64(sig)


def make_tap_keys(folder):
    """Create the EC P-256 key pair for phone tap. The private key goes into the reader only;
    the public key goes on the passes (Apple) and into the Google Wallet console (Smart Tap)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    os.makedirs(folder, exist_ok=True)
    priv_path, pub_path = os.path.join(folder, 'tap-private-key.pem'), os.path.join(folder, 'tap-public-key.pem')
    if os.path.exists(priv_path):
        return f'Keys already exist in {folder}. Delete them first to make new ones (readers must then be updated).'
    key = ec.generate_private_key(ec.SECP256R1())
    with open(priv_path, 'wb') as fh:
        fh.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()))
    with open(pub_path, 'wb') as fh:
        fh.write(key.public_key().public_bytes(serialization.Encoding.PEM,
                                               serialization.PublicFormat.SubjectPublicKeyInfo))
    return (f'Made {priv_path} (load into the reader, keep secret) and {pub_path}.\n'
            f'Add to .env: APPLE_NFC_PUBLIC_KEY={pub_path}')
