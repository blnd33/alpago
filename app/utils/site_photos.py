"""Photos for the public website (hero, courts, academy, lounge, club, visit).

They are uploaded in Admin > Settings > Website photos and saved as
static/uploads/site/<slot>.webp. Until a photo is uploaded the website draws
an illustration in the brand colours instead, so the site never shows an
empty box.
"""
import os

SLOTS = ('hero', 'courts', 'academy', 'lounge', 'club', 'visit')
_REL = ('uploads', 'site')


def folder(static_folder):
    return os.path.join(static_folder, *_REL)


def photo_url(static_folder, slot):
    if slot not in SLOTS:
        return None
    path = os.path.join(folder(static_folder), f'{slot}.webp')
    if not os.path.exists(path):
        return None
    return f"/static/{'/'.join(_REL)}/{slot}.webp?v={int(os.path.getmtime(path))}"


def save_photo(static_folder, slot, file_storage, max_side=2400):
    """Validate an uploaded image and store it as WebP. Raises ValueError on a bad file."""
    from PIL import Image, ImageOps
    if slot not in SLOTS:
        raise ValueError('Unknown photo slot')
    try:
        img = Image.open(file_storage.stream)
        img.load()
    except Exception:
        raise ValueError('Choose a JPG, PNG or WebP photo')
    img = ImageOps.exif_transpose(img).convert('RGB')
    img.thumbnail((max_side, max_side))
    os.makedirs(folder(static_folder), exist_ok=True)
    img.save(os.path.join(folder(static_folder), f'{slot}.webp'), 'WEBP', quality=82, method=6)


def delete_photo(static_folder, slot):
    if slot in SLOTS:
        path = os.path.join(folder(static_folder), f'{slot}.webp')
        if os.path.exists(path):
            os.remove(path)
