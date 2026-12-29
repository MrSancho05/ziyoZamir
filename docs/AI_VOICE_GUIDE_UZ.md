# Ziyo Zamir — 🎤 Ovozli buyruqlar qo'llanmasi

> Bu fayl botdagi «🎤 Ovozli buyruqlar» bo'limi bilan bir xil. Qo'lda tahrirlanmaydi:
> matn `app/locales/voice_cards.py` da, fayl `python scripts/build_voice_doc.py` bilan yangilanadi.

## Kim ovoz bilan gapira oladi

| Rol | Ovozli buyruq | Qisqacha |
|---|---|---|
| Admin | ✅ | ombor, do'kon qarzlari, xarajat, yo'qlama, hisobot, foydalanuvchilar |
| Boss | ✅ | hisobotlar, do'kon qarzlari, ombor, xarajat, ishchilar (kirim / chiqim yozuvini tahrirlamaydi) |
| Sklad nazoratchisi | ✅ | kirim, chiqim, ombor, xarajat, yo'qlama, to'lov hisoboti (do'kon qarzini to'lamaydi) |
| Usta | ✅ | faqat o'z nomiga mol olish va qoldiq (narxsiz) |
| Ishchi | ❌ | ovozli buyruq yo'q — «👤 Davomat & Oylik» va «📋 Tarix / Ma'lumot» tugmalari |

AI yordamchi `GEMINI_API_KEY` bo'lsagina ishlaydi.

## Qanday gapiriladi

- Botdagi **«🎤 Ovozli buyruqlar»** tugmasi, `/voice_help`, yoki «Nima deya olaman?» deyish — shu qo'llanma ochiladi.
  Bo'lim tugmasi bosilsa, xabar o'sha joyida o'zgaradi; «⬅️ Kategoriyalar» bilan qaytiladi.
- Mikrofonni bosib turib gapiring yoki yozib yuboring. Uzatilgan (forward) ovoz va audio fayl ham ishlaydi.
- **Ovoz o'zi hech narsa yozmaydi.** Yozuv faqat kartadagi tugma bosilgandan keyin saqlanadi.
- Ochiq menyu turganda gapirsangiz, menyu bekor bo'ladi va ovozli buyruq bajariladi.
- Tanlangan til: o'zbek (lotin), ўзбек (кирилл), русский. «Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't».
- Summa aytilganidek yoziladi: «450» — 450 so'm. Ming so'm uchun «450 ming» deng.

## Bossga xabar

- Ovoz / matn bilan kiritilgan **bitta** kirim, chiqim, xarajat yoki qarz yozuvi Bossga darhol emas —
  20:00 dagi kechki hisobotda boradi. Darhol kerak bo'lsa: kartadagi «🔔 Bossga yuborish».
