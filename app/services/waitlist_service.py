"""Waitlist logic: join, detect freed slots, notify guests.

When a booking is cancelled/rejected/deleted, or a court closure is removed, the
freed hours are checked against everyone still waiting for that venue day. Each
matching guest whose whole requested slot is now free (on their court, or on any
court if they did not mind which) is marked "notified":
  - a web push goes to every browser they subscribed from, and
  - the admins get an in-app notification with a prefilled WhatsApp link.
Everyone who matches is told at once: the first one to book gets the slot.
"""
from datetime import datetime, timedelta
from urllib.parse import quote

from app import db
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.models.waitlist import WaitlistEntry
from app.services.slots import slot_start, slot_problem, booking_span


def phone_key(phone):
    digits = ''.join(ch for ch in (phone or '') if ch.isdigit())
    return digits[-9:]


def entry_span(entry, settings=None):
    settings = settings or Settings.query.first()
    start = slot_start(entry.day, entry.start_hour, settings)
    return start, start + timedelta(hours=max(1, int(entry.duration_hours or 1)))


def candidate_courts(entry):
    if entry.stadium_id:
        court = db.session.get(Stadium, entry.stadium_id)
        return [court] if court and court.is_active else []
    return Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()


def free_court_for(entry, settings=None):
    """First court where the entry's whole slot is free right now, else None."""
    start, end = entry_span(entry, settings)
    if start < datetime.now() - timedelta(minutes=59):
        return None
    hours = int(entry.duration_hours or 1)
    for court in candidate_courts(entry):
        if slot_problem(court.id, start, hours) is None:
            return court
    return None


def whatsapp_url(entry, court=None, site_name=None):
    phone = ''.join(ch for ch in (entry.customer_phone or '') if ch.isdigit())
    if phone.startswith('00'):
        phone = phone[2:]
    elif phone.startswith('0'):
        phone = '964' + phone[1:]
    if not phone:
        return None
    site = site_name or ((Settings.query.first() or Settings()).site_name or 'Alpago')
    where = (court or entry.notified_court or entry.stadium)
    where = f' on {where.name}' if where else ''
    msg = (f"{site}: good news, {entry.customer_name}. The slot you were waiting for "
           f"({entry.day.strftime('%a %d %b')}, {entry.time_label}{where}) is free now. "
           f"Reply to this message or book online to take it. First come, first served.")
    return f'https://wa.me/{phone}?text={quote(msg)}'


def _push_entry(entry, court):
    """Web push to every browser the guest subscribed from. Returns how many were delivered."""
    try:
        import json
        from pywebpush import webpush, WebPushException
        from app.models.customer_push_subscription import CustomerPushSubscription
        from app.services.push_service import _ensure_keys, vapid_claims
        priv_file, _ = _ensure_keys()
        settings = Settings.query.first()
        site = (settings.site_name if settings else None) or 'Alpago'
        body = (f"{entry.day.strftime('%a %d %b')} · {entry.time_label}"
                f"{' · ' + court.name if court else ''}. First to book gets it.")
        sent = 0
        for sub in CustomerPushSubscription.query.filter_by(waitlist_entry_id=entry.id).all():
            try:
                webpush(subscription_info={'endpoint': sub.endpoint, 'keys': {'p256dh': sub.p256dh, 'auth': sub.auth}},
                        data=json.dumps({'title': f'{site}: your slot is free', 'body': body,
                                         'url': f'/waitlist/{entry.token}'}),
                        vapid_private_key=priv_file, vapid_claims=vapid_claims())
                sent += 1
            except WebPushException as exc:
                if getattr(getattr(exc, 'response', None), 'status_code', None) in (404, 410):
                    db.session.delete(sub)
            except Exception:
                pass
        return sent
    except Exception as exc:
        print('Waitlist push error:', exc)
        return 0


def notify_entry(entry, court, tell_admins=True):
    entry.status = 'notified'
    entry.notified_at = datetime.utcnow()
    entry.notified_court_id = court.id if court else None
    db.session.commit()
    pushed = _push_entry(entry, court)
    if tell_admins:
        try:
            from app.services.notify import notify_admins
            notify_admins(title='Waitlist: slot is free',
                          message=f"{entry.customer_name} · {entry.day:%d %b} {entry.time_label}"
                                  f"{' · ' + court.name if court else ''}"
                                  f"{' · push sent' if pushed else ' · send WhatsApp'}",
                          url='/admin/waitlist', ntype='waitlist')
        except Exception as exc:
            print('Waitlist notify error:', exc)
    return pushed


