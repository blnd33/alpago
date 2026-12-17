# Import every model so Alembic autogenerate sees the full schema.
from app.models.user import User
from app.models.product import Product
from app.models.category import Category
from app.models.order import Order, OrderItem
from app.models.booking import Booking
from app.models.stadium import Stadium, Court
from app.models.settings import Settings
from app.models.table import Table
from app.models.pos_session import POSSession
from app.models.pos_order import POSOrder, POSOrderItem
from app.models.pos_return import POSReturn, POSReturnItem
from app.models.expense import Expense
from app.models.coach import Coach
from app.models.coach_training_request import CoachTrainingRequest
from app.models.coach_lesson import CoachLesson
from app.models.gaming_station import GamingStation
from app.models.gaming_booking import GamingBooking
from app.models.push_subscription import PushSubscription
from app.models.customer_push_subscription import CustomerPushSubscription
from app.models.notification import Notification
from app.models.activity_log import ActivityLog
from app.models.manual_debt import ManualDebt
from app.models.court_block import CourtBlock
from app.models.waitlist import WaitlistEntry
from app.models.booking_series import BookingSeries
from app.models.pos_payment import POSPayment
from app.models.tournament import Tournament, TournamentEntry, TournamentMatch
from app.models.membership import MembershipPlan, Member, CardTransaction, LoyaltyReward, MemberOffer, CardRequest
from app.models.site_content import SiteText, SiteOption, Sponsor
from app.models.open_game import OpenGame, OpenGamePlayer
from app.models.gift_card import GiftCard, GiftUse