- «**Bossga yuborma**» deyilsa (yoki kartada o'chirilsa) — yozuv saqlanadi, lekin Bossga **umuman bormaydi**,
  kechki hisobotga ham qo'shilmaydi.
- Bir nechta chiqim bitta karta bilan saqlansa, Bossga bitta xabar darhol boradi.

## 👤 Admin

### ➕ Kirim & Qarz

**➕ Kirim**  
🕐 Qachon aytiladi: Omborga mol kelganda.  
🎙 Namuna: _«Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»_  
➡️ Nima bo'ladi: Karta chiqadi. Nom noaniq bo'lsa «Shuni nazarda tutdingizmi?», yangi mol bo'lsa «➕ Yangi mahsulot» chiqadi → do'kon aytilmagan bo'lsa do'kon tugmalari → «💳 Qarzga» yoki «✅ To'langan» → saqlanadi va qoldiq oshadi → 30 soniya «↩️ Bekor qilish». Narx aytilmasa oxirgi narx olinadi. Kartadagi summani tekshiring.

**💳 Qarzga kirim**  
🕐 Qachon aytiladi: Mol puli hali berilmagan bo'lsa.  
🎙 Namuna: _«Mobaksdan 20 ta petlya keldi, 500 ming»_  
➡️ Nima bo'ladi: Kartada «💳 Qarzga» → «Qarz kimga yoziladi?» → Асил yoki «➕ Yangi nom» → shu zahoti saqlanadi: kirim va do'kon qarzi.

**✅ To'langan kirim**  
🕐 Qachon aytiladi: Mol puli berilgan bo'lsa.  
🎙 Namuna: _«10 ta samorez keldi, 80 ming»_  
➡️ Nima bo'ladi: Do'konni tanlaysiz → «✅ To'langan» → «💳 Karta» yoki «💵 Naqd» → «Pulni kim berdi?»: З-З-М, Асил yoki «➕ Yangi» → faqat kirim yoziladi, qarz yozilmaydi.

**➕ Yangi do'kon**  
🕐 Qachon aytiladi: Do'kon ro'yxatda yo'q bo'lsa.  
🎙 Namuna: _«Anvar Dekordan 5 ta petlya keldi, 100 ming»_  
➡️ Nima bo'ladi: Nomini aytsangiz, kartada o'sha nom turadi → to'lov turini tanlaysiz. Do'konni aytmasangiz, tugmalar ichidan «➕ Yangi do'kon» ni bosib nomini yozasiz.

**📦 Bir nechta mol kirimi**  
🕐 Qachon aytiladi: Birdan 2 va undan ko'p xil mol kelganda.  
🎙 Namuna: _«20 ta petlya garbati va 5 ta kromka keldi»_  
➡️ Nima bo'ladi: BITTA karta → noaniq qatorni tugma bilan tanlaysiz → do'kon → «💳 Qarzga» yoki «✅ To'langan» → oxirgi tanlovdan keyin hammasi saqlanadi → bitta chek va «↩️ Bekor qilish».

**🧾 Faqat qarz yozish**  
🕐 Qachon aytiladi: Do'konda summa bilan qarzga olganingizda.  
🎙 Namuna: _«Mobaksdan 2 million qarzga»_  
➡️ Nima bo'ladi: Karta → «💳 Qarzga» → qarz kimga yozilishini tanlaysiz → do'kon qarziga yoziladi.

**💵 Naqd edi**  
🕐 Qachon aytiladi: Kirim qarzga yozilib qolgan, aslida puli berilgan bo'lsa.  
🎙 Namuna: _«Mobaks petlyasi naqdga olingan»_  
➡️ Nima bo'ladi: Ochiq kartada qarz olib tashlanadi. Yozib bo'lingan bo'lsa kirim qoladi, qarz yozuvi o'chadi (tasdiqlash bilan).

**🏪 Do'konni tuzatish**  
🕐 Qachon aytiladi: Kartada do'kon noto'g'ri chiqsa.  
🎙 Namuna: _«Yo'q, Mobaksga o'zgartir»_  
➡️ Nima bo'ladi: Ochiq kartada faqat do'kon almashadi (yoki «🏪 Do'konni o'zgartirish» tugmasi); mol, soni va narxi qoladi.

💡 Boshqa kun bo'lsa sanasini ham ayting: «20-dekabrda 10 ta petlya keldi». Kelajak sana yozilmaydi.

### ➖ Chiqim

**➖ Chiqim**  
🕐 Qachon aytiladi: Ustaga material berganda.  
🎙 Namuna: _«Dilmurod akaga 5 ta petlya berdim»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → chiqim yoziladi, qoldiq kamayadi → 30 soniya «↩️ Bekor qilish».

**📦 Bir nechta mol chiqimi**  
🕐 Qachon aytiladi: Bir ustaga birdan bir necha xil mol berganda.  
🎙 Namuna: _«Dilmurod akaga 8 ta petlya garbati, 8 ta petlya pryamoy, 2 ta petlya polugarbatiy berdim»_  
➡️ Nima bo'ladi: BITTA karta → faqat noaniq molning hamma turlari tugma bo'ladi (usta aytilmasa ustani ham tanlaysiz) → «✅ Hammasini saqlash» → bitta chek va «↩️ Bekor qilish».

💡 Omborda borligidan ko'p chiqim qilib bo'lmaydi.

### 📦 Ombor & Qoldiq

**🔎 Qoldiq**  
🕐 Qachon aytiladi: Omborda nechta qolganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Petlya qoldig'i qancha?»_  
➡️ Nima bo'ladi: Qoldiq darhol javob bo'lib keladi. Hech narsa yozilmaydi.

**⚠️ Tanqis mahsulotlar**  
🕐 Qachon aytiladi: Nima tugayotganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Tanqis mahsulotlar»_  
➡️ Nima bo'ladi: Minimal qoldiqqa yetib qolgan mollar ro'yxati keladi.

**📄 Tanqislar PDF**  
🕐 Qachon aytiladi: Ro'yxatni birovga yuborish kerak bo'lsa.  
🎙 Namuna: _«Tanqislarni PDF qilib ber»_  
➡️ Nima bo'ladi: PDF fayl darhol keladi, uni Bossga yoki do'konga uzatasiz.

**📄 Hamma qoldiqlar PDF**  
🕐 Qachon aytiladi: Butun ombor ro'yxati kerak bo'lsa.  
🎙 Namuna: _«Hamma qoldiqlarni PDF qilib ber»_  
➡️ Nima bo'ladi: PDF fayl darhol keladi.

**🗂 Bo'lim bo'yicha**  
🕐 Qachon aytiladi: Bir turdagi mollarni ko'rmoqchi bo'lsangiz.  
🎙 Namuna: _«Furnitura bo'limida nima bor?»_  
➡️ Nima bo'ladi: Shu kategoriyadagi mollar va qoldiqlari keladi.

**💰 Ombor qiymati**  
🕐 Qachon aytiladi: Ombordagi mol qancha pulligini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Ombordagi tovar qiymati qancha?»_  
➡️ Nima bo'ladi: Jami summa va kategoriyalar bo'yicha javob.

**🏷 Narxsiz kirimlar**  
🕐 Qachon aytiladi: Narxi yozilmagan kirimlarni topish.  
🎙 Namuna: _«Narxi yo'q kirimlar»_  
➡️ Nima bo'ladi: Sana, mol va do'kon bilan ro'yxat keladi.

**🔄 Nima keldi, nima ketdi**  
🕐 Qachon aytiladi: Bir davrdagi harakatni bilish.  
🎙 Namuna: _«Shu hafta nima keldi, nima ketdi?»_  
➡️ Nima bo'ladi: Soni, summasi va eng ko'p yurgan mollar.

**👷 Usta nima oldi**  
🕐 Qachon aytiladi: Ustaga berilgan mollarni bilish.  
🎙 Namuna: _«Shavkat usta nima oldi?»_  
➡️ Nima bo'ladi: Oxirgi chiqimlar sanasi bilan keladi.

**🆕 Yangi qo'shilganlar**  
🕐 Qachon aytiladi: Yaqinda qaysi mol qo'shilganini bilish.  
🎙 Namuna: _«Shu oy qaysi yangi mahsulotlar qo'shildi?»_  
➡️ Nima bo'ladi: Kim, qachon qo'shgani bilan ro'yxat.

💡 Ro'yxat 10 tadan uzun bo'lsa sahifalab chiqadi, ostida PDF va CSV tugmalari bor.

### 🏷 Mahsulotlar

**➕ Yangi mahsulot**  
🕐 Qachon aytiladi: Omborda yo'q yangi mol paydo bo'lsa.  
🎙 Namuna: _«Yangi mahsulot: gazlift 100, dona, minimal 20»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → katalogga qo'shiladi.

**✏️ Nomni o'zgartirish**  
🕐 Qachon aytiladi: Mol nomi noto'g'ri yozilgan bo'lsa.  
🎙 Namuna: _«Gazlift 100 nomini gazlift 120 ga o'zgartir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → tanlangan tilingizdagi nom o'zgaradi.

**⚙️ Birlik, kategoriya, minimum**  
🕐 Qachon aytiladi: Mol ma'lumotini to'g'rilash.  
🎙 Namuna: _«Petlya minimal qoldig'i 20»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → yangilanadi.

**💵 Narx qo'yish**  
🕐 Qachon aytiladi: Narxsiz kirimga narx berish.  
🎙 Namuna: _«Petlya narxi 5000»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → narx yoziladi, jami summa hisoblanadi.

**⚖️ Qoldiqni to'g'rilash**  
🕐 Qachon aytiladi: Sanaganda son boshqacha chiqsa.  
🎙 Namuna: _«Petlya qoldig'ini 50 qil»_  
➡️ Nima bo'ladi: Karta (eski va yangi son) → «✅ Tasdiqlash» → 30 soniya «↩️ Bekor qilish».

**🗑 Mahsulotni o'chirish**  
🕐 Qachon aytiladi: Mol endi kerak bo'lmasa.  
🎙 Namuna: _«Gazlift 100 mahsulotini o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → katalogdan o'chadi.

**🏷 Yangi kategoriya**  
🕐 Qachon aytiladi: Yangi bo'lim kerak bo'lsa.  
🎙 Namuna: _«Yangi kategoriya: Bo'yoqlar»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → menyu va hisobotlarda ko'rinadi.

**🏷 Kategoriyani o'zgartirish**  
🕐 Qachon aytiladi: Bo'lim nomini almashtirish yoki o'chirish.  
🎙 Namuna: _«Bo'yoqlar kategoriyasini Lok bo'yoq deb o'zgartir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash». Ichida mol bor bo'lim o'chmaydi.

**📒 Usta va birliklar**  
🕐 Qachon aytiladi: Yangi usta yoki o'lchov birligi kerak bo'lsa.  
🎙 Namuna: _«Yangi usta Karim qo'sh»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → ro'yxatga yoziladi.

### 🥗 Xarajatlar

**🥗 Oziq-ovqat**  
🕐 Qachon aytiladi: Tushlik, non yoki bozorlik qilinganda.  
🎙 Namuna: _«Bugun oziq-ovqat 150 ming»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → kun xarajatiga qo'shiladi va oziq-ovqat qarziga yoziladi → 30 soniya «↩️ Bekor qilish».

**📋 Oziq-ovqat yozuvlari**  
🕐 Qachon aytiladi: Bugun nimalar yozilganini ko'rish.  
🎙 Namuna: _«Bugungi oziq-ovqat xaridlari»_  
➡️ Nima bo'ladi: Har bir xarid vaqti va summasi bilan keladi.

**✏️ Oziq-ovqatni tuzatish**  
🕐 Qachon aytiladi: Summa xato yozilgan bo'lsa.  
🎙 Namuna: _«150 minglik oziq-ovqatni 120 ming qil»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → xarajat, qarz va balans birga yangilanadi.

**📤 Bossga yuborish**  
🕐 Qachon aytiladi: Kunlik ovqat xarajatini yuborish.  
🎙 Namuna: _«Oziq-ovqatni bossga yubor»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → Bossga ketadi (kuniga bir marta).

**🧾 Boshqa xarajat**  
🕐 Qachon aytiladi: Benzin, svet, ta'mir kabi pul ketganda.  
🎙 Namuna: _«Benzinga 150 ming»_  
➡️ Nima bo'ladi: Karta (turi o'zi aniqlanadi) → «✅ Tasdiqlash» → boshqa xarajatlarga yoziladi → 30 soniya «↩️ Bekor qilish».

💡 Summa aytganingizdek yoziladi: «450» — 450 so'm, bot qayta so'ramaydi. Ming so'm bo'lsa «450 ming» deng.

### 🏪 Do'konlar & Qarz

**💰 Barcha qarzlar**  
🕐 Qachon aytiladi: Hamma do'konga qancha qarzligimizni bilish.  
🎙 Namuna: _«Do'konlarga qancha qarzimiz bor?»_  
➡️ Nima bo'ladi: Har bir do'kon bo'yicha olingan, to'langan va qolgan summa. Hech narsa yozilmaydi.

**🏪 Bitta do'kon qarzi**  
🕐 Qachon aytiladi: Bir do'konning qarzini bilish.  
🎙 Namuna: _«Furnimaks qarzi qancha?»_  
➡️ Nima bo'ladi: Qolgan qarz va operatsiyalar tarixi keladi.

**📄 Hisob varaqasi PDF**  
🕐 Qachon aytiladi: Do'kon bilan hisob-kitob qilishdan oldin.  
🎙 Namuna: _«Akfa hisobini PDF qilib ber»_  
➡️ Nima bo'ladi: Oxirgi yopilgandan keyingi xarid va to'lovlar PDF bo'lib keladi.

**✅ Qarz to'lash**  
🕐 Qachon aytiladi: Do'konga pulning bir qismini berganda.  
🎙 Namuna: _«Mobaksga 500 ming to'landi»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → qarz kamayadi → 30 soniya «↩️ Bekor qilish».

**☝️ Shuning qarzini yopish**  
🕐 Qachon aytiladi: Hozirgina qarzini so'ragan do'konga to'laganda.  
🎙 Namuna: _«Shuning 500 mingini yop»_  
➡️ Nima bo'ladi: Bot oxirgi aytilgan do'konni tushunadi → karta → «✅ Tasdiqlash».

**🔒 To'liq yopish**  
🕐 Qachon aytiladi: Butun qarz berilganda.  
🎙 Namuna: _«Mobaks yopildi»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → qarz 0 bo'ladi.