def check_waitlist_between(stadium_id, start_dt, end_dt):
    """Notify waiting guests whose slot overlaps [start_dt, end_dt) and is now free. Returns the count."""
    settings = Settings.query.first()
    q = WaitlistEntry.query.filter(
        WaitlistEntry.status == 'waiting',
        WaitlistEntry.day.between(start_dt.date() - timedelta(days=1), end_dt.date()),
    )
    if stadium_id:
        q = q.filter(db.or_(WaitlistEntry.stadium_id.is_(None), WaitlistEntry.stadium_id == stadium_id))
    count = 0
    for entry in q.order_by(WaitlistEntry.created_at).all():
        e_start, e_end = entry_span(entry, settings)
        if not (e_start < end_dt and start_dt < e_end):
            continue
        court = free_court_for(entry, settings)
        if court:
            notify_entry(entry, court)
            count += 1
    return count


def on_booking_freed(booking):
    """Call after a booking stops holding its slot (cancelled, rejected, deleted)."""
    if not booking or not booking.start_time:
        return 0
    try:
        start, end = booking_span(booking)
        return check_waitlist_between(booking.stadium_id, start, end)
    except Exception as exc:
        print('Waitlist check error:', exc)
        db.session.rollback()
        return 0


def mark_booked(booking):
    """A new booking from someone on the waitlist closes their matching entries."""
    if not booking or not booking.customer_phone or not booking.start_time:
        return 0
    key = phone_key(booking.customer_phone)
    if not key:
        return 0
    settings = Settings.query.first()
    b_start, b_end = booking_span(booking)
    rows = WaitlistEntry.query.filter(
        WaitlistEntry.status.in_(('waiting', 'notified')),
        WaitlistEntry.day.between(b_start.date() - timedelta(days=1), b_end.date()),
    ).all()
    n = 0
    for entry in rows:
        if phone_key(entry.customer_phone) != key:
            continue
        e_start, e_end = entry_span(entry, settings)
        if e_start < b_end and b_start < e_end:
            entry.status = 'booked'
            entry.booking_id = booking.id
            n += 1
    if n:
        db.session.commit()
    return n


def waiting_count():
    from datetime import date
    return WaitlistEntry.query.filter(WaitlistEntry.status.in_(('waiting', 'notified')),
                                      WaitlistEntry.day >= date.today()).count()


# ---------------------------------------------------------------------------
# Joining
# ---------------------------------------------------------------------------
class WaitlistError(ValueError):
    pass


def join(stadium_id, day, start_hour, duration, name, phone, note=None, source='website', require_taken=True):
    """Create (or return the existing) waitlist entry. Raises WaitlistError with a guest-facing message."""
    from datetime import date
    from app.utils.hours import venue_hours
    name = (name or '').strip()[:100]
    phone = (phone or '').strip()[:20]
    if not name or len(phone_key(phone)) < 7:
        raise WaitlistError('Please enter your name and a phone number we can reach you on.')
    if day is None or day < date.today():
        raise WaitlistError('Please choose today or a later day.')
    if day > date.today() + timedelta(days=60):
        raise WaitlistError('The waitlist is open for the next 60 days.')
    settings = Settings.query.first()
    try:
        start_hour = int(start_hour) % 24
        duration = max(1, min(4, int(duration or 1)))
    except (TypeError, ValueError):
        raise WaitlistError('Please choose a start time.')
    if start_hour not in venue_hours(settings):
        raise WaitlistError('Please choose a time inside opening hours.')
    court = None
    if stadium_id:
        court = db.session.get(Stadium, int(stadium_id))
        if not court or not court.is_active:
            raise WaitlistError('Please choose a court.')

    # Same guest, same slot: keep one entry.
    for e in WaitlistEntry.query.filter(WaitlistEntry.day == day, WaitlistEntry.start_hour == start_hour,
                                        WaitlistEntry.status.in_(('waiting', 'notified'))).all():
        if phone_key(e.customer_phone) == phone_key(phone) and (e.stadium_id or None) == (court.id if court else None):
            return e, False

    entry = WaitlistEntry(stadium_id=court.id if court else None, day=day, start_hour=start_hour,
                          duration_hours=duration, customer_name=name, customer_phone=phone,
                          note=(note or '').strip()[:300] or None, source=source)
    start, _ = entry_span(entry, settings)
    if start < datetime.now() - timedelta(minutes=59):
        raise WaitlistError('That time has already passed.')
    if require_taken and free_court_for(entry, settings):
        raise WaitlistError('Good news: that slot is free right now, so there is no need to wait. Book it directly.')
    db.session.add(entry)
    db.session.commit()
    return entry, True
