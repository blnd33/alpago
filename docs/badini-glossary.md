# Alpago Kurdish (Badini) glossary

The 100 words the website, admin panel and POS use most, in **Badini**, the Kurmanji Kurdish spoken in Duhok.
The app's Kurdish was a mix of Badini and Sorani. Every Sorani form in the "Was" column below has been replaced in
`app/translations*.py` and in the Kurdish written inside admin templates; the full before/after list is in
[badini-changes.md](badini-changes.md). Wording elsewhere may still vary and should be checked by a native Duhok speaker.
Use these words for any new Kurdish text. Website texts can be changed live in **Admin → Website → Texts**; admin-panel
wording needs a code change.

**Source:** Kurmanji Wiktionary ([ku.wiktionary.org](https://ku.wiktionary.org)) for the Kurmanji word and its Arabic meaning, plus English Wiktionary's
*Northern Kurdish* translation lists ([en.wiktionary.org](https://en.wiktionary.org)). No free, authoritative Badini–Arabic dictionary exists online, so the
Arabic-script spelling follows the standard Kurdish Arabic alphabet used in Duhok (ڤ ێ ۆ ە, no ڵ).

**How sure:** *high* = the dictionary gives this word with this meaning (and usually this Arabic); *medium* = the dictionary supports it but
Duhok usage may prefer another word (alternative given). **A native Duhok speaker should look over the *medium* rows.**

**Was:** the Sorani (Suleimani) word the app used before, where it was different.

| # | English | Arabic | Badini | Latin | Was | How sure | Note |
|---|---|---|---|---|---|---|---|
| 1 | Court | ملعب | یاریگەه | yarîgeh | | high | W: ar ملعب |
| 2 | Book (a court) | احجز | حجز بکە | hecz bike | | medium | Arabic loan everyone in Duhok uses; dictionary Kurmanji: *cih bigire* (جهـ بگرە) |
| 3 | Booking | حجز | حجز | hecz | | medium | same as above |
| 4 | Coach | مدرب | ڕاهێنەر | rahêner | | high | W: ar مدرب |
| 5 | Session (with a coach) | جلسة | سێشن | sêşin | | medium | Alpago says "session", not "lesson" (درس / وانە). سێشن is the loanword used in Duhok clubs and gyms; forms: سێشنێ, سێشنێن, سێشنان, سێشنەکێ |
| 6 | Tournament | بطولة | پالەوانێتی | palewanetî | پاڵەوانێتی | medium | W: şampiyonî = pelewanî; also *pêşbirk* (competition) |
| 7 | Membership | عضوية | ئەندامەتی | endametî | | high | W |
| 8 | Member | عضو | ئەندام | endam | | high | W |
| 9 | Player | لاعب | یاریزان | yarîzan | | medium | W: *yarîker* (یاریکەر) |
| 10 | Guest, visitor | ضيف، زائر | میڤان | mêvan | میوان | high | W: guest, visitor |
| 11 | Shop, store | متجر | فرۆشگەه | firoşgeh | | high | W: ar حانوت |
| 12 | Basket, cart | سلة | سەبەتە | sebete | | high | W: sepet, selik |
| 13 | Order | طلب | داخواز | daxwaz | داواکاری | high | W: ar طلب |
| 14 | Delivery | توصيل | گەهاندن | gihandin | گەیاندن | high | W: ar التوصيل |
| 15 | Pickup | استلام | وەرگرتن | wergirtin | | high | |
| 16 | Price | سعر | بها | biha | نرخ | high | W: price = biha, nirx |
| 17 | Hour | ساعة | دەمژمێر | demjimêr | | high | W: ar ساعة |
| 18 | Minute | دقيقة | خولەک | xulek | | high | W: ar دقيقة |
| 19 | Day | يوم | ڕۆژ | roj | | high | W |
| 20 | Week | أسبوع | حەفتی | heftî | | high | W |
| 21 | Month | شهر | هەیڤ | heyv | | high | W: meh, heyv |
| 22 | Year | سنة | سال | sal | | high | W: ar سنة |
| 23 | Today | اليوم | ئەڤرۆ | evro | ئەمڕۆ | high | W: îro; ئەڤرۆ is the Badini form |
| 24 | Tomorrow | غداً | سوبەهی | subehî | سبەی | high | W: sibe |
| 25 | Yesterday | أمس | دوهی | duhî | دوێنێ | high | W |
| 26 | Morning | صباح | سپێدە | spêde | | high | W: ar صباح |
| 27 | Evening | مساء | ئێڤار | êvar | | high | W |
| 28 | Night | ليل | شەڤ | şev | | high | W: ar ليل |
| 29 | Time | وقت | دەم | dem | | high | W: ar وقت |
| 30 | Date | تاريخ | ڕێکەفت | rêkeft | بەروار | medium | W gives *tarîx*; ڕێکەفت is what Duhok forms use |
| 31 | Period | فترة | دەم | dem | ماوە | high | |
| 32 | Name | اسم | ناڤ | nav | ناو | high | W |
| 33 | Phone | هاتف | تەلەفۆن | telefon | | high | W |
| 34 | Number | رقم | ژمارە | jimare | | high | W: hejmar, jimare |
| 35 | Address | عنوان | ناڤ و نیشان | navnîşan | | high | W: ar عنوان |
| 36 | Place, location | مكان | جه | cih | شوێن | high | W: ar مكان. "At the venue" = ل یانێ (at the club) |
| 37 | Message | رسالة | نامە | name | | medium | W: *peyam* |
| 38 | Send | أرسل | فرێکرن | firêkirin | | medium | W: şandin; فرێکرن is the Badini word |
| 39 | Save | حفظ | پاراستن | parastin | | high | W: save = parastin |
| 40 | Cancel | إلغاء | هەلوەشاندن | helweşandin | پاشگەزبوون، پەشێمانبوون | medium | cancel a booking/order. A popup's "Cancel" (close without saving) is **پاشڤە** (back), so it can't be read as "cancel the booking". Also *betal kirin* (بەتالکرن) |
| 41 | Delete | حذف | ژێبرن | jêbirin | سڕینەوە | high | W: ar الحذف |
| 42 | Edit | تعديل | دەستکاری | destkarî | | medium | |
| 43 | Change | تغيير | گوهۆڕین | guhorîn | گۆڕین | high | W: ar غيّر |
| 44 | Add | إضافة | زێدەکرن | zêdekirin | زیادکردن | high | W: add |
| 45 | Search | بحث | لێگەران | lêgerîn | گەڕان | high | W: ar بحث |
| 46 | Open | فتح | ڤەکرن | vekirin | کردنەوە | high | W |
| 47 | Close | أغلق | گرتن | girtin | | high | W: ar أغلق |
| 48 | Confirm | تأكيد | پشتڕاستکرن | piştrastkirin | پشتڕاستکردنەوە | high | W: confirmation |
| 49 | Pending, waiting | قيد الانتظار | چاڤەڕێ | çavrê | چاوەڕوانی | high | W: çaverê, bendewar |
| 50 | Choose | اختر | هەلبژێرە | hilbijêre | هەڵبژێرە | high | W: hilbijartin |
| 51 | Available | متاح | بەردەست | berdest | | high | W: ar متاح |
| 52 | Free, open slot | شاغر | ڤالا | vala | | high | |
| 53 | Full | ممتلئ | تژی | tijî | | high | W |
| 54 | New | جديد | نوو | nû | نوێ | high | W: ar جديد |
| 55 | All | الكل | هەمی | hemî | هەموو | high | W |
| 56 | Yes | نعم | بەلێ | belê | | high | W: ar نعم |
| 57 | No | لا | نەخێر | nexêr | | high | W: na |
| 58 | Only | فقط | تنێ | tenê | تەنها | high | |
| 59 | Now | الآن | نوکە | nuke | ئێستا | high | Badini form of *niha* |
| 60 | Status | الحالة | ڕەوش | rewş | دۆخ | high | W: ar حالة |
| 61 | Source | المصدر | ژێدەر | jêder | سەرچاوە | medium | |
| 62 | Website | الموقع | مالپەڕ | malper | ماڵپەڕ | high | W: website |
| 63 | Page | صفحة | لاپەڕ | laper | | high | W: rûpel, laper |
| 64 | Settings | الإعدادات | ڕێکخستن | rêkxistin | | medium | W: *mîheng* (میهەنگ) = settings; ڕێکخستن is better known in Duhok |
| 65 | Sign in | تسجيل الدخول | چوونا ژوورێ | çûna jûrê | چوونە ژوور | medium | W: *têketin* (تێکەتن) |
| 66 | Sign out | تسجيل الخروج | دەرکەفتن | derkeftin | | high | W: derketin, ar خرج |
| 67 | Password | كلمة المرور | پەیڤا نهێنی | peyva nihênî | | medium | W: *şîfre* (شیفرە) |
| 68 | User | مستخدم | بکارئینەر | bikarîner | بەکارهێنەر | high | W: bikarhêner, ar مستعمل |
| 69 | Customer | زبون | کڕیار | kirrîyar | | medium | W: *kirîdar* |
| 70 | Staff | موظف | کارمەند | karmend | | high | W |
| 71 | Report | تقرير | ڕاپۆرت | rapor | | high | W |
| 72 | Sales, selling | مبيعات | فرۆتن | firotin | فرۆشتن | high | W: ar باع |
| 73 | Income | دخل | داهات | dahat | | high | W |
| 74 | Expense | مصروف | خەرجی | xercî | | high | W: xerc |
| 75 | Debt | دين | دەین | deyn | قەرز | high | W: deyn, qer |
| 76 | Cash | نقد | کاش | kaş | | high | W: neqd (نەقد) |
| 77 | Card | بطاقة | کارت | kart | | high | W |
| 78 | Balance | الرصيد | بالانس | balans | باڵانس | medium | |
| 79 | Total | المجموع | کۆما گشتی | koma giştî | کۆی گشتی | medium | W: tevayî |
| 80 | Discount | خصم | داشکاندن | daşkandin | | medium | W: daxîn |
| 81 | Receipt, invoice | فاتورة | پسوولە | pisûle | پسووڵە | medium | W: meqbûz |
| 82 | Refund, return | إرجاع | زڤڕاندن | zivirandin | گەڕاندنەوە | high | W: vegerandin, ar أرجع |
| 83 | Exchange (item) | استبدال | گوهۆڕین | guhorîn | ئاڵوگۆڕ | high | |
| 84 | Product | منتج | بەرهەم | berhem | | high | W: product |
| 85 | Category | فئة | پۆل | pol | | medium | W: kategorî |
| 86 | Quantity | كمية | بڕ | bir | | medium | |
| 87 | Stock | مخزون | کۆگەه | kogeh | کۆگا، ئەنبار | medium | |
| 88 | Photo | صورة | وێنە | wêne | | high | W: ar صورة |
| 89 | Video | فيديو | ڤیدیۆ | vîdyo | | high | W |
| 90 | Colour | لون | ڕەنگ | reng | | high | W: ar لون |
| 91 | Language | لغة | زمان | ziman | | high | W |
| 92 | Description | وصف | وەسف | wesf | | medium | W: danasîn |
| 93 | Note | ملاحظة | تێبینی | têbînî | | high | W: note |
| 94 | Details | تفاصيل | هوورگلی | hûrgilî | | high | W: detail |
| 95 | Help | مساعدة | هاریکاری | harîkarî | | high | W: alîkarî |
| 96 | Error | خطأ | خەلەتی | xeletî | هەڵە | medium | W: xete, şaşî |
| 97 | Request | طلب | داخوازی | daxwazî | داواکاری | high | W: ar طلب |
| 98 | Level | مستوى | ئاست | ast | | high | W |
| 99 | Beginner | مبتدئ | دەستپێکەر | destpêker | | high | W: ar مبتدئ |
| 100 | Team | فريق | تیم | tîm | | high | W |

*W* = checked on Wiktionary. Spelling rules used: v→ڤ, ê→ێ, o→ۆ, e→ە, î→ی, û→وو, x→خ, ç→چ, ş→ش, j→ژ; a word that starts with a vowel takes ئ; Badini never uses ڵ.