**📅 Bir oyni yopish**  
🕐 Qachon aytiladi: Faqat bitta oy uchun to'langanda.  
🎙 Namuna: _«Akfaning noyabr oyi qarzini yop»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → faqat shu oy yopiladi.

**➖ Bir oydan boshqasini yopish**  
🕐 Qachon aytiladi: Bitta oy qolib, boshqalari to'langanda.  
🎙 Namuna: _«Akfaning dekabrdan tashqari hamma qarzini yop»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → aytilgan oy qoladi, qolganlari yopiladi.

**🔐 Hamma do'konni yopish**  
🕐 Qachon aytiladi: Barcha qarzlar to'langanda.  
🎙 Namuna: _«Hamma do'konlar qarzini yop»_  
➡️ Nima bo'ladi: Karta (har do'kon summasi bilan) → «✅ Tasdiqlash».

**📑 Oylik qarz PDF**  
🕐 Qachon aytiladi: Oy yakunida.  
🎙 Namuna: _«Noyabr oyi qarz hisobotini Bossga yubor»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → PDF Bossga ketadi.

**➕ Do'kon qo'shish**  
🕐 Qachon aytiladi: Yangi do'kon bilan ishlay boshlaganda.  
🎙 Namuna: _«Yangi do'kon Anvar Dekor qo'sh»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → ro'yxatga qo'shiladi (qarzi 0).

**✏️ Do'kon nomini o'zgartirish**  
🕐 Qachon aytiladi: Do'kon nomi xato yozilgan bo'lsa.  
🎙 Namuna: _«Mobaks nomini Mobax deb o'zgartir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → hamma varaqlarda o'zgaradi.

**🗑 Do'konni o'chirish**  
🕐 Qachon aytiladi: Do'kon endi kerak bo'lmasa.  
🎙 Namuna: _«Anvar Dekor do'konini o'chir»_  
➡️ Nima bo'ladi: Karta (qarzi bo'lsa ogohlantiradi) → «✅ Tasdiqlash».

💡 «Shuning ...» deyishdan oldin do'kon qarzini so'rang: bot suhbatni 10 daqiqa eslaydi.

### 📊 Hisobotlar

**📊 Umumiy hisobot**  
🕐 Qachon aytiladi: Istalgan davr yakuni kerak bo'lsa.  
🎙 Namuna: _«Dekabr oyi hisoboti»_  
➡️ Nima bo'ladi: Kirim, chiqim, xarajat, qarz va qoldiq chiqadi. Ostida Jonli Dashboard tugmasi bo'ladi.

**💵 Naqdga olinganlar**  
🕐 Qachon aytiladi: Davr bo'yicha naqd xaridlarni ko'rish.  
🎙 Namuna: _«1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat»_  
➡️ Nima bo'ladi: Jamlanma karta (filtr tugmalari bilan) → «📄 PDF yuklab olish» → Bossga uzatasiz.

**💳 Karta to'lovlari**  
🕐 Qachon aytiladi: Karta bilan to'langanlarni ko'rish.  
🎙 Namuna: _«Bu oydagi karta to'lovlari»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**📌 Qarzga yozilganlar**  
🕐 Qachon aytiladi: Kimning nomiga qancha qarz yozilganini ko'rish.  
🎙 Namuna: _«Asilga yozilgan qarzlar»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**👤 Odam bo'yicha**  
🕐 Qachon aytiladi: Bir kishi pul bergan xaridlarni ko'rish.  
🎙 Namuna: _«ZZM naqdga olgan narsalar»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**📅 Yillarni solishtirish**  
🕐 Qachon aytiladi: Bu yil o'tgan yildan yaxshimi, bilmoqchi bo'lsangiz.  
🎙 Namuna: _«O'tgan yilga nisbatan qanday?»_  
➡️ Nima bo'ladi: Ikki yil raqamlari yonma-yon keladi.

**💡 Maslahat**  
🕐 Qachon aytiladi: Nimaga e'tibor berish kerakligini so'rash.  
🎙 Namuna: _«Biznes bo'yicha maslahat ber»_  
➡️ Nima bo'ladi: Tanqislar, qarz va katta xarajatlar bo'yicha qisqa tavsiyalar.

**🕵️ Kim kiritdi**  
🕐 Qachon aytiladi: Yozuvni kim kiritganini bilish.  
🎙 Namuna: _«Petlya chiqimini kim yozgan?»_  
➡️ Nima bo'ladi: Ism, vaqt va amal ko'rsatiladi.

**🧾 Xodim nima kiritdi**  
🕐 Qachon aytiladi: Bir xodimning yozuvlarini ko'rish.  
🎙 Namuna: _«Ulug'bek nimalar kiritgan?»_  
➡️ Nima bo'ladi: Oxirgi yozuvlari ro'yxati keladi.

**📊 Jonli Dashboard**  
🕐 Qachon aytiladi: Grafiklarni ko'rmoqchi bo'lsangiz.  
🎙 Namuna: _«Dashboardni och»_  
➡️ Nima bo'ladi: Tugma keladi — bosasiz va grafiklar ochiladi.

### 📝 Yo'qlama & Ishchilar

**📋 Hammaning yo'qlamasi**  
🕐 Qachon aytiladi: Ertalab davomat qilganda.  
🎙 Namuna: _«Bugun hamma keldi, faqat Sardor kelmadi»_  
➡️ Nima bo'ladi: Ro'yxat 🟢 va 🔴 bilan chiqadi → «✅ Tasdiqlash» → yo'qlama jadvaliga yoziladi.

**📝 Bitta ishchi**  
🕐 Qachon aytiladi: Bir kishining belgisini qo'yish yoki tuzatish.  
🎙 Namuna: _«Behruz 21-dekabrda keldi»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → 30 soniya «↩️ Bekor qilish».

**🌴 Dam kunlari**  
🕐 Qachon aytiladi: Bayram yoki ishlamaydigan kun.  
🎙 Namuna: _«28-dekabrdan 31-dekabrgacha dam»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → kunlar qizil bo'ladi, ushlanma yozilmaydi.

**➕ Yangi ishchi**  
🕐 Qachon aytiladi: Yangi odam ishga kelganda.  
🎙 Namuna: _«Yangi ishchi Behruz, oyligi 2 mln»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy jadvaliga qo'shiladi.

**➖ Ishchini chiqarish**  
🕐 Qachon aytiladi: Ishchi ketganda.  
🎙 Namuna: _«Sardorni ro'yxatdan o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy ro'yxatidan chiqadi, eski oylar o'zgarmaydi.

**✏️ Oylik maoshni o'zgartirish**  
🕐 Qachon aytiladi: Oylik o'zgarganda.  
🎙 Namuna: _«Behruz oyligini 2 500 000 qil»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy maoshi o'zgaradi.

**💵 Maosh hisobi**  
🕐 Qachon aytiladi: Kimga qancha berilishini bilish.  
🎙 Namuna: _«Shu oy maosh hisobi»_  
➡️ Nima bo'ladi: Oylik, ushlanma va to'lanadigan summa keladi.

💡 Bugungi yo'qlamani ko'rish uchun «📝 Yo'qlama» tugmasini bosing.

### ✏️ Tahrirlash / O'chirish

**✏️ Yozuvni o'zgartirish**  
🕐 Qachon aytiladi: Miqdor, narx yoki sana xato bo'lsa.  
🎙 Namuna: _«Kecha qilingan chiqimni o'zgartir: petlya 5 emas, 8 ta»_  
➡️ Nima bo'ladi: Bot yozuvni topadi → karta (eski va yangi) → «✅ Tasdiqlash» → botda va Google Sheets'da birga yangilanadi.

**🗑 Yozuvni o'chirish**  
🕐 Qachon aytiladi: Xato kiritilgan kirim yoki chiqim.  
🎙 Namuna: _«Bugungi Kupe mexanizm kirimini o'chir»_  
➡️ Nima bo'ladi: Avval bugungi yozuv topiladi; bir nechta bo'lsa tugmadan tanlaysiz → «✅ Tasdiqlash» → qoldiq qayta hisoblanadi, bog'langan do'kon qarzi ham qaytariladi.

**✏️ Qarz yozuvini o'zgartirish**  
🕐 Qachon aytiladi: Do'kon qarzida summa xato bo'lsa.  
🎙 Namuna: _«Akfaga yozilgan 3 mln 200 mingni 2 mln 800 mingga o'zgartir»_  
➡️ Nima bo'ladi: Yozuv topiladi → karta → «✅ Tasdiqlash».

