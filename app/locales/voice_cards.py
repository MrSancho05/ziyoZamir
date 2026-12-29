"""🎤 «Ovozli buyruqlar» kartalari matni (uz lotin va ru; kirill texts.py da o'zi hosil bo'ladi).

Bitta amal = `vc_<id>`: «nomi§qachon aytiladi§namuna§nima bo'ladi». Qaysi rol nimani ko'rishi —
`app/services/voice_guide.py` dagi CARDS. {ok}, {undo} kabi o'rinbosarlar botdagi haqiqiy tugma nomlari bilan
to'ldiriladi (voice_guide.BUTTONS), shuning uchun qo'llanma tugma matnidan ajralib qolmaydi.

⚠️ CLAUDE.md qoidasi: bot imkoniyati o'zgarsa, shu fayl, CARDS va docs/AI_VOICE_GUIDE_UZ.md ham o'zgaradi."""

VOICE_UZ = {
    # ---------------- bosh oyna ----------------
    "vg_title": "🎤 <b>Ovozli buyruqlar</b>",
    "vg_role_admin": "👤 <b>Admin</b>: ombor, do'kon qarzlari, xarajat, yo'qlama, hisobot va foydalanuvchilar.",
    "vg_role_boss": "📈 <b>Boss</b>: hisobotlar, do'kon qarzlari, ombor, xarajat va ishchilar.",
    "vg_role_storekeeper": "📦 <b>Sklad nazoratchisi</b>: kirim, chiqim, ombor, xarajat, yo'qlama va to'lov hisoboti.",
    "vg_role_master": "🧰 <b>Usta</b>: ombordan mol olish va qoldiqni bilish.",
    "vg_how": "🎙 Mikrofonni bosib turib gapiring yoki yozib yuboring. Uzatilgan ovoz va audio fayl ham bo'ladi.\n"
              "✅ Ovoz o'zi hech narsa yozmaydi: kartadagi tugmani o'zingiz bosasiz.\n"
              "↩️ Ochiq menyu turganda gapirsangiz, u yopiladi va ovozli buyruq bajariladi.",
    "vg_quiet": "🌙 Ovoz bilan kiritilgan bitta kirim, chiqim yoki xarajat Bossga 20:00 dagi hisobotda boradi. "
                "Darhol kerak bo'lsa — kartada «{send_now}». «Bossga yuborma» desangiz — umuman bormaydi, "
                "hisobotga ham qo'shilmaydi. Bir nechta chiqim birdan saqlansa, xabar darhol boradi.",
    "vg_pick": "👇 Bo'limni tanlang:",
    "vg_back_cats": "⬅️ Kategoriyalar",
    "vg_when": "🕐 Qachon aytiladi",
    "vg_sample": "🎙 Namuna",
    "vg_then": "➡️ Nima bo'ladi",
    # ---------------- bo'limlar ----------------
    "vg_cat_in": "➕ Kirim & Qarz",
    "vg_cat_out": "➖ Chiqim",
    "vg_cat_stock": "📦 Ombor & Qoldiq",
    "vg_cat_products": "🏷 Mahsulotlar",
    "vg_cat_food": "🥗 Xarajatlar",
    "vg_cat_debt": "🏪 Do'konlar & Qarz",
    "vg_cat_rep": "📊 Hisobotlar",
    "vg_cat_att": "📝 Yo'qlama & Ishchilar",
    "vg_cat_edit": "✏️ Tahrirlash / O'chirish",
    "vg_cat_ops": "⚙️ Til & Boshqaruv",
    # ---------------- bo'lim ostidagi eslatmalar ----------------
    "vg_tip_in": "💡 Boshqa kun bo'lsa sanasini ham ayting: «20-dekabrda 10 ta petlya keldi». Kelajak sana yozilmaydi.",
    "vg_tip_out": "💡 Omborda borligidan ko'p chiqim qilib bo'lmaydi.",
    "vg_tip_stock": "💡 Ro'yxat 10 tadan uzun bo'lsa sahifalab chiqadi, ostida PDF va CSV tugmalari bor.",
    "vg_tip_stock_master": "💡 Narxlar sizga ko'rsatilmaydi.",
    "vg_tip_food": "💡 Summa aytganingizdek yoziladi: «450» — 450 so'm, bot qayta so'ramaydi. Ming so'm bo'lsa "
                   "«450 ming» deng.",
    "vg_tip_debt": "💡 «Shuning ...» deyishdan oldin do'kon qarzini so'rang: bot suhbatni 10 daqiqa eslaydi.",
    "vg_tip_att_btn": "💡 Bugungi yo'qlamani ko'rish uchun «{att_btn}» tugmasini bosing.",
    "vg_tip_edit": "💡 Google Sheets ichida qo'lda o'chirilgan yoki o'zgartirilgan qatorni bot o'zi solishtirib oladi.",
    # ---------------- 📥 kirim ----------------
    "vc_in": "➕ Kirim§Omborga mol kelganda.§«Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»§Karta chiqadi. "
             "Nom noaniq bo'lsa «Shuni nazarda tutdingizmi?», yangi mol bo'lsa «{new_product}» chiqadi → do'kon "
             "aytilmagan bo'lsa do'kon tugmalari → «{credit}» yoki «{paid}» → saqlanadi va qoldiq oshadi → 30 "
             "soniya «{undo}». Narx aytilmasa oxirgi narx olinadi. Kartadagi summani tekshiring.",
    "vc_in_credit": "💳 Qarzga kirim§Mol puli hali berilmagan bo'lsa.§«Mobaksdan 20 ta petlya keldi, 500 ming»§Kartada "
                    "«{credit}» → «Qarz kimga yoziladi?» → Асил yoki «{new_debtor}» → shu zahoti saqlanadi: kirim va "
                    "do'kon qarzi.",
    "vc_in_paid": "✅ To'langan kirim§Mol puli berilgan bo'lsa.§«10 ta samorez keldi, 80 ming»§Do'konni tanlaysiz → «{paid}» → "
                  "«{karta}» yoki «{naqd}» → «Pulni kim berdi?»: З-З-М, Асил yoki «{new_payer}» → faqat kirim yoziladi, "
                  "qarz yozilmaydi.",
    "vc_in_new_store": "➕ Yangi do'kon§Do'kon ro'yxatda yo'q bo'lsa.§«Anvar Dekordan 5 ta petlya keldi, 100 ming»§"
                       "Nomini aytsangiz, kartada o'sha nom turadi → to'lov turini tanlaysiz. Do'konni aytmasangiz, "
                       "tugmalar ichidan «{new_store}» ni bosib nomini yozasiz.",
    "vc_in_many": "📦 Bir nechta mol kirimi§Birdan 2 va undan ko'p xil mol kelganda.§«20 ta petlya garbati va 5 ta "
                  "kromka keldi»§BITTA karta → noaniq qatorni tugma bilan tanlaysiz → do'kon → «{credit}» yoki "
                  "«{paid}» → oxirgi tanlovdan keyin hammasi saqlanadi → bitta chek va «{undo}».",
    "vc_credit": "🧾 Faqat qarz yozish§Do'konda summa bilan qarzga olganingizda.§«Mobaksdan 2 million qarzga»§Karta → "
                 "«{credit}» → qarz kimga yozilishini tanlaysiz → do'kon qarziga yoziladi.",
    "vc_mark_cash": "💵 Naqd edi§Kirim qarzga yozilib qolgan, aslida puli berilgan bo'lsa.§«Mobaks petlyasi naqdga "
                    "olingan»§Ochiq kartada qarz olib tashlanadi. Yozib bo'lingan bo'lsa kirim qoladi, qarz yozuvi "
                    "o'chadi (tasdiqlash bilan).",
    "vc_change_store": "🏪 Do'konni tuzatish§Kartada do'kon noto'g'ri chiqsa.§«Yo'q, Mobaksga o'zgartir»§Ochiq "
                       "kartada faqat do'kon almashadi (yoki «{change_store}» tugmasi); mol, soni va narxi qoladi.",
    "vc_out": "➖ Chiqim§Ustaga material berganda.§«Dilmurod akaga 5 ta petlya berdim»§Karta → «{ok}» → chiqim "
              "yoziladi, qoldiq kamayadi → 30 soniya «{undo}».",
    "vc_out_many": "📦 Bir nechta mol chiqimi§Bir ustaga birdan bir necha xil mol berganda.§«Dilmurod akaga 8 ta "
                   "petlya garbati, 8 ta petlya pryamoy, 2 ta petlya polugarbatiy berdim»§BITTA karta → faqat noaniq "
                   "molning hamma turlari tugma bo'ladi (usta aytilmasa ustani ham tanlaysiz) → «{save_all}» → bitta "
                   "chek va «{undo}».",
    "vc_m_take": "➖ Mol olish§Ombordan mol olganingizda.§«2 ta petlya oldim»§Karta → «{ok}» → o'z nomingizga chiqim "
                 "yoziladi → 30 soniya «{undo}».",
    "vc_m_many": "📦 Bir nechta mol olish§Birdan bir necha xil mol olganingizda.§«8 ta petlya garbati va 2 ta kromka "
                 "oldim»§BITTA karta → noaniq molni tugma bilan tanlaysiz → «{save_all}» → bitta chek va «{undo}».",
    # ---------------- 📦 ombor ----------------
    "vc_find": "🔎 Qoldiq§Omborda nechta qolganini bilmoqchi bo'lsangiz.§«Petlya qoldig'i qancha?»§Qoldiq darhol "
               "javob bo'lib keladi. Hech narsa yozilmaydi.",
    "vc_low": "⚠️ Tanqis mahsulotlar§Nima tugayotganini bilmoqchi bo'lsangiz.§«Tanqis mahsulotlar»§Minimal "
              "qoldiqqa yetib qolgan mollar ro'yxati keladi.",
    "vc_low_pdf": "📄 Tanqislar PDF§Ro'yxatni birovga yuborish kerak bo'lsa.§«Tanqislarni PDF qilib ber»§PDF fayl "
                  "darhol keladi, uni Bossga yoki do'konga uzatasiz.",
    "vc_all_pdf": "📄 Hamma qoldiqlar PDF§Butun ombor ro'yxati kerak bo'lsa.§«Hamma qoldiqlarni PDF qilib ber»§PDF "
                  "fayl darhol keladi.",
    "vc_cat_list": "🗂 Bo'lim bo'yicha§Bir turdagi mollarni ko'rmoqchi bo'lsangiz.§«Furnitura bo'limida nima bor?»§"
                   "Shu kategoriyadagi mollar va qoldiqlari keladi.",
    "vc_value": "💰 Ombor qiymati§Ombordagi mol qancha pulligini bilmoqchi bo'lsangiz.§«Ombordagi tovar qiymati "
                "qancha?»§Jami summa va kategoriyalar bo'yicha javob.",
    "vc_unpriced": "🏷 Narxsiz kirimlar§Narxi yozilmagan kirimlarni topish.§«Narxi yo'q kirimlar»§Sana, mol va "
                   "do'kon bilan ro'yxat keladi.",
    "vc_moves": "🔄 Nima keldi, nima ketdi§Bir davrdagi harakatni bilish.§«Shu hafta nima keldi, nima ketdi?»§Soni, "
                "summasi va eng ko'p yurgan mollar.",
    "vc_my_out": "👷 Usta nima oldi§Ustaga berilgan mollarni bilish.§«Shavkat usta nima oldi?»§Oxirgi chiqimlar "
                 "sanasi bilan keladi.",
    "vc_new_log": "🆕 Yangi qo'shilganlar§Yaqinda qaysi mol qo'shilganini bilish.§«Shu oy qaysi yangi mahsulotlar "
                  "qo'shildi?»§Kim, qachon qo'shgani bilan ro'yxat.",
    # ---------------- 🏷 mahsulotlar ----------------
    "vc_new_product": "➕ Yangi mahsulot§Omborda yo'q yangi mol paydo bo'lsa.§«Yangi mahsulot: gazlift 100, dona, "
                      "minimal 20»§Karta → «{ok}» → katalogga qo'shiladi.",
    "vc_rename": "✏️ Nomni o'zgartirish§Mol nomi noto'g'ri yozilgan bo'lsa.§«Gazlift 100 nomini gazlift 120 ga "
                 "o'zgartir»§Karta → «{ok}» → tanlangan tilingizdagi nom o'zgaradi.",
    "vc_details": "⚙️ Birlik, kategoriya, minimum§Mol ma'lumotini to'g'rilash.§«Petlya minimal qoldig'i 20»§Karta → "
                  "«{ok}» → yangilanadi.",
    "vc_price": "💵 Narx qo'yish§Narxsiz kirimga narx berish.§«Petlya narxi 5000»§Karta → «{ok}» → narx yoziladi, "
                "jami summa hisoblanadi.",
    "vc_adjust": "⚖️ Qoldiqni to'g'rilash§Sanaganda son boshqacha chiqsa.§«Petlya qoldig'ini 50 qil»§Karta (eski va "
                 "yangi son) → «{ok}» → 30 soniya «{undo}».",
    "vc_del_product": "🗑 Mahsulotni o'chirish§Mol endi kerak bo'lmasa.§«Gazlift 100 mahsulotini o'chir»§Karta → "
                      "«{ok}» → katalogdan o'chadi.",
    "vc_category": "🏷 Yangi kategoriya§Yangi bo'lim kerak bo'lsa.§«Yangi kategoriya: Bo'yoqlar»§Karta → «{ok}» → "
                   "menyu va hisobotlarda ko'rinadi.",
    "vc_category_edit": "🏷 Kategoriyani o'zgartirish§Bo'lim nomini almashtirish yoki o'chirish.§«Bo'yoqlar "
                        "kategoriyasini Lok bo'yoq deb o'zgartir»§Karta → «{ok}». Ichida mol bor bo'lim o'chmaydi.",
    "vc_directory": "📒 Usta va birliklar§Yangi usta yoki o'lchov birligi kerak bo'lsa.§«Yangi usta Karim qo'sh»§"
                    "Karta → «{ok}» → ro'yxatga yoziladi.",
    # ---------------- 🥗 xarajatlar ----------------
    "vc_food": "🥗 Oziq-ovqat§Tushlik, non yoki bozorlik qilinganda.§«Bugun oziq-ovqat 150 ming»§Karta → «{ok}» → "
               "kun xarajatiga qo'shiladi va oziq-ovqat qarziga yoziladi → 30 soniya «{undo}».",
    "vc_food_list": "📋 Oziq-ovqat yozuvlari§Bugun nimalar yozilganini ko'rish.§«Bugungi oziq-ovqat xaridlari»§Har "
                    "bir xarid vaqti va summasi bilan keladi.",
    "vc_food_change": "✏️ Oziq-ovqatni tuzatish§Summa xato yozilgan bo'lsa.§«150 minglik oziq-ovqatni 120 ming qil»§"
                      "Karta → «{ok}» → xarajat, qarz va balans birga yangilanadi.",
    "vc_food_send": "📤 Bossga yuborish§Kunlik ovqat xarajatini yuborish.§«Oziq-ovqatni bossga yubor»§Karta → «{ok}» "
                    "→ Bossga ketadi (kuniga bir marta).",
    "vc_other": "🧾 Boshqa xarajat§Benzin, svet, ta'mir kabi pul ketganda.§«Benzinga 150 ming»§Karta (turi o'zi "
                "aniqlanadi) → «{ok}» → boshqa xarajatlarga yoziladi → 30 soniya «{undo}».",
    "vc_food_period": "📅 Oziq-ovqat jami§Hafta yoki oydagi ovqat pulini bilish.§«Shu oy oziq-ovqat qancha?»§Jami "
                      "va kunlar bo'yicha javob.",
    "vc_other_period": "📅 Boshqa xarajatlar jami§Hafta yoki oydagi xarajatni bilish.§«Shu oy boshqa xarajatlar "
                       "qancha?»§Jami va turlari bo'yicha javob.",
    # ---------------- 📊 hisobotlar ----------------
    "vc_report": "📊 Umumiy hisobot§Istalgan davr yakuni kerak bo'lsa.§«Dekabr oyi hisoboti»§Kirim, chiqim, xarajat, "
                 "qarz va qoldiq chiqadi. Ostida Jonli Dashboard tugmasi bo'ladi.",
    "vc_pay_naqd": "💵 Naqdga olinganlar§Davr bo'yicha naqd xaridlarni ko'rish.§«1-dekabrdan 28-dekabrgacha naqdga "
                   "olinganlarni ko'rsat»§Jamlanma karta (filtr tugmalari bilan) → «{pdf}» → Bossga uzatasiz.",
    "vc_pay_karta": "💳 Karta to'lovlari§Karta bilan to'langanlarni ko'rish.§«Bu oydagi karta to'lovlari»§Jamlanma "
                    "karta → «{pdf}».",
    "vc_pay_qarz": "📌 Qarzga yozilganlar§Kimning nomiga qancha qarz yozilganini ko'rish.§«Asilga yozilgan qarzlar»§"
                   "Jamlanma karta → «{pdf}».",
    "vc_pay_actor": "👤 Odam bo'yicha§Bir kishi pul bergan xaridlarni ko'rish.§«ZZM naqdga olgan narsalar»§Jamlanma "
                    "karta → «{pdf}».",
    "vc_compare": "📅 Yillarni solishtirish§Bu yil o'tgan yildan yaxshimi, bilmoqchi bo'lsangiz.§«O'tgan yilga "
                  "nisbatan qanday?»§Ikki yil raqamlari yonma-yon keladi.",
    "vc_advice": "💡 Maslahat§Nimaga e'tibor berish kerakligini so'rash.§«Biznes bo'yicha maslahat ber»§Tanqislar, "
                 "qarz va katta xarajatlar bo'yicha qisqa tavsiyalar.",
    "vc_audit": "🕵️ Kim kiritdi§Yozuvni kim kiritganini bilish.§«Petlya chiqimini kim yozgan?»§Ism, vaqt va amal "
                "ko'rsatiladi.",
    "vc_audit_user": "🧾 Xodim nima kiritdi§Bir xodimning yozuvlarini ko'rish.§«Ulug'bek nimalar kiritgan?»§Oxirgi "
                     "yozuvlari ro'yxati keladi.",
    "vc_dash": "📊 Jonli Dashboard§Grafiklarni ko'rmoqchi bo'lsangiz.§«Dashboardni och»§Tugma keladi — bosasiz va "
               "grafiklar ochiladi.",
    # ---------------- 🏪 do'konlar ----------------
    "vc_debts": "💰 Barcha qarzlar§Hamma do'konga qancha qarzligimizni bilish.§«Do'konlarga qancha qarzimiz bor?»§"
                "Har bir do'kon bo'yicha olingan, to'langan va qolgan summa. Hech narsa yozilmaydi.",
    "vc_debt_store": "🏪 Bitta do'kon qarzi§Bir do'konning qarzini bilish.§«Furnimaks qarzi qancha?»§Qolgan qarz va "
                     "operatsiyalar tarixi keladi.",
    "vc_statement": "📄 Hisob varaqasi PDF§Do'kon bilan hisob-kitob qilishdan oldin.§«Akfa hisobini PDF qilib ber»§"
                    "Oxirgi yopilgandan keyingi xarid va to'lovlar PDF bo'lib keladi.",
    "vc_pay": "✅ Qarz to'lash§Do'konga pulning bir qismini berganda.§«Mobaksga 500 ming to'landi»§Karta → «{ok}» → "
              "qarz kamayadi → 30 soniya «{undo}».",
    "vc_pay_this": "☝️ Shuning qarzini yopish§Hozirgina qarzini so'ragan do'konga to'laganda.§«Shuning 500 mingini "
                   "yop»§Bot oxirgi aytilgan do'konni tushunadi → karta → «{ok}».",
    "vc_close_all": "🔒 To'liq yopish§Butun qarz berilganda.§«Mobaks yopildi»§Karta → «{ok}» → qarz 0 bo'ladi.",
    "vc_close_month": "📅 Bir oyni yopish§Faqat bitta oy uchun to'langanda.§«Akfaning noyabr oyi qarzini yop»§Karta → "
                      "«{ok}» → faqat shu oy yopiladi.",
    "vc_close_except": "➖ Bir oydan boshqasini yopish§Bitta oy qolib, boshqalari to'langanda.§«Akfaning dekabrdan "
                       "tashqari hamma qarzini yop»§Karta → «{ok}» → aytilgan oy qoladi, qolganlari yopiladi.",
    "vc_settle_all": "🔐 Hamma do'konni yopish§Barcha qarzlar to'langanda.§«Hamma do'konlar qarzini yop»§Karta (har "
                     "do'kon summasi bilan) → «{ok}».",
    "vc_month_report": "📑 Oylik qarz PDF§Oy yakunida.§«Noyabr oyi qarz hisobotini Bossga yubor»§Karta → «{ok}» → "
                       "PDF Bossga ketadi.",
    "vc_store_add": "➕ Do'kon qo'shish§Yangi do'kon bilan ishlay boshlaganda.§«Yangi do'kon Anvar Dekor qo'sh»§Karta "
                    "→ «{ok}» → ro'yxatga qo'shiladi (qarzi 0).",
    "vc_store_rename": "✏️ Do'kon nomini o'zgartirish§Do'kon nomi xato yozilgan bo'lsa.§«Mobaks nomini Mobax deb "
                       "o'zgartir»§Karta → «{ok}» → hamma varaqlarda o'zgaradi.",
    "vc_store_del": "🗑 Do'konni o'chirish§Do'kon endi kerak bo'lmasa.§«Anvar Dekor do'konini o'chir»§Karta (qarzi "
                    "bo'lsa ogohlantiradi) → «{ok}».",
    # ---------------- ✏️ tahrirlash ----------------
    "vc_edit_entry": "✏️ Yozuvni o'zgartirish§Miqdor, narx yoki sana xato bo'lsa.§«Kecha qilingan chiqimni "
                     "o'zgartir: petlya 5 emas, 8 ta»§Bot yozuvni topadi → karta (eski va yangi) → «{ok}» → botda va "
                     "Google Sheets'da birga yangilanadi.",
    "vc_del_entry": "🗑 Yozuvni o'chirish§Xato kiritilgan kirim yoki chiqim.§«Bugungi Kupe mexanizm kirimini o'chir»§"
                    "Avval bugungi yozuv topiladi; bir nechta bo'lsa tugmadan tanlaysiz → «{ok}» → qoldiq qayta "
                    "hisoblanadi, bog'langan do'kon qarzi ham qaytariladi.",
    "vc_debt_edit": "✏️ Qarz yozuvini o'zgartirish§Do'kon qarzida summa xato bo'lsa.§«Akfaga yozilgan 3 mln 200 "
                    "mingni 2 mln 800 mingga o'zgartir»§Yozuv topiladi → karta → «{ok}».",
    "vc_debt_del": "🗑 Qarz yozuvini o'chirish§Do'kon qarzi ikki marta yoki xato yozilgan bo'lsa.§«Akfaning 500 "
                   "minglik yozuvini o'chir»§Karta → «{ok}» → qarz qayta hisoblanadi.",
    # ---------------- 📝 yo'qlama ----------------
    "vc_att_all": "📋 Hammaning yo'qlamasi§Ertalab davomat qilganda.§«Bugun hamma keldi, faqat Sardor kelmadi»§"
                  "Ro'yxat 🟢 va 🔴 bilan chiqadi → «{ok}» → yo'qlama jadvaliga yoziladi.",
    "vc_att": "📝 Bitta ishchi§Bir kishining belgisini qo'yish yoki tuzatish.§«Behruz 21-dekabrda keldi»§Karta → "
              "«{ok}» → 30 soniya «{undo}».",
    "vc_att_view": "👀 Yo'qlamani ko'rish§Kim kelganini bilmoqchi bo'lsangiz.§«Bugungi yo'qlamani ko'rsat»§Ishchilar "
                   "bo'yicha kelgan va kelmaganlar keladi.",
    "vc_hol": "🌴 Dam kunlari§Bayram yoki ishlamaydigan kun.§«28-dekabrdan 31-dekabrgacha dam»§Karta → «{ok}» → "
              "kunlar qizil bo'ladi, ushlanma yozilmaydi.",
    "vc_worker_add": "➕ Yangi ishchi§Yangi odam ishga kelganda.§«Yangi ishchi Behruz, oyligi 2 mln»§Karta → «{ok}» → "
                     "joriy oy jadvaliga qo'shiladi.",
    "vc_worker_del": "➖ Ishchini chiqarish§Ishchi ketganda.§«Sardorni ro'yxatdan o'chir»§Karta → «{ok}» → joriy oy "
                     "ro'yxatidan chiqadi, eski oylar o'zgarmaydi.",
    "vc_sal_set": "✏️ Oylik maoshni o'zgartirish§Oylik o'zgarganda.§«Behruz oyligini 2 500 000 qil»§Karta → «{ok}» → "
                  "joriy oy maoshi o'zgaradi.",
    "vc_payroll": "💵 Maosh hisobi§Kimga qancha berilishini bilish.§«Shu oy maosh hisobi»§Oylik, ushlanma va "
                  "to'lanadigan summa keladi.",
    # ---------------- ⚙️ boshqaruv ----------------
    "vc_lang": "🌐 Tilni o'zgartirish§Bot boshqa tilda gapirishini xohlasangiz.§«Tilni rus tiliga o'zgartir», "
               "«Кириллга ўт», «Lotinga o't»§Til darhol almashadi.",
    "vc_guide": "🎤 Shu qo'llanma§Nima deyishni unutsangiz.§«Nima deya olaman?»§Shu oyna ochiladi.",
    "vc_users": "👥 Foydalanuvchi va rol§Yangi xodim ruxsat so'raganda yoki roli o'zgarganda.§«Alisherni sklad "
                "nazoratchisi qilib tasdiqla»§Karta → «{ok}».",
    "vc_year": "📅 Yangi yilga o'tish§Yil almashganda (odatda 1-yanvarda o'zi bajariladi).§«Yangi yilga o'tkaz»§"
               "Karta → «{ok}» → eski varaqlar arxivlanadi, qoldig'i va narxi bor mollar yangi yilga o'tadi.",
    "vc_sync": "🔄 Qarzlarni solishtirish§Bot va jadvaldagi qarz farq qilsa.§«Qarzlarni sinxronla»§Nima o'zgarishi "
               "kartada ko'rsatiladi → «{ok}».",
}

