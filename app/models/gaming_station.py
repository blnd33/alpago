from app import db


class GamingStation(db.Model):
    __tablename__ = 'gaming_station'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    station_type = db.Column(db.String(20), nullable=False)  # PC / PlayStation / Wheel
    price_per_hour = db.Column(db.Float, default=0)
    is_active = db.Column(db.Boolean, default=True)

    def __repr__(self):
        return f'<GamingStation {self.name}>'

    def get_type_label(self):
        labels = {'PC': 'PC', 'PlayStation': 'PlayStation', 'Wheel': 'Wheel Game'}
        return labels.get(self.station_type, self.station_type)

    def get_type_icon(self):
        icons = {'PC': 'fas fa-desktop', 'PlayStation': 'fas fa-gamepad', 'Wheel': 'fas fa-car'}
        return icons.get(self.station_type, 'fas fa-gamepad')