**🗑 Qarz yozuvini o'chirish**  
🕐 Qachon aytiladi: Do'kon qarzi ikki marta yoki xato yozilgan bo'lsa.  
🎙 Namuna: _«Akfaning 500 minglik yozuvini o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → qarz qayta hisoblanadi.

💡 Google Sheets ichida qo'lda o'chirilgan yoki o'zgartirilgan qatorni bot o'zi solishtirib oladi.

### ⚙️ Til & Boshqaruv

**🌐 Tilni o'zgartirish**  
🕐 Qachon aytiladi: Bot boshqa tilda gapirishini xohlasangiz.  
🎙 Namuna: _«Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»_  
➡️ Nima bo'ladi: Til darhol almashadi.

**🎤 Shu qo'llanma**  
🕐 Qachon aytiladi: Nima deyishni unutsangiz.  
🎙 Namuna: _«Nima deya olaman?»_  
➡️ Nima bo'ladi: Shu oyna ochiladi.

**👥 Foydalanuvchi va rol**  
🕐 Qachon aytiladi: Yangi xodim ruxsat so'raganda yoki roli o'zgarganda.  
🎙 Namuna: _«Alisherni sklad nazoratchisi qilib tasdiqla»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash».

**📅 Yangi yilga o'tish**  
🕐 Qachon aytiladi: Yil almashganda (odatda 1-yanvarda o'zi bajariladi).  
🎙 Namuna: _«Yangi yilga o'tkaz»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → eski varaqlar arxivlanadi, qoldig'i va narxi bor mollar yangi yilga o'tadi.

**🔄 Qarzlarni solishtirish**  
🕐 Qachon aytiladi: Bot va jadvaldagi qarz farq qilsa.  
🎙 Namuna: _«Qarzlarni sinxronla»_  
➡️ Nima bo'ladi: Nima o'zgarishi kartada ko'rsatiladi → «✅ Tasdiqlash».

## 📈 Boss

### 📊 Hisobotlar

**📊 Umumiy hisobot**  
🕐 Qachon aytiladi: Istalgan davr yakuni kerak bo'lsa.  
🎙 Namuna: _«Dekabr oyi hisoboti»_  
➡️ Nima bo'ladi: Kirim, chiqim, xarajat, qarz va qoldiq chiqadi. Ostida Jonli Dashboard tugmasi bo'ladi.

**💵 Naqdga olinganlar**  
🕐 Qachon aytiladi: Davr bo'yicha naqd xaridlarni ko'rish.  
🎙 Namuna: _«1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat»_  
➡️ Nima bo'ladi: Jamlanma karta (filtr tugmalari bilan) → «📄 PDF yuklab olish» → Bossga uzatasiz.

**💳 Karta to'lovlari**  
🕐 Qachon aytiladi: Karta bilan to'langanlarni ko'rish.  
🎙 Namuna: _«Bu oydagi karta to'lovlari»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**📌 Qarzga yozilganlar**  
🕐 Qachon aytiladi: Kimning nomiga qancha qarz yozilganini ko'rish.  
🎙 Namuna: _«Asilga yozilgan qarzlar»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**👤 Odam bo'yicha**  
🕐 Qachon aytiladi: Bir kishi pul bergan xaridlarni ko'rish.  
🎙 Namuna: _«ZZM naqdga olgan narsalar»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**📅 Yillarni solishtirish**  
🕐 Qachon aytiladi: Bu yil o'tgan yildan yaxshimi, bilmoqchi bo'lsangiz.  
🎙 Namuna: _«O'tgan yilga nisbatan qanday?»_  
➡️ Nima bo'ladi: Ikki yil raqamlari yonma-yon keladi.

**💡 Maslahat**  
🕐 Qachon aytiladi: Nimaga e'tibor berish kerakligini so'rash.  
🎙 Namuna: _«Biznes bo'yicha maslahat ber»_  
➡️ Nima bo'ladi: Tanqislar, qarz va katta xarajatlar bo'yicha qisqa tavsiyalar.

**🕵️ Kim kiritdi**  
🕐 Qachon aytiladi: Yozuvni kim kiritganini bilish.  
🎙 Namuna: _«Petlya chiqimini kim yozgan?»_  
➡️ Nima bo'ladi: Ism, vaqt va amal ko'rsatiladi.

**🧾 Xodim nima kiritdi**  
🕐 Qachon aytiladi: Bir xodimning yozuvlarini ko'rish.  
🎙 Namuna: _«Ulug'bek nimalar kiritgan?»_  
➡️ Nima bo'ladi: Oxirgi yozuvlari ro'yxati keladi.

**📊 Jonli Dashboard**  
🕐 Qachon aytiladi: Grafiklarni ko'rmoqchi bo'lsangiz.  
🎙 Namuna: _«Dashboardni och»_  
➡️ Nima bo'ladi: Tugma keladi — bosasiz va grafiklar ochiladi.

### 🏪 Do'konlar & Qarz

**💰 Barcha qarzlar**  
🕐 Qachon aytiladi: Hamma do'konga qancha qarzligimizni bilish.  
🎙 Namuna: _«Do'konlarga qancha qarzimiz bor?»_  
➡️ Nima bo'ladi: Har bir do'kon bo'yicha olingan, to'langan va qolgan summa. Hech narsa yozilmaydi.

**🏪 Bitta do'kon qarzi**  
🕐 Qachon aytiladi: Bir do'konning qarzini bilish.  
🎙 Namuna: _«Furnimaks qarzi qancha?»_  
➡️ Nima bo'ladi: Qolgan qarz va operatsiyalar tarixi keladi.

**📄 Hisob varaqasi PDF**  
🕐 Qachon aytiladi: Do'kon bilan hisob-kitob qilishdan oldin.  
🎙 Namuna: _«Akfa hisobini PDF qilib ber»_  
➡️ Nima bo'ladi: Oxirgi yopilgandan keyingi xarid va to'lovlar PDF bo'lib keladi.

**✅ Qarz to'lash**  
🕐 Qachon aytiladi: Do'konga pulning bir qismini berganda.  
🎙 Namuna: _«Mobaksga 500 ming to'landi»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → qarz kamayadi → 30 soniya «↩️ Bekor qilish».

**☝️ Shuning qarzini yopish**  
🕐 Qachon aytiladi: Hozirgina qarzini so'ragan do'konga to'laganda.  
🎙 Namuna: _«Shuning 500 mingini yop»_  
➡️ Nima bo'ladi: Bot oxirgi aytilgan do'konni tushunadi → karta → «✅ Tasdiqlash».

**🔒 To'liq yopish**  
🕐 Qachon aytiladi: Butun qarz berilganda.  
🎙 Namuna: _«Mobaks yopildi»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → qarz 0 bo'ladi.

**📅 Bir oyni yopish**  
🕐 Qachon aytiladi: Faqat bitta oy uchun to'langanda.  
🎙 Namuna: _«Akfaning noyabr oyi qarzini yop»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → faqat shu oy yopiladi.

**➖ Bir oydan boshqasini yopish**  
🕐 Qachon aytiladi: Bitta oy qolib, boshqalari to'langanda.  
🎙 Namuna: _«Akfaning dekabrdan tashqari hamma qarzini yop»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → aytilgan oy qoladi, qolganlari yopiladi.

**🔐 Hamma do'konni yopish**  
🕐 Qachon aytiladi: Barcha qarzlar to'langanda.  
🎙 Namuna: _«Hamma do'konlar qarzini yop»_  
➡️ Nima bo'ladi: Karta (har do'kon summasi bilan) → «✅ Tasdiqlash».

**📑 Oylik qarz PDF**  
🕐 Qachon aytiladi: Oy yakunida.  
🎙 Namuna: _«Noyabr oyi qarz hisobotini Bossga yubor»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → PDF Bossga ketadi.

**➕ Do'kon qo'shish**  
🕐 Qachon aytiladi: Yangi do'kon bilan ishlay boshlaganda.  
🎙 Namuna: _«Yangi do'kon Anvar Dekor qo'sh»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → ro'yxatga qo'shiladi (qarzi 0).

**✏️ Do'kon nomini o'zgartirish**  
🕐 Qachon aytiladi: Do'kon nomi xato yozilgan bo'lsa.  
🎙 Namuna: _«Mobaks nomini Mobax deb o'zgartir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → hamma varaqlarda o'zgaradi.

**🗑 Do'konni o'chirish**  
🕐 Qachon aytiladi: Do'kon endi kerak bo'lmasa.  
🎙 Namuna: _«Anvar Dekor do'konini o'chir»_  
➡️ Nima bo'ladi: Karta (qarzi bo'lsa ogohlantiradi) → «✅ Tasdiqlash».

💡 «Shuning ...» deyishdan oldin do'kon qarzini so'rang: bot suhbatni 10 daqiqa eslaydi.

