"""Seed Alpago with default settings, a super admin and demo courts.

Idempotent: running it again only fills in what is missing.

    py seed.py            (Windows)
    flask --app wsgi seed (Linux)
"""
import os
import secrets


def run_seed():
    from app import db
    from app.models.settings import Settings
    from app.models.user import User
    from app.models.stadium import Stadium
    from app.models.table import Table
    from app.models.coach import Coach

    created = []

    if not Settings.query.first():
        db.session.add(Settings(
            site_name='Alpago',
            tagline='Padel, privately.',
            opening_hour=8,
            closing_hour=1,            # closes 01:00, after midnight
            price_per_hour=40000,
            discount_percentage=20,
            discount_start_hour=8,
            discount_end_hour=14,
            phone='+964 750 000 0000',
            whatsapp='+964 750 000 0000',
            email='hello@alpago.iq',
            address='Duhok, Kurdistan Region, Iraq',
            instagram_url='https://instagram.com/alpago',
            module_store=False, module_gaming=False, module_tapane=False,
            module_sheets=False, module_training=True,
        ))
        created.append('settings')

    username = os.getenv('SEED_ADMIN_USERNAME', 'admin')
    if not User.query.filter_by(role=User.ROLE_SUPER_ADMIN).first() and \
            not User.query.filter_by(username=username).first():
        password = os.getenv('SEED_ADMIN_PASSWORD') or secrets.token_urlsafe(12)
        admin = User(username=username, email=os.getenv('SEED_ADMIN_EMAIL', 'admin@alpago.iq'),
                     role=User.ROLE_SUPER_ADMIN, is_active=True)
        admin.sync_role_flags()
        admin.set_password(password)
        db.session.add(admin)
        created.append('super admin')
        if not os.getenv('SEED_ADMIN_PASSWORD'):
            print('=' * 60)
            print(f'  Super admin created  ->  username: {username}')
            print(f'  Generated password   ->  {password}')
            print('  Change it in Admin > Users after the first sign-in.')
            print('=' * 60)

    if not Stadium.query.first():
        courts = [
            ('Court One', 'indoor', 'Our signature glass court under a high timber ceiling.',
             'Panoramic glass walls\nMondo artificial turf\nLED tournament lighting\nClimate controlled', 1),
            ('Court Two', 'indoor', 'A quieter court for long rallies and private lessons.',
             'Panoramic glass walls\nMondo artificial turf\nLED lighting\nClimate controlled', 2),
            ('Court Three', 'outdoor', 'Open-air court facing the mountains, best at golden hour.',
             'Open-air setting\nWind-screened glass\nFloodlit for evening play', 3),
        ]
        for name, ctype, desc, feats, order in courts:
            db.session.add(Stadium(name=name, court_type=ctype, description=desc, features=feats,
                                   location='Duhok', price_per_hour=40000, sort_order=order,
                                   is_active=True, show_in_pos=True, show_in_booking=True))
        created.append('3 demo courts')

    if not Table.query.first():
        for i in range(1, 7):
            db.session.add(Table(name=f'Lounge {i}', capacity=4, is_active=True))
        created.append('6 lounge tables')

    if not Coach.query.first():
        db.session.add(Coach(name='Head Coach', bio='Private and group sessions for every level.',
                             status=Coach.STATUS_COMING_SOON, is_active=True))
        created.append('1 placeholder coach')

    # Membership rank ladder. Only when no ladder is set up yet (no card type with a rank-up amount),
    # so a renamed or edited tier is never put back by a later deploy.
    from app.models.membership import MembershipPlan
    if not MembershipPlan.query.filter(MembershipPlan.min_deposit > 0).first():
        tiers = (
            # name, style, rank-up amount, court %, lounge %, description, book-ahead days, free hours/month, perks
            ('Silver', 'silver', 0, 5, 5, 'Every member starts here: member prices on courts and the lounge.', 0, 0, None),
            ('Gold', 'gold', 1_000_000, 10, 10, None, 21, 0, 'Free racket rental'),
            ('Platinum', 'platinum', 4_000_000, 15, 15, None, 30, 1, 'Free racket rental\nPriority on the waitlist'),
        )
        for order, (name, style, min_dep, court, lounge, desc, ahead, hours, perks) in enumerate(tiers, start=1):
            if not MembershipPlan.query.filter_by(name=name).first():
                db.session.add(MembershipPlan(name=name, style=style, min_deposit=min_dep, court_discount=court,
                                              lounge_discount=lounge, description=desc, price=0, validity_days=None,
                                              included_credit=0, sort_order=order, is_active=True,
                                              book_ahead_days=ahead, monthly_free_hours=hours, perks=perks))
        created.append('Silver, Gold and Platinum cards')

    db.session.commit()
    print('Seed complete:', ', '.join(created) if created else 'nothing to add')


if __name__ == '__main__':
    from app import create_app
    app = create_app()
    with app.app_context():
        run_seed()
