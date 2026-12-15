# Admin panel + POS labels: key -> (en, ar, ku)
# Kurdish strings follow the Badini usage common in Duhok; have a native
# speaker review them before launch.
ADMIN_STRINGS = {
    # Sidebar groups
    'nav_overview': ('Overview', 'نظرة عامة', 'گشتی'),
    'nav_bookings': ('Bookings', 'الحجوزات', 'حجزکرن'),
    'nav_venue': ('Venue', 'المكان', 'یانە'),
    'nav_sales': ('Sales & POS', 'المبيعات ونقطة البيع', 'فرۆتن و POS'),
    'nav_finance': ('Finance', 'المالية', 'دارایی'),
    'nav_people': ('People', 'الأشخاص', 'کەس'),
    'nav_system': ('Settings', 'الإعدادات', 'ڕێکخستن'),
    # Pages
    'dashboard': ('Dashboard', 'لوحة التحكم', 'داشبۆرد'),
    'pending_bookings': ('Pending', 'بانتظار الموافقة', 'چاوەڕێ'),
    'cancel_requests': ('Cancel requests', 'طلبات الإلغاء', 'داخوازیێن هەلوەشاندنێ'),
    'all_bookings': ('All bookings', 'كل الحجوزات', 'هەمی حجز'),
    'bookings': ('Bookings', 'الحجوزات', 'حجزکرن'),
    'training_requests': ('Training requests', 'طلبات التدريب', 'داخوازیێن ڕاهێنانێ'),
    'gaming_bookings': ('Gaming bookings', 'حجوزات الألعاب', 'حجزێن یاریان'),
    'courts': ('Courts', 'الملاعب', 'یاریگەه'),
    'coaches': ('Coaches', 'المدربون', 'ڕاهێنەر'),
    'tables': ('Tables', 'الطاولات', 'مێز'),
    'gaming_stations': ('Gaming stations', 'محطات الألعاب', 'ئامێرێن یاریێ'),
    'pos': ('Point of sale', 'نقطة البيع', 'خالا فرۆتنێ'),
    'products': ('Products', 'المنتجات', 'بەرهەم'),
    'categories': ('Categories', 'التصنيفات', 'جۆر'),
    'print_barcodes': ('Barcodes', 'الباركود', 'بارکۆد'),
    'orders': ('Online orders', 'الطلبات', 'داخوازی'),
    'invoices': ('Invoices', 'الفواتير', 'پسوولە'),
    'receipt_archive': ('Receipt archive', 'أرشيف الإيصالات', 'ئەرشیفا پسوولان'),
    'reports': ('Reports', 'التقارير', 'ڕاپۆرت'),
    'expenses': ('Expenses', 'المصاريف', 'خەرجی'),
    'users': ('Team & access', 'المستخدمون', 'بکارهێنەر'),
    'settings': ('Settings', 'الإعدادات', 'ڕێکخستن'),
    'view_site': ('View website', 'عرض الموقع', 'دیتنا مالپەڕی'),
    'nav_website': ('Website', 'الموقع', 'مالپەڕ'),
    'logout': ('Sign out', 'تسجيل الخروج', 'دەرکەفتن'),
    'notifications': ('Notifications', 'الإشعارات', 'ئاگەهداری'),
    'no_notifications': ('No notifications yet', 'لا توجد إشعارات', 'چ ئاگەهداری نینن'),
    'mark_all_read': ('Mark all read', 'تحديد الكل كمقروء', 'هەمی خواندی'),
    'enable_push': ('Enable alerts', 'تفعيل التنبيهات', 'چالاککرنا ئاگەهداریێ'),
    'push_on': ('Alerts on', 'التنبيهات مفعلة', 'ئاگەهداری چالاکە'),
    'install_app': ('Install app', 'تثبيت التطبيق', 'دامەزراندن'),
    'menu': ('Menu', 'القائمة', 'لیست'),
    'signed_in_as': ('Signed in as', 'مسجل الدخول باسم', 'چوویە ژوور وەک'),
    # Dashboard
    'good_morning': ('Good morning', 'صباح الخير', 'سپێدە باش'),
    'good_afternoon': ('Good afternoon', 'مساء الخير', 'ڕۆژ باش'),
    'good_evening': ('Good evening', 'مساء الخير', 'ئێڤار باش'),
    'today_at_venue': ('Today at the venue', 'اليوم في المكان', 'ئەڤرۆ ل یانێ'),
    'dash_waiting_one': ('1 booking is waiting for your approval', 'حجز واحد بانتظار موافقتك', '١ حجز چاڤەڕێی پەسەندکرنا تە یە'),
    'dash_waiting_many': ('{n} bookings are waiting for your approval', '{n} حجوزات بانتظار موافقتك', '{n} حجز چاڤەڕێی پەسەندکرنا تە نە'),
    'dash_on_court': ('{n} on court today.', '{n} على الملاعب اليوم.', '{n} ئەڤرۆ ل سەر یاریگەهێ.'),
    'dash_in_hours': ("{n} in today's venue hours", '{n} ضمن ساعات العمل اليوم', '{n} د دەمژمێرێن کارێ ئەڤرۆ دا'),
    'dash_rev_meta': ('Confirmed and completed courts', 'الملاعب المؤكدة والمكتملة', 'یاریگەهێن پەسەندکری و تەمامکری'),
    'dash_add_court': ('Add a court', 'أضف ملعباً', 'یاریگەهەکێ زێدە بکە'),
    'dash_nothing_waiting': ('Nothing waiting. All bookings are handled.', 'لا شيء بالانتظار. تمت معالجة كل الحجوزات.', 'چ تشت چاڤەڕێ نینە. هەمی حجز هاتینە کرن.'),
    'dash_live': ('Live', 'مباشر', 'ڕاستەوخۆ'),
    'dash_no_activity': ('No activity yet today.', 'لا يوجد نشاط اليوم بعد.', 'هێشتا چ چالاکی ئەڤرۆ نینە.'),
    'today_bookings': ("Today's bookings", 'حجوزات اليوم', 'حجزێن ئەڤرۆ'),
    'today_revenue': ("Today's court revenue", 'إيراد الملاعب اليوم', 'داهاتا ئەڤرۆ'),
    'awaiting_approval': ('Awaiting approval', 'بانتظار الموافقة', 'چاوەڕێی پەسەندکرنێ'),
    'total_bookings': ('All-time bookings', 'إجمالي الحجوزات', 'کۆما حجزان'),
    'court_timeline': ("Today's courts", 'جدول الملاعب اليوم', 'خشتەیا یاریگەهان'),
    'timeline_hint': ('Read-only view of every booking today, per court.', 'عرض لكل حجوزات اليوم لكل ملعب.', 'دیتنا هەمی حجزێن ئەڤرۆ بۆ هەر یاریگەهەکێ.'),
    'recent_bookings': ('Recent bookings', 'أحدث الحجوزات', 'دوماهیک حجز'),
    'recent_orders': ('Recent orders', 'أحدث الطلبات', 'دوماهیک داخوازی'),
    'activity_today': ('Activity today', 'نشاط اليوم', 'چالاکیێن ئەڤرۆ'),
    'needs_attention': ('Needs your attention', 'بحاجة لانتباهك', 'پێدڤی ب سەرنجێ'),
    'view_all': ('View all', 'عرض الكل', 'هەمی ببینە'),
    'store_revenue': ('Store revenue', 'إيراد المتجر', 'داهاتا فرۆشگەهێ'),
    'active_products': ('Active products', 'المنتجات النشطة', 'بەرهەمێن چالاک'),
    'free': ('Free', 'متاح', 'بەردەستە'),
    'now': ('Now', 'الآن', 'نوکە'),
    'no_courts': ('No active courts yet.', 'لا توجد ملاعب نشطة.', 'چ یاریگەهێن چالاک نینن.'),
    # Common
    'actions': ('Actions', 'الإجراءات', 'کار'),
    'add': ('Add', 'إضافة', 'زێدەکرن'),
    'address': ('Address', 'العنوان', 'ناڤنیشان'),
    'all': ('All', 'الكل', 'هەمی'),
    'autoprint': ('Auto-print', 'طباعة تلقائية', 'چاپا خۆکار'),
    'card': ('Card', 'بطاقة', 'کارت'),
    'cash': ('Cash', 'نقداً', 'کاش'),
    'pending': ('Pending', 'قيد الانتظار', 'چاوەڕێ'),
    'confirmed': ('Confirmed', 'مؤكد', 'پشتڕاستکری'),
    'completed': ('Completed', 'مكتمل', 'تمام بوو'),
    'cancelled': ('Cancelled', 'ملغي', 'هەلوەشاندی'),
    'delivered': ('Delivered', 'تم التوصيل', 'گەهاندی'),
    'confirm': ('Confirm', 'تأكيد', 'پشتڕاستکرن'),
    'customer_email': ('Email', 'البريد الإلكتروني', 'ئیمەیل'),
    'delivery': ('Delivery', 'توصيل', 'گەهاندن'),
    'delivery_method': ('Delivery method', 'طريقة الاستلام', 'ڕێکا وەرگرتنێ'),
    'pickup': ('Pickup', 'استلام', 'وەرگرتن ژ یانێ'),
    'no_bookings': ('No bookings yet', 'لا توجد حجوزات', 'چ حجز نینن'),
    'no_orders': ('No orders yet', 'لا توجد طلبات', 'چ داخوازی نینن'),
    'save_changes': ('Save changes', 'حفظ التغييرات', 'پاراستنا گوهۆڕینان'),
    'court': ('Court', 'الملعب', 'یاریگەه'),
    'code': ('Code', 'الرمز', 'کۆد'),
    'customer': ('Customer', 'العميل', 'کڕیار'),
    'status': ('Status', 'الحالة', 'ڕەوش'),
    'date': ('Date', 'التاريخ', 'ڕێکەفت'),
    'time': ('Time', 'الوقت', 'دەم'),
    'amount': ('Amount', 'المبلغ', 'بڕ'),
    # POS
    'pos_floor': ('Floor', 'الصالة', 'هۆل'),
    'quick_sale': ('Quick sale', 'بيع سريع', 'فرۆتنا خێرا'),
    'pos_archive': ('Receipts', 'الفواتير', 'پسوولە'),
    'admin_short': ('Admin', 'الإدارة', 'ڕێڤەبەری'),
    'available': ('Available', 'متاح', 'بەردەستە'),
    'occupied': ('In use', 'مشغول', 'مژوولە'),
    'start_session': ('Start session', 'بدء جلسة', 'دەستپێکرنا دانیشتنێ'),
    'open_session': ('Open session', 'عرض الجلسة', 'ڤەکرنا دانیشتنێ'),
    'play_time': ('Playing', 'وقت اللعب', 'دەمێ یاریێ'),
    'min_short': ('min', 'د', 'خ'),
    'per_hour': ('per hour', 'للساعة', 'بۆ هەر دەمژمێرەکێ'),
    'barcode_lookup': ('Price check', 'فحص السعر', 'پشکنینا بهایی'),
    'barcode_hint': ('Scan a product barcode or type the number, then press Enter.', 'امسح باركود المنتج أو اكتب الرقم ثم اضغط Enter.', 'بارکۆدێ بەرهەمی سکان بکە یان ژمارێ بنڤیسە، پاشان Enter.'),
    'lookup': ('Look up', 'بحث', 'لێگەڕیان'),
    'customer_name_opt': ('Guest name (optional)', 'اسم الزبون (اختياري)', 'ناڤێ کڕیاری (هەلبژارتی)'),
    'phone_opt': ('Phone (optional)', 'رقم الهاتف (اختياري)', 'ژمارا تەلەفۆنێ (هەلبژارتی)'),
    'cancel': ('Cancel', 'إلغاء', 'هەلوەشاندن'),   # annul a booking / order
    'dismiss': ('Cancel', 'إلغاء', 'پاشڤە'),        # close a popup without saving (Badini "back"; هەلوەشاندن would read as "cancel the booking")
    'start': ('Start', 'بدء', 'دەستپێکرن'),
    'gaming': ('Gaming', 'الألعاب', 'یاری'),
    'start_court_title': ('Start a court session', 'بدء جلسة ملعب', 'دەستپێکرنا دانیشتنا یاریگەهێ'),
    'start_court_hint': ('The clock starts now. Billing rounds up to the next full hour.', 'يبدأ الوقت الآن. يتم احتساب الساعة كاملة.', 'دەم نوکە دەستپێدکەت. حسابکرن ب دەمژمێرا تمام.'),
    'live_floor': ('Live floor', 'الصالة الآن', 'هۆل نوکە'),
    'in_use_count': ('in use', 'مشغول', 'مژوول'),
    # Receipt
    'receipt': ('Receipt', 'الفاتورة', 'پسوولە'),
    'invoice_no': ('Receipt no.', 'رقم الفاتورة', 'ژمارا پسوولێ'),
    'location': ('Location', 'الموقع', 'جه'),
    'court_time': ('Court time', 'وقت اللعب', 'دەمێ یاریێ'),
    'hours_short': ('h', 'س', 'د'),
    'returns': ('Returns', 'مرجعات', 'زڤڕاندن'),
    'original_total': ('Original total', 'الفاتورة الأصلية', 'کۆیا ئەسلی'),
    'refund_value': ('Refunded', 'قيمة الإرجاع', 'بهایێ زڤڕاندی'),
    'exchange_items': ('Exchange items', 'منتجات الاستبدال', 'بەرهەمێن گوهۆڕینێ'),
    'exchange_tag': ('exchange', 'استبدال', 'گوهۆڕین'),
    'discount': ('Discount', 'خصم', 'داشکاندن'),
    'net_total': ('Total', 'الصافي', 'کۆما گشتی'),
    'paid': ('Paid', 'تم الدفع', 'هاتە دان'),
    'adjusted_receipt': ('Adjusted after return', 'فاتورة معدّلة بعد الإرجاع', 'پسوولا گوهۆڕی پشتی زڤڕاندنێ'),
    'print': ('Print', 'طباعة', 'چاپکرن'),
    'back': ('Back', 'رجوع', 'زڤڕین'),
    'new_session': ('New session', 'جلسة جديدة', 'دانیشتنا نوو'),
    'thank_you': ('Thank you for playing with us.', 'شكراً لزيارتكم.', 'سوپاس بۆ سەرەدانا هەوە.'),
    # Settings / modules
    'modules': ('Modules', 'الوحدات', 'مۆدیول'),
    'modules_hint': ('Turn optional parts of Alpago on or off. Hidden modules disappear from the sidebar and the website.',
                     'شغّل أو أوقف الأجزاء الاختيارية. الوحدات المخفية تختفي من القائمة والموقع.',
                     'بەشێن هەلبژارتی چالاک یان ناچالاک بکە. مۆدیولێن ڤەشارتی ژ لیستێ و مالپەڕی دچن.'),
    'module_store': ('Online store', 'المتجر الإلكتروني', 'فرۆشگەها ئۆنلاین'),
    'module_gaming': ('Gaming lounge', 'صالة الألعاب', 'هۆلا یاریان'),
    'module_tapane': ('Tapane sync', 'مزامنة Tapane', 'هاوکاتکرنا Tapane'),
    'module_sheets': ('Google Sheets sync', 'مزامنة Google Sheets', 'هاوکاتکرنا Google Sheets'),
    'module_training': ('Coaching & academy', 'التدريب والأكاديمية', 'ڕاهێنان و ئەکادیمی'),
}

# Venue operations (closures, waitlist, recurring, split payment, tournaments, stock)
from app.translations_ops import OPS_STRINGS  # noqa: E402
ADMIN_STRINGS.update(OPS_STRINGS)
from app.translations_members import MEMBER_STRINGS  # noqa: E402
ADMIN_STRINGS.update(MEMBER_STRINGS)
from app.translations_lessons import LESSON_STRINGS  # noqa: E402
ADMIN_STRINGS.update(LESSON_STRINGS)
from app.translations_owner import OWNER_STRINGS  # noqa: E402
ADMIN_STRINGS.update(OWNER_STRINGS)
ADMIN_STRINGS.setdefault('module_tournaments', ('Tournaments', 'البطولات', 'پالەوانێتی'))

_LANG_INDEX = {'en': 0, 'ar': 1, 'ku': 2}


def admin_translation(key, lang):
    row = ADMIN_STRINGS.get(key)
    if not row:
        return None
    return row[_LANG_INDEX.get(lang, 0)] or row[0]
from app.translations_site import SITE_STRINGS  # noqa: E402
ADMIN_STRINGS.update(SITE_STRINGS)