### 📦 Ombor & Qoldiq

**🔎 Qoldiq**  
🕐 Qachon aytiladi: Omborda nechta qolganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Petlya qoldig'i qancha?»_  
➡️ Nima bo'ladi: Qoldiq darhol javob bo'lib keladi. Hech narsa yozilmaydi.

**⚠️ Tanqis mahsulotlar**  
🕐 Qachon aytiladi: Nima tugayotganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Tanqis mahsulotlar»_  
➡️ Nima bo'ladi: Minimal qoldiqqa yetib qolgan mollar ro'yxati keladi.

**📄 Tanqislar PDF**  
🕐 Qachon aytiladi: Ro'yxatni birovga yuborish kerak bo'lsa.  
🎙 Namuna: _«Tanqislarni PDF qilib ber»_  
➡️ Nima bo'ladi: PDF fayl darhol keladi, uni Bossga yoki do'konga uzatasiz.

**📄 Hamma qoldiqlar PDF**  
🕐 Qachon aytiladi: Butun ombor ro'yxati kerak bo'lsa.  
🎙 Namuna: _«Hamma qoldiqlarni PDF qilib ber»_  
➡️ Nima bo'ladi: PDF fayl darhol keladi.

**🗂 Bo'lim bo'yicha**  
🕐 Qachon aytiladi: Bir turdagi mollarni ko'rmoqchi bo'lsangiz.  
🎙 Namuna: _«Furnitura bo'limida nima bor?»_  
➡️ Nima bo'ladi: Shu kategoriyadagi mollar va qoldiqlari keladi.

**💰 Ombor qiymati**  
🕐 Qachon aytiladi: Ombordagi mol qancha pulligini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Ombordagi tovar qiymati qancha?»_  
➡️ Nima bo'ladi: Jami summa va kategoriyalar bo'yicha javob.

**🏷 Narxsiz kirimlar**  
🕐 Qachon aytiladi: Narxi yozilmagan kirimlarni topish.  
🎙 Namuna: _«Narxi yo'q kirimlar»_  
➡️ Nima bo'ladi: Sana, mol va do'kon bilan ro'yxat keladi.

**🔄 Nima keldi, nima ketdi**  
🕐 Qachon aytiladi: Bir davrdagi harakatni bilish.  
🎙 Namuna: _«Shu hafta nima keldi, nima ketdi?»_  
➡️ Nima bo'ladi: Soni, summasi va eng ko'p yurgan mollar.

**👷 Usta nima oldi**  
🕐 Qachon aytiladi: Ustaga berilgan mollarni bilish.  
🎙 Namuna: _«Shavkat usta nima oldi?»_  
➡️ Nima bo'ladi: Oxirgi chiqimlar sanasi bilan keladi.

**🆕 Yangi qo'shilganlar**  
🕐 Qachon aytiladi: Yaqinda qaysi mol qo'shilganini bilish.  
🎙 Namuna: _«Shu oy qaysi yangi mahsulotlar qo'shildi?»_  
➡️ Nima bo'ladi: Kim, qachon qo'shgani bilan ro'yxat.

💡 Ro'yxat 10 tadan uzun bo'lsa sahifalab chiqadi, ostida PDF va CSV tugmalari bor.

### 🥗 Xarajatlar

**🥗 Oziq-ovqat**  
🕐 Qachon aytiladi: Tushlik, non yoki bozorlik qilinganda.  
🎙 Namuna: _«Bugun oziq-ovqat 150 ming»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → kun xarajatiga qo'shiladi va oziq-ovqat qarziga yoziladi → 30 soniya «↩️ Bekor qilish».

**📋 Oziq-ovqat yozuvlari**  
🕐 Qachon aytiladi: Bugun nimalar yozilganini ko'rish.  
🎙 Namuna: _«Bugungi oziq-ovqat xaridlari»_  
➡️ Nima bo'ladi: Har bir xarid vaqti va summasi bilan keladi.

**✏️ Oziq-ovqatni tuzatish**  
🕐 Qachon aytiladi: Summa xato yozilgan bo'lsa.  
🎙 Namuna: _«150 minglik oziq-ovqatni 120 ming qil»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → xarajat, qarz va balans birga yangilanadi.

**📤 Bossga yuborish**  
🕐 Qachon aytiladi: Kunlik ovqat xarajatini yuborish.  
🎙 Namuna: _«Oziq-ovqatni bossga yubor»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → Bossga ketadi (kuniga bir marta).

**📅 Oziq-ovqat jami**  
🕐 Qachon aytiladi: Hafta yoki oydagi ovqat pulini bilish.  
🎙 Namuna: _«Shu oy oziq-ovqat qancha?»_  
➡️ Nima bo'ladi: Jami va kunlar bo'yicha javob.

**📅 Boshqa xarajatlar jami**  
🕐 Qachon aytiladi: Hafta yoki oydagi xarajatni bilish.  
🎙 Namuna: _«Shu oy boshqa xarajatlar qancha?»_  
➡️ Nima bo'ladi: Jami va turlari bo'yicha javob.

💡 Summa aytganingizdek yoziladi: «450» — 450 so'm, bot qayta so'ramaydi. Ming so'm bo'lsa «450 ming» deng.

### 📝 Yo'qlama & Ishchilar

**👀 Yo'qlamani ko'rish**  
🕐 Qachon aytiladi: Kim kelganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Bugungi yo'qlamani ko'rsat»_  
➡️ Nima bo'ladi: Ishchilar bo'yicha kelgan va kelmaganlar keladi.

**💵 Maosh hisobi**  
🕐 Qachon aytiladi: Kimga qancha berilishini bilish.  
🎙 Namuna: _«Shu oy maosh hisobi»_  
➡️ Nima bo'ladi: Oylik, ushlanma va to'lanadigan summa keladi.

**➕ Yangi ishchi**  
🕐 Qachon aytiladi: Yangi odam ishga kelganda.  
🎙 Namuna: _«Yangi ishchi Behruz, oyligi 2 mln»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy jadvaliga qo'shiladi.

**➖ Ishchini chiqarish**  
🕐 Qachon aytiladi: Ishchi ketganda.  
🎙 Namuna: _«Sardorni ro'yxatdan o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy ro'yxatidan chiqadi, eski oylar o'zgarmaydi.

**✏️ Oylik maoshni o'zgartirish**  
🕐 Qachon aytiladi: Oylik o'zgarganda.  
🎙 Namuna: _«Behruz oyligini 2 500 000 qil»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy maoshi o'zgaradi.

### ➕ Kirim & Qarz

**➕ Kirim**  
🕐 Qachon aytiladi: Omborga mol kelganda.  
🎙 Namuna: _«Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»_  
➡️ Nima bo'ladi: Karta chiqadi. Nom noaniq bo'lsa «Shuni nazarda tutdingizmi?», yangi mol bo'lsa «➕ Yangi mahsulot» chiqadi → do'kon aytilmagan bo'lsa do'kon tugmalari → «💳 Qarzga» yoki «✅ To'langan» → saqlanadi va qoldiq oshadi → 30 soniya «↩️ Bekor qilish». Narx aytilmasa oxirgi narx olinadi. Kartadagi summani tekshiring.

**💳 Qarzga kirim**  
🕐 Qachon aytiladi: Mol puli hali berilmagan bo'lsa.  
🎙 Namuna: _«Mobaksdan 20 ta petlya keldi, 500 ming»_  
➡️ Nima bo'ladi: Kartada «💳 Qarzga» → «Qarz kimga yoziladi?» → Асил yoki «➕ Yangi nom» → shu zahoti saqlanadi: kirim va do'kon qarzi.

**✅ To'langan kirim**  
🕐 Qachon aytiladi: Mol puli berilgan bo'lsa.  
🎙 Namuna: _«10 ta samorez keldi, 80 ming»_  
➡️ Nima bo'ladi: Do'konni tanlaysiz → «✅ To'langan» → «💳 Karta» yoki «💵 Naqd» → «Pulni kim berdi?»: З-З-М, Асил yoki «➕ Yangi» → faqat kirim yoziladi, qarz yozilmaydi.

**➕ Yangi do'kon**  
🕐 Qachon aytiladi: Do'kon ro'yxatda yo'q bo'lsa.  
🎙 Namuna: _«Anvar Dekordan 5 ta petlya keldi, 100 ming»_  
➡️ Nima bo'ladi: Nomini aytsangiz, kartada o'sha nom turadi → to'lov turini tanlaysiz. Do'konni aytmasangiz, tugmalar ichidan «➕ Yangi do'kon» ni bosib nomini yozasiz.

