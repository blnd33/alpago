"""Photos for the public website (hero, courts, academy, lounge, club, visit).

They are uploaded in Admin > Settings > Website photos and saved as
static/uploads/site/<slot>.webp. Until one is uploaded the built-in photo in
static/media/site is used, and without that an illustration in the brand
colours, so the site never shows an empty box.
"""
import os

SLOTS = ('hero', 'courts', 'academy', 'lounge', 'club', 'visit', 'tournaments', 'membership', 'store')
_REL = ('uploads', 'site')


def folder(static_folder):
    return os.path.join(static_folder, *_REL)


_BUILT_IN = ('media', 'site')   # photos that ship with the code (tracked in git)


def photo_url(static_folder, slot):
    """An uploaded photo (Admin > Website) first, then the built-in one, else None."""
    if slot not in SLOTS:
        return None
    for rel in (_REL, _BUILT_IN):
        path = os.path.join(static_folder, *rel, f'{slot}.webp')
        if os.path.exists(path):
            return f"/static/{'/'.join(rel)}/{slot}.webp?v={int(os.path.getmtime(path))}"
    return None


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


# ---------------- Home page video ----------------
# The built-in video ships in static/media (tracked in git). A video uploaded in
# Admin > Website goes to static/uploads/site and wins over the built-in one.
VIDEO_FILES = {'main': 'hero.mp4', 'small': 'hero-small.mp4', 'poster': 'hero-poster.jpg'}
VIDEO_MAX_MB = 9   # nginx accepts 10 MB per upload


def _url(static_folder, rel_parts, name):
    path = os.path.join(static_folder, *rel_parts, name)
    if not os.path.exists(path):
        return None
    return f"/static/{'/'.join(rel_parts)}/{name}?v={int(os.path.getmtime(path))}"


def video_urls(static_folder):
    """{'main', 'small', 'poster', 'custom'}; uploaded files first, then the built-in ones. None if no video."""
    out = {'custom': False}
    for key, name in VIDEO_FILES.items():
        url = _url(static_folder, _REL, name)
        if url:
            out['custom'] = True
        out[key] = url or _url(static_folder, ('media',), name)
    return out if out['main'] else None


def save_video(static_folder, key, file_storage):
    """key: main | small | poster. Raises ValueError on a bad file."""
    if key not in VIDEO_FILES:
        raise ValueError('Unknown video file')
    data = file_storage.stream.read(VIDEO_MAX_MB * 1024 * 1024 + 1)
    if len(data) > VIDEO_MAX_MB * 1024 * 1024:
        raise ValueError(f'Keep the file under {VIDEO_MAX_MB} MB so it loads quickly')
    if key == 'poster':
        from PIL import Image, ImageOps
        try:
            img = ImageOps.exif_transpose(Image.open(__import__('io').BytesIO(data))).convert('RGB')
        except Exception:
            raise ValueError('Choose a JPG, PNG or WebP image for the still')
        img.thumbnail((1920, 1920))
        os.makedirs(folder(static_folder), exist_ok=True)
        img.save(os.path.join(folder(static_folder), VIDEO_FILES[key]), 'JPEG', quality=82, optimize=True)
        return
    if data[4:8] != b'ftyp':
        raise ValueError('Choose an MP4 video')
    os.makedirs(folder(static_folder), exist_ok=True)
    with open(os.path.join(folder(static_folder), VIDEO_FILES[key]), 'wb') as fh:
        fh.write(data)


def delete_uploaded_video(static_folder):
    for name in VIDEO_FILES.values():
        path = os.path.join(folder(static_folder), name)
        if os.path.exists(path):
            os.remove(path)


def delete_photo(static_folder, slot):
    if slot in SLOTS:
        path = os.path.join(folder(static_folder), f'{slot}.webp')
        if os.path.exists(path):
            os.remove(path)


# ---------------- Sponsor logos (moving bar) ----------------
# Saved as static/uploads/sponsors/<id>-<random>.webp; a new name on every upload
# so browsers never keep showing an old logo. Transparency is kept.
SPONSOR_REL = ('uploads', 'sponsors')


def save_sponsor_logo(static_folder, sponsor_id, file_storage, old_name=None):
    """Validate an uploaded logo, store it as WebP and return the new file name. Raises ValueError."""
    import secrets
    from PIL import Image, ImageOps
    try:
        img = Image.open(file_storage.stream)
        img.load()
    except Exception:
        raise ValueError('Choose a PNG, JPG or WebP logo')
    img = ImageOps.exif_transpose(img)
    has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
    img = img.convert('RGBA' if has_alpha else 'RGB')
    if has_alpha:  # trim empty see-through edges so the logo fills its tile
        box = img.getchannel('A').getbbox()
        if box:
            img = img.crop(box)
    img.thumbnail((600, 200))
    target = os.path.join(static_folder, *SPONSOR_REL)
    os.makedirs(target, exist_ok=True)
    name = f'{int(sponsor_id)}-{secrets.token_hex(4)}.webp'
    img.save(os.path.join(target, name), 'WEBP', quality=90, method=6)
    delete_sponsor_logo(static_folder, old_name)
    return name


def delete_sponsor_logo(static_folder, name):
    if not name or '/' in name or '\\' in name or name.startswith('.'):
        return
    path = os.path.join(static_folder, *SPONSOR_REL, name)
    if os.path.exists(path):
        os.remove(path)