VOICE_RU = {
    "vg_title": "🎤 <b>Голосовые команды</b>",
    "vg_role_admin": "👤 <b>Админ</b>: склад, долги магазинам, расходы, посещаемость, отчёты и пользователи.",
    "vg_role_boss": "📈 <b>Босс</b>: отчёты, долги магазинам, склад, расходы и рабочие.",
    "vg_role_storekeeper": "📦 <b>Кладовщик</b>: приход, расход, склад, расходы, посещаемость и отчёт по оплатам.",
    "vg_role_master": "🧰 <b>Мастер</b>: взять товар со склада и узнать остаток.",
    "vg_how": "🎙 Зажмите микрофон и говорите или напишите. Пересланное голосовое и аудиофайл тоже подходят.\n"
              "✅ Голос сам ничего не записывает: кнопку на карточке нажимаете вы.\n"
              "↩️ Если открыто меню, а вы говорите — меню закроется и выполнится голосовая команда.",
    "vg_quiet": "🌙 Один приход, расход товара или трата, внесённые голосом, попадают боссу в отчёт в 20:00. "
                "Нужно сразу — на карточке «{send_now}». Скажете «боссу не отправляй» — не попадёт вообще, даже в "
                "отчёт. Если сохранить расход нескольких товаров сразу, сообщение уходит немедленно.",
    "vg_pick": "👇 Выберите раздел:",
    "vg_back_cats": "⬅️ Разделы",
    "vg_when": "🕐 Когда говорить",
    "vg_sample": "🎙 Пример",
    "vg_then": "➡️ Что будет",
    "vg_cat_in": "➕ Приход и долг",
    "vg_cat_out": "➖ Расход",
    "vg_cat_stock": "📦 Склад и остатки",
    "vg_cat_products": "🏷 Товары",
    "vg_cat_food": "🥗 Расходы денег",
    "vg_cat_debt": "🏪 Магазины и долги",
    "vg_cat_rep": "📊 Отчёты",
    "vg_cat_att": "📝 Посещаемость и рабочие",
    "vg_cat_edit": "✏️ Изменить / Удалить",
    "vg_cat_ops": "⚙️ Язык и управление",
    "vg_tip_in": "💡 Если не сегодня, назовите дату: «20 декабря пришло 10 петель». Будущая дата не записывается.",
    "vg_tip_out": "💡 Больше, чем есть на складе, списать нельзя.",
    "vg_tip_stock": "💡 Список длиннее 10 позиций выходит по страницам, внизу кнопки PDF и CSV.",
    "vg_tip_stock_master": "💡 Цены вам не показываются.",
    "vg_tip_food": "💡 Сумма пишется как сказана: «450» — это 450 сум, бот не переспрашивает. Если тысячи — "
                   "говорите «450 тысяч».",
    "vg_tip_debt": "💡 Перед «этого магазина ...» сначала спросите его долг: бот помнит разговор 10 минут.",
    "vg_tip_att_btn": "💡 Чтобы посмотреть сегодняшнюю посещаемость, нажмите кнопку «{att_btn}».",
    "vg_tip_edit": "💡 Строку, удалённую или исправленную вручную в Google Sheets, бот сверяет сам.",
    "vc_in": "➕ Приход§Когда на склад привезли товар.§«С Жомий базара пришло 2 кромки 1.19, 490 тысяч»§Выйдет "
             "карточка. Если название неясно — «Вы это имели в виду?», новый товар — «{new_product}» → если магазин "
             "не назван, кнопки магазинов → «{credit}» или «{paid}» → сохраняется, остаток растёт → 30 секунд "
             "«{undo}». Без цены берётся последняя цена. Проверьте сумму на карточке.",
    "vc_in_credit": "💳 Приход в долг§Когда деньги за товар ещё не отданы.§«Из Мобакса пришло 20 петель, 500 "
                    "тысяч»§На карточке «{credit}» → «На кого записать долг?» → Асил или «{new_debtor}» → сразу "
                    "сохраняется: приход и долг магазину.",
    "vc_in_paid": "✅ Оплаченный приход§Когда деньги за товар уже отданы.§«Пришло 10 саморезов, 80 тысяч»§Выбираете "
                  "магазин → «{paid}» → «{karta}» или «{naqd}» → «Кто отдал деньги?»: З-З-М, Асил или «{new_payer}» → "
                  "пишется только приход, без долга.",
    "vc_in_new_store": "➕ Новый магазин§Когда магазина нет в списке.§«Из Анвар Декор пришло 5 петель, 100 тысяч»§"
                       "Если назвать магазин, он сразу будет на карточке → выбираете оплату. Если не назвать, среди "
                       "кнопок нажмите «{new_store}» и напишите название.",
    "vc_in_many": "📦 Приход нескольких товаров§Когда сразу привезли 2 и больше видов.§«Пришло 20 петель горбатых и "
                  "5 кромок»§ОДНА карточка → неясную строку выбираете кнопкой → магазин → «{credit}» или «{paid}» → "
                  "после последнего выбора сохраняется всё → один чек и «{undo}».",
    "vc_credit": "🧾 Записать только долг§Когда взяли в долг в магазине на сумму.§«Из Мобакса 2 миллиона в долг»§"
                 "Карточка → «{credit}» → выбираете, на кого долг → пишется в долг магазину.",
    "vc_mark_cash": "💵 Это были наличные§Приход записан в долг, а деньги на самом деле отданы.§«Петли из Мобакса "
                    "оплачены наличными»§На открытой карточке долг убирается. Если уже записано — приход остаётся, "
                    "запись долга удаляется (с подтверждением).",
    "vc_change_store": "🏪 Исправить магазин§Когда на карточке не тот магазин.§«Нет, замени на Мобакс»§На открытой "
                       "карточке меняется только магазин (или кнопка «{change_store}»); товар, количество и цена "
                       "остаются.",
    "vc_out": "➖ Расход§Когда выдали материал мастеру.§«Дал Дилмурод ака 5 петель»§Карточка → «{ok}» → расход "
              "записан, остаток уменьшается → 30 секунд «{undo}».",
    "vc_out_many": "📦 Расход нескольких товаров§Когда одному мастеру выдали несколько видов сразу.§«Дал Дилмурод "
                   "ака 8 петель горбатых, 8 прямых, 2 полугорбатых»§ОДНА карточка → только по неясному товару "
                   "кнопки со всеми видами (мастер не назван — выберете) → «{save_all}» → один чек и «{undo}».",
    "vc_m_take": "➖ Взять товар§Когда берёте товар со склада.§«Взял 2 петли»§Карточка → «{ok}» → расход пишется на "
                 "ваше имя → 30 секунд «{undo}».",
    "vc_m_many": "📦 Взять несколько товаров§Когда берёте сразу несколько видов.§«Взял 8 петель горбатых и 2 "
                 "кромки»§ОДНА карточка → неясный товар выбираете кнопкой → «{save_all}» → один чек и «{undo}».",
    "vc_find": "🔎 Остаток§Когда хотите узнать, сколько осталось.§«Сколько осталось петель?»§Остаток приходит "
               "ответом. Ничего не записывается.",
    "vc_low": "⚠️ Дефицит§Когда хотите узнать, что заканчивается.§«Дефицит»§Придёт список товаров, дошедших до "
              "минимума.",
    "vc_low_pdf": "📄 Дефицит в PDF§Когда список нужно кому-то отправить.§«Пришли дефицит в PDF»§PDF приходит сразу, "
                  "перешлите его боссу или в магазин.",
    "vc_all_pdf": "📄 Все остатки в PDF§Когда нужен весь склад.§«Пришли все остатки в PDF»§PDF приходит сразу.",
    "vc_cat_list": "🗂 По разделу§Когда хотите видеть товары одного вида.§«Что есть в разделе Фурнитура?»§Придут "
                   "товары этой категории и остатки.",
    "vc_value": "💰 Стоимость склада§Когда хотите знать, на сколько товара на складе.§«Какая стоимость товара на "
                "складе?»§Общая сумма и по категориям.",
    "vc_unpriced": "🏷 Приходы без цены§Найти приходы, где цена не записана.§«Приходы без цены»§Список с датой, "
                   "товаром и магазином.",
    "vc_moves": "🔄 Что пришло и ушло§Узнать движение за период.§«Что пришло и ушло на этой неделе?»§Количество, "
                "сумма и самые ходовые товары.",
    "vc_my_out": "👷 Что взял мастер§Узнать, что выдано мастеру.§«Что взял мастер Шавкат?»§Последние расходы с "
                 "датами.",
    "vc_new_log": "🆕 Новые товары§Узнать, что недавно добавили.§«Какие новые товары добавили в этом месяце?»§"
                  "Список: кто и когда добавил.",
    "vc_new_product": "➕ Новый товар§Когда появился товар, которого нет на складе.§«Новый товар: газлифт 100, "
                      "штуки, минимум 20»§Карточка → «{ok}» → добавляется в каталог.",
    "vc_rename": "✏️ Переименовать§Когда название записано неверно.§«Переименуй газлифт 100 в газлифт 120»§Карточка "
                 "→ «{ok}» → меняется название на вашем языке.",
    "vc_details": "⚙️ Единица, категория, минимум§Исправить данные товара.§«Минимальный остаток петель 20»§Карточка "
                  "→ «{ok}» → обновляется.",
    "vc_price": "💵 Поставить цену§Дать цену приходу без цены.§«Цена петель 5000»§Карточка → «{ok}» → цена "
                "записана, сумма посчитана.",
    "vc_adjust": "⚖️ Исправить остаток§Когда при пересчёте вышло другое число.§«Сделай остаток петель 50»§Карточка "
                 "(было и станет) → «{ok}» → 30 секунд «{undo}».",
    "vc_del_product": "🗑 Удалить товар§Когда товар больше не нужен.§«Удали товар газлифт 100»§Карточка → «{ok}» → "
                      "удаляется из каталога.",
    "vc_category": "🏷 Новая категория§Когда нужен новый раздел.§«Новая категория: Краски»§Карточка → «{ok}» → видна "
                   "в меню и отчётах.",
    "vc_category_edit": "🏷 Изменить категорию§Переименовать или удалить раздел.§«Переименуй категорию Краски в "
                        "Лаки и краски»§Карточка → «{ok}». Раздел с товарами не удаляется.",
    "vc_directory": "📒 Мастера и единицы§Нужен новый мастер или единица измерения.§«Добавь мастера Карим»§Карточка "
                    "→ «{ok}» → записывается в справочник.",
    "vc_food": "🥗 Питание§Когда купили обед, хлеб или продукты.§«Сегодня питание 150 тысяч»§Карточка → «{ok}» → "
               "добавляется к расходу дня и в долг за питание → 30 секунд «{undo}».",
    "vc_food_list": "📋 Записи о питании§Посмотреть, что записано сегодня.§«Покупки питания за сегодня»§Каждая "
                    "покупка со временем и суммой.",
    "vc_food_change": "✏️ Исправить питание§Когда сумма записана неверно.§«Питание 150 тысяч сделай 120 тысяч»§"
                      "Карточка → «{ok}» → расход, долг и баланс обновляются вместе.",
    "vc_food_send": "📤 Отправить боссу§Отправить расход на питание за день.§«Отправь питание боссу»§Карточка → "
                    "«{ok}» → уходит боссу (раз в день).",
    "vc_other": "🧾 Прочий расход§Когда потратили на бензин, свет, ремонт.§«Бензин 150 тысяч»§Карточка (вид "
                "определяется сам) → «{ok}» → пишется в прочие расходы → 30 секунд «{undo}».",
    "vc_food_period": "📅 Питание всего§Узнать расход на питание за неделю или месяц.§«Сколько на питание в этом "
                      "месяце?»§Всего и по дням.",
    "vc_other_period": "📅 Прочие расходы всего§Узнать расход за неделю или месяц.§«Сколько прочих расходов в этом "
                       "месяце?»§Всего и по видам.",
    "vc_report": "📊 Общий отчёт§Нужен итог за любой период.§«Отчёт за декабрь»§Приход, расход, затраты, долг и "
                 "остаток. Внизу кнопка живого дашборда.",
    "vc_pay_naqd": "💵 Куплено за наличные§Посмотреть покупки за наличные за период.§«Покажи купленное за наличные "
                   "с 1 по 28 декабря»§Сводная карточка с фильтрами → «{pdf}» → перешлите боссу.",
    "vc_pay_karta": "💳 Оплаты картой§Посмотреть, что оплачено картой.§«Оплаты картой за этот месяц»§Сводная "
                    "карточка → «{pdf}».",
    "vc_pay_qarz": "📌 Записано в долг§Посмотреть, сколько долга на чьё имя.§«Долги, записанные на Асила»§Сводная "
                   "карточка → «{pdf}».",
    "vc_pay_actor": "👤 По человеку§Посмотреть покупки, за которые платил один человек.§«Что купил за наличные "
                    "ЗЗМ»§Сводная карточка → «{pdf}».",
    "vc_compare": "📅 Сравнить годы§Хотите знать, лучше ли этот год прошлого.§«Как по сравнению с прошлым годом?»§"
                  "Цифры двух лет рядом.",
    "vc_advice": "💡 Совет§Спросить, на что обратить внимание.§«Дай совет по бизнесу»§Короткие советы по дефициту, "
                 "долгам и крупным расходам.",
    "vc_audit": "🕵️ Кто внёс§Узнать, кто сделал запись.§«Кто записал расход петель?»§Имя, время и действие.",
    "vc_audit_user": "🧾 Что внёс сотрудник§Посмотреть записи одного сотрудника.§«Что внёс Улугбек?»§Список "
                     "последних записей.",
    "vc_dash": "📊 Живой дашборд§Хотите видеть графики.§«Открой дашборд»§Придёт кнопка — нажмите, откроются графики.",
    "vc_debts": "💰 Все долги§Узнать, сколько должны всем магазинам.§«Сколько мы должны магазинам?»§По каждому "
                "магазину: куплено, оплачено, остаток. Ничего не записывается.",
    "vc_debt_store": "🏪 Долг одного магазина§Узнать долг одному магазину.§«Какой долг Фурнимаксу?»§Остаток долга и "
                     "история операций.",
    "vc_statement": "📄 Выписка в PDF§Перед расчётом с магазином.§«Пришли выписку Akfa в PDF»§Покупки и оплаты после "
                    "последнего закрытия придут в PDF.",
    "vc_pay": "✅ Оплатить долг§Когда отдали магазину часть денег.§«Мобаксу оплатили 500 тысяч»§Карточка → «{ok}» → "
              "долг уменьшается → 30 секунд «{undo}».",
    "vc_pay_this": "☝️ Закрыть долг этого магазина§Когда платите магазину, долг которого только что спросили.§"
                   "«Из его долга закрой 500 тысяч»§Бот понимает последний названный магазин → карточка → «{ok}».",
    "vc_close_all": "🔒 Закрыть полностью§Когда отдали весь долг.§«Мобакс закрыт»§Карточка → «{ok}» → долг 0.",
    "vc_close_month": "📅 Закрыть один месяц§Когда оплатили только один месяц.§«Закрой долг Akfa за ноябрь»§Карточка "
                      "→ «{ok}» → закрывается только этот месяц.",
    "vc_close_except": "➖ Закрыть кроме одного месяца§Когда один месяц остаётся, а остальное оплачено.§«Закрой весь "
                       "долг Akfa, кроме декабря»§Карточка → «{ok}» → названный месяц остаётся.",
    "vc_settle_all": "🔐 Закрыть все магазины§Когда оплатили все долги.§«Закрой долги всем магазинам»§Карточка "
                     "(сумма по каждому) → «{ok}».",
    "vc_month_report": "📑 Долги за месяц в PDF§В конце месяца.§«Отправь боссу отчёт по долгам за ноябрь»§Карточка → "
                       "«{ok}» → PDF уходит боссу.",
    "vc_store_add": "➕ Добавить магазин§Когда начали работать с новым магазином.§«Добавь магазин Анвар Декор»§"
                    "Карточка → «{ok}» → в списке (долг 0).",
    "vc_store_rename": "✏️ Переименовать магазин§Когда название записано неверно.§«Переименуй Мобакс в Mobax»§"
                       "Карточка → «{ok}» → меняется на всех листах.",
    "vc_store_del": "🗑 Удалить магазин§Когда магазин больше не нужен.§«Удали магазин Анвар Декор»§Карточка (если "
                    "есть долг — предупредит) → «{ok}».",
    "vc_edit_entry": "✏️ Изменить запись§Когда ошиблись в количестве, цене или дате.§«Измени вчерашний расход: "
                     "петель не 5, а 8»§Бот находит запись → карточка (было и станет) → «{ok}» → обновляется в боте и "
                     "Google Sheets.",
    "vc_del_entry": "🗑 Удалить запись§Ошибочный приход или расход.§«Удали сегодняшний приход Купе механизм»§Сначала "
                    "ищется сегодняшняя запись; если их несколько — выберете кнопкой → «{ok}» → остаток "
                    "пересчитывается, связанный долг магазину тоже снимается.",
    "vc_debt_edit": "✏️ Изменить запись долга§Когда сумма долга магазину неверна.§«Долг Akfa 3 миллиона 200 тысяч "
                    "измени на 2 миллиона 800 тысяч»§Запись находится → карточка → «{ok}».",
    "vc_debt_del": "🗑 Удалить запись долга§Долг записан дважды или ошибочно.§«Удали запись Akfa на 500 тысяч»§"
                   "Карточка → «{ok}» → долг пересчитывается.",
    "vc_att_all": "📋 Отметить всех§Утром, когда отмечаете посещаемость.§«Сегодня все пришли, кроме Сардора»§Список с "
                  "🟢 и 🔴 → «{ok}» → пишется в таблицу.",
    "vc_att": "📝 Один рабочий§Поставить или исправить отметку одного человека.§«Бехруз 21 декабря пришёл»§Карточка → "
              "«{ok}» → 30 секунд «{undo}».",
    "vc_att_view": "👀 Посмотреть явку§Узнать, кто пришёл.§«Покажи сегодняшнюю посещаемость»§Кто пришёл и кто нет.",
    "vc_hol": "🌴 Выходные§Праздник или нерабочий день.§«С 28 по 31 декабря выходные»§Карточка → «{ok}» → дни "
              "красные, удержаний нет.",
    "vc_worker_add": "➕ Новый рабочий§Когда пришёл новый человек.§«Новый рабочий Бехруз, оклад 2 миллиона»§Карточка "
                     "→ «{ok}» → добавляется в таблицу этого месяца.",
    "vc_worker_del": "➖ Убрать рабочего§Когда рабочий ушёл.§«Удали Сардора из списка»§Карточка → «{ok}» → убирается "
                     "из списка этого месяца, прошлые месяцы не меняются.",
    "vc_sal_set": "✏️ Изменить оклад§Когда изменилась зарплата.§«Оклад Бехруза сделай 2 500 000»§Карточка → «{ok}» → "
                  "меняется оклад этого месяца.",
    "vc_payroll": "💵 Расчёт зарплаты§Узнать, кому сколько платить.§«Расчёт зарплаты за этот месяц»§Оклад, "
                  "удержания и к выплате.",
    "vc_lang": "🌐 Сменить язык§Когда хотите другой язык.§«Переключи на узбекский язык», «Кириллга ўт», «Lotinga "
               "o't»§Язык меняется сразу.",
    "vc_guide": "🎤 Эта подсказка§Когда забыли, что говорить.§«Что я могу сказать?»§Откроется это окно.",
    "vc_users": "👥 Пользователь и роль§Новый сотрудник просит доступ или меняется роль.§«Одобри Алишера "
                "кладовщиком»§Карточка → «{ok}».",
    "vc_year": "📅 Переход на новый год§При смене года (обычно 1 января выполняется сам).§«Перейди на новый год»§"
               "Карточка → «{ok}» → старые листы в архив; товары с остатком и ценой переходят в новый год.",
    "vc_sync": "🔄 Сверить долги§Когда долг в боте и в таблице различаются.§«Синхронизируй долги»§Что изменится, "
               "видно на карточке → «{ok}».",
}