**📦 Bir nechta mol kirimi**  
🕐 Qachon aytiladi: Birdan 2 va undan ko'p xil mol kelganda.  
🎙 Namuna: _«20 ta petlya garbati va 5 ta kromka keldi»_  
➡️ Nima bo'ladi: BITTA karta → noaniq qatorni tugma bilan tanlaysiz → do'kon → «💳 Qarzga» yoki «✅ To'langan» → oxirgi tanlovdan keyin hammasi saqlanadi → bitta chek va «↩️ Bekor qilish».

**🧾 Faqat qarz yozish**  
🕐 Qachon aytiladi: Do'konda summa bilan qarzga olganingizda.  
🎙 Namuna: _«Mobaksdan 2 million qarzga»_  
➡️ Nima bo'ladi: Karta → «💳 Qarzga» → qarz kimga yozilishini tanlaysiz → do'kon qarziga yoziladi.

**💵 Naqd edi**  
🕐 Qachon aytiladi: Kirim qarzga yozilib qolgan, aslida puli berilgan bo'lsa.  
🎙 Namuna: _«Mobaks petlyasi naqdga olingan»_  
➡️ Nima bo'ladi: Ochiq kartada qarz olib tashlanadi. Yozib bo'lingan bo'lsa kirim qoladi, qarz yozuvi o'chadi (tasdiqlash bilan).

**🏪 Do'konni tuzatish**  
🕐 Qachon aytiladi: Kartada do'kon noto'g'ri chiqsa.  
🎙 Namuna: _«Yo'q, Mobaksga o'zgartir»_  
➡️ Nima bo'ladi: Ochiq kartada faqat do'kon almashadi (yoki «🏪 Do'konni o'zgartirish» tugmasi); mol, soni va narxi qoladi.

💡 Boshqa kun bo'lsa sanasini ham ayting: «20-dekabrda 10 ta petlya keldi». Kelajak sana yozilmaydi.

### ➖ Chiqim

**➖ Chiqim**  
🕐 Qachon aytiladi: Ustaga material berganda.  
🎙 Namuna: _«Dilmurod akaga 5 ta petlya berdim»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → chiqim yoziladi, qoldiq kamayadi → 30 soniya «↩️ Bekor qilish».

**📦 Bir nechta mol chiqimi**  
🕐 Qachon aytiladi: Bir ustaga birdan bir necha xil mol berganda.  
🎙 Namuna: _«Dilmurod akaga 8 ta petlya garbati, 8 ta petlya pryamoy, 2 ta petlya polugarbatiy berdim»_  
➡️ Nima bo'ladi: BITTA karta → faqat noaniq molning hamma turlari tugma bo'ladi (usta aytilmasa ustani ham tanlaysiz) → «✅ Hammasini saqlash» → bitta chek va «↩️ Bekor qilish».

💡 Omborda borligidan ko'p chiqim qilib bo'lmaydi.

### ✏️ Tahrirlash / O'chirish

**✏️ Qarz yozuvini o'zgartirish**  
🕐 Qachon aytiladi: Do'kon qarzida summa xato bo'lsa.  
🎙 Namuna: _«Akfaga yozilgan 3 mln 200 mingni 2 mln 800 mingga o'zgartir»_  
➡️ Nima bo'ladi: Yozuv topiladi → karta → «✅ Tasdiqlash».

**🗑 Qarz yozuvini o'chirish**  
🕐 Qachon aytiladi: Do'kon qarzi ikki marta yoki xato yozilgan bo'lsa.  
🎙 Namuna: _«Akfaning 500 minglik yozuvini o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → qarz qayta hisoblanadi.

💡 Google Sheets ichida qo'lda o'chirilgan yoki o'zgartirilgan qatorni bot o'zi solishtirib oladi.

### ⚙️ Til & Boshqaruv

**🌐 Tilni o'zgartirish**  
🕐 Qachon aytiladi: Bot boshqa tilda gapirishini xohlasangiz.  
🎙 Namuna: _«Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»_  
➡️ Nima bo'ladi: Til darhol almashadi.

**🎤 Shu qo'llanma**  
🕐 Qachon aytiladi: Nima deyishni unutsangiz.  
🎙 Namuna: _«Nima deya olaman?»_  
➡️ Nima bo'ladi: Shu oyna ochiladi.

## 📦 Sklad nazoratchisi (Skladchi)

### ➕ Kirim & Qarz

**➕ Kirim**  
🕐 Qachon aytiladi: Omborga mol kelganda.  
🎙 Namuna: _«Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»_  
➡️ Nima bo'ladi: Karta chiqadi. Nom noaniq bo'lsa «Shuni nazarda tutdingizmi?», yangi mol bo'lsa «➕ Yangi mahsulot» chiqadi → do'kon aytilmagan bo'lsa do'kon tugmalari → «💳 Qarzga» yoki «✅ To'langan» → saqlanadi va qoldiq oshadi → 30 soniya «↩️ Bekor qilish». Narx aytilmasa oxirgi narx olinadi. Kartadagi summani tekshiring.

**💳 Qarzga kirim**  
🕐 Qachon aytiladi: Mol puli hali berilmagan bo'lsa.  
🎙 Namuna: _«Mobaksdan 20 ta petlya keldi, 500 ming»_  
➡️ Nima bo'ladi: Kartada «💳 Qarzga» → «Qarz kimga yoziladi?» → Асил yoki «➕ Yangi nom» → shu zahoti saqlanadi: kirim va do'kon qarzi.

**✅ To'langan kirim**  
🕐 Qachon aytiladi: Mol puli berilgan bo'lsa.  
🎙 Namuna: _«10 ta samorez keldi, 80 ming»_  
➡️ Nima bo'ladi: Do'konni tanlaysiz → «✅ To'langan» → «💳 Karta» yoki «💵 Naqd» → «Pulni kim berdi?»: З-З-М, Асил yoki «➕ Yangi» → faqat kirim yoziladi, qarz yozilmaydi.

**➕ Yangi do'kon**  
🕐 Qachon aytiladi: Do'kon ro'yxatda yo'q bo'lsa.  
🎙 Namuna: _«Anvar Dekordan 5 ta petlya keldi, 100 ming»_  
➡️ Nima bo'ladi: Nomini aytsangiz, kartada o'sha nom turadi → to'lov turini tanlaysiz. Do'konni aytmasangiz, tugmalar ichidan «➕ Yangi do'kon» ni bosib nomini yozasiz.

**📦 Bir nechta mol kirimi**  
🕐 Qachon aytiladi: Birdan 2 va undan ko'p xil mol kelganda.  
🎙 Namuna: _«20 ta petlya garbati va 5 ta kromka keldi»_  
➡️ Nima bo'ladi: BITTA karta → noaniq qatorni tugma bilan tanlaysiz → do'kon → «💳 Qarzga» yoki «✅ To'langan» → oxirgi tanlovdan keyin hammasi saqlanadi → bitta chek va «↩️ Bekor qilish».

**🧾 Faqat qarz yozish**  
🕐 Qachon aytiladi: Do'konda summa bilan qarzga olganingizda.  
🎙 Namuna: _«Mobaksdan 2 million qarzga»_  
➡️ Nima bo'ladi: Karta → «💳 Qarzga» → qarz kimga yozilishini tanlaysiz → do'kon qarziga yoziladi.

**💵 Naqd edi**  
🕐 Qachon aytiladi: Kirim qarzga yozilib qolgan, aslida puli berilgan bo'lsa.  
🎙 Namuna: _«Mobaks petlyasi naqdga olingan»_  
➡️ Nima bo'ladi: Ochiq kartada qarz olib tashlanadi. Yozib bo'lingan bo'lsa kirim qoladi, qarz yozuvi o'chadi (tasdiqlash bilan).

**🏪 Do'konni tuzatish**  
🕐 Qachon aytiladi: Kartada do'kon noto'g'ri chiqsa.  
🎙 Namuna: _«Yo'q, Mobaksga o'zgartir»_  
➡️ Nima bo'ladi: Ochiq kartada faqat do'kon almashadi (yoki «🏪 Do'konni o'zgartirish» tugmasi); mol, soni va narxi qoladi.

💡 Boshqa kun bo'lsa sanasini ham ayting: «20-dekabrda 10 ta petlya keldi». Kelajak sana yozilmaydi.

### ➖ Chiqim

**➖ Chiqim**  
🕐 Qachon aytiladi: Ustaga material berganda.  
🎙 Namuna: _«Dilmurod akaga 5 ta petlya berdim»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → chiqim yoziladi, qoldiq kamayadi → 30 soniya «↩️ Bekor qilish».

**📦 Bir nechta mol chiqimi**  
🕐 Qachon aytiladi: Bir ustaga birdan bir necha xil mol berganda.  
🎙 Namuna: _«Dilmurod akaga 8 ta petlya garbati, 8 ta petlya pryamoy, 2 ta petlya polugarbatiy berdim»_  
➡️ Nima bo'ladi: BITTA karta → faqat noaniq molning hamma turlari tugma bo'ladi (usta aytilmasa ustani ham tanlaysiz) → «✅ Hammasini saqlash» → bitta chek va «↩️ Bekor qilish».

💡 Omborda borligidan ko'p chiqim qilib bo'lmaydi.

### 📦 Ombor & Qoldiq

**🔎 Qoldiq**  
🕐 Qachon aytiladi: Omborda nechta qolganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Petlya qoldig'i qancha?»_  
➡️ Nima bo'ladi: Qoldiq darhol javob bo'lib keladi. Hech narsa yozilmaydi.

**⚠️ Tanqis mahsulotlar**  
🕐 Qachon aytiladi: Nima tugayotganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Tanqis mahsulotlar»_  
➡️ Nima bo'ladi: Minimal qoldiqqa yetib qolgan mollar ro'yxati keladi.

**📄 Tanqislar PDF**  
🕐 Qachon aytiladi: Ro'yxatni birovga yuborish kerak bo'lsa.  
🎙 Namuna: _«Tanqislarni PDF qilib ber»_  
➡️ Nima bo'ladi: PDF fayl darhol keladi, uni Bossga yoki do'konga uzatasiz.

**📄 Hamma qoldiqlar PDF**  
🕐 Qachon aytiladi: Butun ombor ro'yxati kerak bo'lsa.  
🎙 Namuna: _«Hamma qoldiqlarni PDF qilib ber»_  
➡️ Nima bo'ladi: PDF fayl darhol keladi.

**🗂 Bo'lim bo'yicha**  
🕐 Qachon aytiladi: Bir turdagi mollarni ko'rmoqchi bo'lsangiz.  
🎙 Namuna: _«Furnitura bo'limida nima bor?»_  
➡️ Nima bo'ladi: Shu kategoriyadagi mollar va qoldiqlari keladi.

**💰 Ombor qiymati**  
🕐 Qachon aytiladi: Ombordagi mol qancha pulligini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Ombordagi tovar qiymati qancha?»_  
➡️ Nima bo'ladi: Jami summa va kategoriyalar bo'yicha javob.

**🏷 Narxsiz kirimlar**  
🕐 Qachon aytiladi: Narxi yozilmagan kirimlarni topish.  
🎙 Namuna: _«Narxi yo'q kirimlar»_  
➡️ Nima bo'ladi: Sana, mol va do'kon bilan ro'yxat keladi.

**🔄 Nima keldi, nima ketdi**  
🕐 Qachon aytiladi: Bir davrdagi harakatni bilish.  
🎙 Namuna: _«Shu hafta nima keldi, nima ketdi?»_  
➡️ Nima bo'ladi: Soni, summasi va eng ko'p yurgan mollar.

**👷 Usta nima oldi**  
🕐 Qachon aytiladi: Ustaga berilgan mollarni bilish.  
🎙 Namuna: _«Shavkat usta nima oldi?»_  
➡️ Nima bo'ladi: Oxirgi chiqimlar sanasi bilan keladi.

**🆕 Yangi qo'shilganlar**  
🕐 Qachon aytiladi: Yaqinda qaysi mol qo'shilganini bilish.  
🎙 Namuna: _«Shu oy qaysi yangi mahsulotlar qo'shildi?»_  
➡️ Nima bo'ladi: Kim, qachon qo'shgani bilan ro'yxat.

💡 Ro'yxat 10 tadan uzun bo'lsa sahifalab chiqadi, ostida PDF va CSV tugmalari bor.

### 🏷 Mahsulotlar

**➕ Yangi mahsulot**  
🕐 Qachon aytiladi: Omborda yo'q yangi mol paydo bo'lsa.  
🎙 Namuna: _«Yangi mahsulot: gazlift 100, dona, minimal 20»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → katalogga qo'shiladi.

**✏️ Nomni o'zgartirish**  
🕐 Qachon aytiladi: Mol nomi noto'g'ri yozilgan bo'lsa.  
🎙 Namuna: _«Gazlift 100 nomini gazlift 120 ga o'zgartir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → tanlangan tilingizdagi nom o'zgaradi.

**⚙️ Birlik, kategoriya, minimum**  
🕐 Qachon aytiladi: Mol ma'lumotini to'g'rilash.  
🎙 Namuna: _«Petlya minimal qoldig'i 20»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → yangilanadi.

**💵 Narx qo'yish**  
🕐 Qachon aytiladi: Narxsiz kirimga narx berish.  
🎙 Namuna: _«Petlya narxi 5000»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → narx yoziladi, jami summa hisoblanadi.

**⚖️ Qoldiqni to'g'rilash**  
🕐 Qachon aytiladi: Sanaganda son boshqacha chiqsa.  
🎙 Namuna: _«Petlya qoldig'ini 50 qil»_  
➡️ Nima bo'ladi: Karta (eski va yangi son) → «✅ Tasdiqlash» → 30 soniya «↩️ Bekor qilish».

**🗑 Mahsulotni o'chirish**  
🕐 Qachon aytiladi: Mol endi kerak bo'lmasa.  
🎙 Namuna: _«Gazlift 100 mahsulotini o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → katalogdan o'chadi.

**🏷 Yangi kategoriya**  
🕐 Qachon aytiladi: Yangi bo'lim kerak bo'lsa.  
🎙 Namuna: _«Yangi kategoriya: Bo'yoqlar»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → menyu va hisobotlarda ko'rinadi.

**🏷 Kategoriyani o'zgartirish**  
🕐 Qachon aytiladi: Bo'lim nomini almashtirish yoki o'chirish.  
🎙 Namuna: _«Bo'yoqlar kategoriyasini Lok bo'yoq deb o'zgartir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash». Ichida mol bor bo'lim o'chmaydi.

**📒 Usta va birliklar**  
🕐 Qachon aytiladi: Yangi usta yoki o'lchov birligi kerak bo'lsa.  
🎙 Namuna: _«Yangi usta Karim qo'sh»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → ro'yxatga yoziladi.

### 🥗 Xarajatlar

**🥗 Oziq-ovqat**  
🕐 Qachon aytiladi: Tushlik, non yoki bozorlik qilinganda.  
🎙 Namuna: _«Bugun oziq-ovqat 150 ming»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → kun xarajatiga qo'shiladi va oziq-ovqat qarziga yoziladi → 30 soniya «↩️ Bekor qilish».

**📋 Oziq-ovqat yozuvlari**  
🕐 Qachon aytiladi: Bugun nimalar yozilganini ko'rish.  
🎙 Namuna: _«Bugungi oziq-ovqat xaridlari»_  
➡️ Nima bo'ladi: Har bir xarid vaqti va summasi bilan keladi.

**✏️ Oziq-ovqatni tuzatish**  
🕐 Qachon aytiladi: Summa xato yozilgan bo'lsa.  
🎙 Namuna: _«150 minglik oziq-ovqatni 120 ming qil»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → xarajat, qarz va balans birga yangilanadi.

**📤 Bossga yuborish**  
🕐 Qachon aytiladi: Kunlik ovqat xarajatini yuborish.  
🎙 Namuna: _«Oziq-ovqatni bossga yubor»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → Bossga ketadi (kuniga bir marta).

**🧾 Boshqa xarajat**  
🕐 Qachon aytiladi: Benzin, svet, ta'mir kabi pul ketganda.  
🎙 Namuna: _«Benzinga 150 ming»_  
➡️ Nima bo'ladi: Karta (turi o'zi aniqlanadi) → «✅ Tasdiqlash» → boshqa xarajatlarga yoziladi → 30 soniya «↩️ Bekor qilish».

**📅 Oziq-ovqat jami**  
🕐 Qachon aytiladi: Hafta yoki oydagi ovqat pulini bilish.  
🎙 Namuna: _«Shu oy oziq-ovqat qancha?»_  
➡️ Nima bo'ladi: Jami va kunlar bo'yicha javob.

**📅 Boshqa xarajatlar jami**  
🕐 Qachon aytiladi: Hafta yoki oydagi xarajatni bilish.  
🎙 Namuna: _«Shu oy boshqa xarajatlar qancha?»_  
➡️ Nima bo'ladi: Jami va turlari bo'yicha javob.

💡 Summa aytganingizdek yoziladi: «450» — 450 so'm, bot qayta so'ramaydi. Ming so'm bo'lsa «450 ming» deng.

### 📊 Hisobotlar

**💵 Naqdga olinganlar**  
🕐 Qachon aytiladi: Davr bo'yicha naqd xaridlarni ko'rish.  
🎙 Namuna: _«1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat»_  
➡️ Nima bo'ladi: Jamlanma karta (filtr tugmalari bilan) → «📄 PDF yuklab olish» → Bossga uzatasiz.

**💳 Karta to'lovlari**  
🕐 Qachon aytiladi: Karta bilan to'langanlarni ko'rish.  
🎙 Namuna: _«Bu oydagi karta to'lovlari»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**📌 Qarzga yozilganlar**  
🕐 Qachon aytiladi: Kimning nomiga qancha qarz yozilganini ko'rish.  
🎙 Namuna: _«Asilga yozilgan qarzlar»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

**👤 Odam bo'yicha**  
🕐 Qachon aytiladi: Bir kishi pul bergan xaridlarni ko'rish.  
🎙 Namuna: _«ZZM naqdga olgan narsalar»_  
➡️ Nima bo'ladi: Jamlanma karta → «📄 PDF yuklab olish».

### 📝 Yo'qlama & Ishchilar

**📋 Hammaning yo'qlamasi**  
🕐 Qachon aytiladi: Ertalab davomat qilganda.  
🎙 Namuna: _«Bugun hamma keldi, faqat Sardor kelmadi»_  
➡️ Nima bo'ladi: Ro'yxat 🟢 va 🔴 bilan chiqadi → «✅ Tasdiqlash» → yo'qlama jadvaliga yoziladi.

**📝 Bitta ishchi**  
🕐 Qachon aytiladi: Bir kishining belgisini qo'yish yoki tuzatish.  
🎙 Namuna: _«Behruz 21-dekabrda keldi»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → 30 soniya «↩️ Bekor qilish».

**🌴 Dam kunlari**  
🕐 Qachon aytiladi: Bayram yoki ishlamaydigan kun.  
🎙 Namuna: _«28-dekabrdan 31-dekabrgacha dam»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → kunlar qizil bo'ladi, ushlanma yozilmaydi.

**➕ Yangi ishchi**  
🕐 Qachon aytiladi: Yangi odam ishga kelganda.  
🎙 Namuna: _«Yangi ishchi Behruz, oyligi 2 mln»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy jadvaliga qo'shiladi.

**➖ Ishchini chiqarish**  
🕐 Qachon aytiladi: Ishchi ketganda.  
🎙 Namuna: _«Sardorni ro'yxatdan o'chir»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy ro'yxatidan chiqadi, eski oylar o'zgarmaydi.

**✏️ Oylik maoshni o'zgartirish**  
🕐 Qachon aytiladi: Oylik o'zgarganda.  
🎙 Namuna: _«Behruz oyligini 2 500 000 qil»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → joriy oy maoshi o'zgaradi.

💡 Bugungi yo'qlamani ko'rish uchun «📝 Yo'qlama» tugmasini bosing.

### ✏️ Tahrirlash / O'chirish

**✏️ Yozuvni o'zgartirish**  
🕐 Qachon aytiladi: Miqdor, narx yoki sana xato bo'lsa.  
🎙 Namuna: _«Kecha qilingan chiqimni o'zgartir: petlya 5 emas, 8 ta»_  
➡️ Nima bo'ladi: Bot yozuvni topadi → karta (eski va yangi) → «✅ Tasdiqlash» → botda va Google Sheets'da birga yangilanadi.

**🗑 Yozuvni o'chirish**  
🕐 Qachon aytiladi: Xato kiritilgan kirim yoki chiqim.  
🎙 Namuna: _«Bugungi Kupe mexanizm kirimini o'chir»_  
➡️ Nima bo'ladi: Avval bugungi yozuv topiladi; bir nechta bo'lsa tugmadan tanlaysiz → «✅ Tasdiqlash» → qoldiq qayta hisoblanadi, bog'langan do'kon qarzi ham qaytariladi.

💡 Google Sheets ichida qo'lda o'chirilgan yoki o'zgartirilgan qatorni bot o'zi solishtirib oladi.

### ⚙️ Til & Boshqaruv

**🌐 Tilni o'zgartirish**  
🕐 Qachon aytiladi: Bot boshqa tilda gapirishini xohlasangiz.  
🎙 Namuna: _«Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»_  
➡️ Nima bo'ladi: Til darhol almashadi.

**🎤 Shu qo'llanma**  
🕐 Qachon aytiladi: Nima deyishni unutsangiz.  
🎙 Namuna: _«Nima deya olaman?»_  
➡️ Nima bo'ladi: Shu oyna ochiladi.

## 🧰 Usta

### ➖ Chiqim

**➖ Mol olish**  
🕐 Qachon aytiladi: Ombordan mol olganingizda.  
🎙 Namuna: _«2 ta petlya oldim»_  
➡️ Nima bo'ladi: Karta → «✅ Tasdiqlash» → o'z nomingizga chiqim yoziladi → 30 soniya «↩️ Bekor qilish».

**📦 Bir nechta mol olish**  
🕐 Qachon aytiladi: Birdan bir necha xil mol olganingizda.  
🎙 Namuna: _«8 ta petlya garbati va 2 ta kromka oldim»_  
➡️ Nima bo'ladi: BITTA karta → noaniq molni tugma bilan tanlaysiz → «✅ Hammasini saqlash» → bitta chek va «↩️ Bekor qilish».

💡 Omborda borligidan ko'p chiqim qilib bo'lmaydi.

### 📦 Ombor & Qoldiq

**🔎 Qoldiq**  
🕐 Qachon aytiladi: Omborda nechta qolganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Petlya qoldig'i qancha?»_  
➡️ Nima bo'ladi: Qoldiq darhol javob bo'lib keladi. Hech narsa yozilmaydi.

**⚠️ Tanqis mahsulotlar**  
🕐 Qachon aytiladi: Nima tugayotganini bilmoqchi bo'lsangiz.  
🎙 Namuna: _«Tanqis mahsulotlar»_  
➡️ Nima bo'ladi: Minimal qoldiqqa yetib qolgan mollar ro'yxati keladi.

**🗂 Bo'lim bo'yicha**  
🕐 Qachon aytiladi: Bir turdagi mollarni ko'rmoqchi bo'lsangiz.  
🎙 Namuna: _«Furnitura bo'limida nima bor?»_  
➡️ Nima bo'ladi: Shu kategoriyadagi mollar va qoldiqlari keladi.

💡 Narxlar sizga ko'rsatilmaydi.

### ⚙️ Til & Boshqaruv

**🌐 Tilni o'zgartirish**  
🕐 Qachon aytiladi: Bot boshqa tilda gapirishini xohlasangiz.  
🎙 Namuna: _«Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»_  
➡️ Nima bo'ladi: Til darhol almashadi.

**🎤 Shu qo'llanma**  
🕐 Qachon aytiladi: Nima deyishni unutsangiz.  
🎙 Namuna: _«Nima deya olaman?»_  
➡️ Nima bo'ladi: Shu oyna ochiladi.

## Texnik eslatmalar (Admin)

**Yil varaqlari.** «Приход», «Расход», «Остатки и Расходы», «Прочие расходы», «Долги магазинам», «Баланс магазинов»
har yil uchun alohida («Приход 2026» ...); «Справочник» umumiy. 1-yanvar 00:05 da Bossga yillik PDF boradi, yangi yil
varaqlari yaratiladi, eskilari yashiriladi (o'chirilmaydi). Yangi yilga faqat qoldig'i > 0 va narxi > 0 mollar o'tadi.

**Qarz sikllari.** Qisman to'lovda qator sariq («🟡 Частичная оплата»); qarz to'liq yopilsa sikl qatorlari yashil
(«✅ Закрыт»). Yopilgan qarzning to'lov yozuvi o'chirilsa yoki kamaytirilsa, sikl qayta ochiladi.

**Справочник ustunlari:** `Ед. изм. | Мастера | Ответственные | Наименование товара (RU) | Наименование (UZ Lotin) |
Наименование (UZ Кирилл) | Поставщики`.

**Sozlamalar (.env):**

| O'zgaruvchi | Standart | Izoh |
|---|---|---|
| `GEMINI_API_KEY` | — | https://aistudio.google.com/apikey (kalit bo'lmasa AI o'chiq) |
| `GEMINI_PRIMARY_MODEL` | `gemini-3.5-flash` | `GEMINI_MODEL` berilgan bo'lsa — o'sha |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | Asosiy model 429 / 503 / 404 bersa — shu model |
| `UNDO_SECONDS` | `30` | «↩️ Bekor qilish» tugmasi muddati (10–60 soniya) |
