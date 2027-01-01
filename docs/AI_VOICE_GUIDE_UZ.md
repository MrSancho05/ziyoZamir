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

- **«🎤 Ovozli buyruqlar»** tugmasi, `/voice_help` yoki «Nima deya olaman?» — qo'llanma ochiladi.

- Bosh ekranda faqat bo'lim tugmalari bor. Har sahifada ko'pi bilan 3 ta namuna.

- Mikrofonni bosib gapiring yoki yozing. Uzatilgan ovoz va audio fayl ham ishlaydi.

- **Ovoz o'zi hech narsa yozmaydi.** Yozuv tugma bosilgandan keyin saqlanadi.

- Menyu ochiq bo'lsa, ovozli buyruq uni yopadi.

- Tillar: o'zbek (lotin), ўзбек (кирилл), русский.

- «450» — 450 so'm. Ming bo'lsa «450 ming» deng.

- Saqlangandan keyin 30 soniya ichida «↩️ Bekor qilish» mumkin.

## Bossga xabar

| Holat | Bossga qachon boradi |
|---|---|
| Ovoz / matn bilan **bitta** kirim, chiqim, xarajat yoki qarz | 20:00 kechki hisobotda |
| Kartada «🔔 Bossga yuborish» bosilsa | darhol |
| «Bossga yuborma» deyilsa | umuman bormaydi |
| Bir nechta chiqim bitta karta bilan | darhol, bitta xabar |

## 👤 Admin

### ➕ Kirim

**1. ➕ Kirim**  
_Namuna:_ «Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»  
_Natija:_ Do'kon va to'lovni tanlaysiz, qoldiq oshadi.

**2. 💳 Qarzga kirim**  
_Namuna:_ «Mobaksdan 20 ta petlya keldi, 500 ming»  
_Natija:_ «💳 Qarzga», so'ng kimga yozilishini tanlaysiz.

**3. ✅ To'langan kirim**  
_Namuna:_ «10 ta samorez keldi, 80 ming»  
_Natija:_ «✅ To'langan», Karta yoki Naqd, kim to'lagani. Jurnalda 🟢 Оплачено.

**4. ➕ Yangi do'kon**  
_Namuna:_ «Anvar Dekordan 5 ta petlya keldi, 100 ming»  
_Natija:_ Nomi kartada chiqadi yoki «➕ Yangi do'kon» ni bosasiz.

**5. 📦 Bir nechta mol kirimi**  
_Namuna:_ «20 ta petlya garbati va 5 ta kromka keldi»  
_Natija:_ Hammasi bitta kartada, bitta chek bo'ladi.

**6. 🧾 Faqat qarz yozish**  
_Namuna:_ «Mobaksdan 2 million qarzga»  
_Natija:_ «💳 Qarzga» dan so'ng do'kon qarziga yoziladi.

**7. 💵 Naqd edi**  
_Namuna:_ «Mobaks petlyasi naqdga olingan»  
_Natija:_ Qarz olib tashlanadi, kirim qoladi.

**8. 🏪 Do'konni tuzatish**  
_Namuna:_ «Yo'q, Mobaksga o'zgartir»  
_Natija:_ Ochiq kartada faqat do'kon almashadi.

### ➖ Chiqim

**1. ➖ Chiqim**  
_Namuna:_ «Dilmurod akaga 5 ta petlya berdim»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qoldiq kamayadi.

**2. 📦 Bir nechta mol chiqimi**  
_Namuna:_ «Dilmurod akaga 8 ta petlya garbati, 2 ta petlya pryamoy berdim»  
_Natija:_ Bitta karta: «✅ Hammasini saqlash» ni bosasiz.

### 📦 Ombor

**1. 🔎 Qoldiq**  
_Namuna:_ «Petlya qoldig'i qancha?»  
_Natija:_ Nechta qolgani darhol aytiladi.

**2. 📦 Mahsulot ma'lumoti**  
_Namuna:_ «Petlya pryamoy haqida ma'lumot»  
_Natija:_ Qoldiq, oxirgi narx, sana va do'kon chiqadi.

**3. 💵 Oxirgi narx**  
_Namuna:_ «Petlya pryamoy oxirgi narxi qancha?»  
_Natija:_ Oxirgi narx sanasi va do'koni bilan aytiladi.

**4. 🧾 Tovar kirimlari**  
_Namuna:_ «Petlya kirimlari va narxlarini ko'rsat»  
_Natija:_ Faqat shu tovar, 5 tadan sahifada chiqadi.

**5. ⚠️ Tanqis mahsulotlar**  
_Namuna:_ «Tanqis mahsulotlar»  
_Natija:_ Tugayotgan mollar ro'yxati keladi.

**6. 📄 Tanqislar PDF**  
_Namuna:_ «Tanqislarni PDF qilib ber»  
_Natija:_ PDF fayl darhol keladi.

**7. 📄 Hamma qoldiqlar PDF**  
_Namuna:_ «Hamma qoldiqlarni PDF qilib ber»  
_Natija:_ Butun ombor PDF bo'lib keladi.

**8. 🗂 Bo'lim bo'yicha**  
_Namuna:_ «Furnitura bo'limida nima bor?»  
_Natija:_ Shu bo'limdagi mollar va qoldiqlari chiqadi.

**9. 💰 Ombor qiymati**  
_Namuna:_ «Ombordagi tovar qiymati qancha?»  
_Natija:_ Jami pul qiymati chiqadi.

**10. 🏷 Narxsiz kirimlar**  
_Namuna:_ «Narxi yo'q kirimlar»  
_Natija:_ Narxi yozilmagan kirimlar ro'yxati chiqadi.

**11. 🔄 Kirim va chiqim harakati**  
_Namuna:_ «Shu hafta nima keldi, nima ketdi?»  
_Natija:_ Soni, summasi va ko'p yurgan mollar chiqadi.

**12. 👷 Usta nima oldi**  
_Namuna:_ «Shavkat usta nima oldi?»  
_Natija:_ Oxirgi olganlari sanasi bilan chiqadi.

**13. 🆕 Yangi qo'shilganlar**  
_Namuna:_ «Shu oy qaysi yangi mahsulotlar qo'shildi?»  
_Natija:_ Kim va qachon qo'shgani chiqadi.

### 🏷 Mahsulotlar

**1. ➕ Yangi mahsulot**  
_Namuna:_ «Yangi mahsulot: gazlift 100, dona, minimal 20»  
_Natija:_ «✅ Tasdiqlash» dan so'ng katalogga qo'shiladi.

**2. ✏️ Nomni o'zgartirish**  
_Namuna:_ «Gazlift 100 nomini gazlift 120 ga o'zgartir»  
_Natija:_ Tanlangan tildagi nom o'zgaradi.

**3. ⚙️ Mahsulot ma'lumoti**  
_Namuna:_ «Petlya minimal qoldig'i 20»  
_Natija:_ Birlik, bo'lim yoki minimum yangilanadi.

**4. 💵 Narx qo'yish**  
_Namuna:_ «Petlya narxi 5000»  
_Natija:_ Narxsiz kirimga narx yoziladi.

**5. ⚖️ Qoldiqni to'g'rilash**  
_Namuna:_ «Petlya qoldig'ini 50 qil»  
_Natija:_ Eski va yangi sonni ko'rib tasdiqlaysiz.

**6. 🗑 Mahsulotni o'chirish**  
_Namuna:_ «Gazlift 100 mahsulotini o'chir»  
_Natija:_ «✅ Tasdiqlash» dan so'ng katalogdan o'chadi.

**7. 🏷 Yangi kategoriya**  
_Namuna:_ «Yangi kategoriya: Bo'yoqlar»  
_Natija:_ Menyu va hisobotlarda ko'rinadi.

**8. 🏷 Kategoriyani o'zgartirish**  
_Namuna:_ «Bo'yoqlar kategoriyasini Lok bo'yoq deb o'zgartir»  
_Natija:_ Nomi o'zgaradi. Ichida mol bo'lsa o'chmaydi.

**9. 📒 Usta va birliklar**  
_Namuna:_ «Yangi usta Karim qo'sh»  
_Natija:_ «✅ Tasdiqlash» dan so'ng ro'yxatga yoziladi.

### 🥗 Xarajatlar

**1. 🥗 Oziq-ovqat**  
_Namuna:_ «Bugun oziq-ovqat 150 ming»  
_Natija:_ «✅ Tasdiqlash» dan so'ng kun xarajatiga qo'shiladi.

**2. 📋 Oziq-ovqat yozuvlari**  
_Namuna:_ «Bugungi oziq-ovqat xaridlari»  
_Natija:_ Har bir xarid vaqti va summasi chiqadi.

**3. ✏️ Oziq-ovqatni tuzatish**  
_Namuna:_ «150 minglik oziq-ovqatni 120 ming qil»  
_Natija:_ Xarajat va qarz birga yangilanadi.

**4. 📤 Bossga yuborish**  
_Namuna:_ «Oziq-ovqatni bossga yubor»  
_Natija:_ Bossga kuniga bir marta ketadi.

**5. 🧾 Boshqa xarajat**  
_Namuna:_ «Benzinga 150 ming»  
_Natija:_ Turi o'zi aniqlanib, xarajatga yoziladi.

### 🏪 Do'konlar

**1. 💰 Barcha qarzlar**  
_Namuna:_ «Do'konlarga qancha qarzimiz bor?»  
_Natija:_ Har bir do'kon bo'yicha qarz chiqadi.

**2. 🏪 Bitta do'kon qarzi**  
_Namuna:_ «Furnimaks qarzi qancha?»  
_Natija:_ Qolgan qarz va tarixi chiqadi.

**3. 📄 Hisob varaqasi PDF**  
_Namuna:_ «Akfa hisobini PDF qilib ber»  
_Natija:_ Oxirgi yopilgandan keyingi hisob PDF keladi.

**4. ✅ Qarz to'lash**  
_Namuna:_ «Mobaksga 500 ming to'landi»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qarz kamayadi.

**5. ☝️ Shuning qarzini yopish**  
_Namuna:_ «Shuning 500 mingini yop»  
_Natija:_ Hozirgina so'ralgan do'konga to'lanadi.

**6. 🔒 To'liq yopish**  
_Namuna:_ «Mobaks yopildi»  
_Natija:_ Do'kon qarzi nol bo'ladi.

**7. 📅 Bir oyni yopish**  
_Namuna:_ «Akfaning noyabr oyi qarzini yop»  
_Natija:_ Faqat shu oy yopiladi.

**8. ➖ Bir oydan tashqari yopish**  
_Namuna:_ «Akfaning dekabrdan tashqari hamma qarzini yop»  
_Natija:_ Aytilgan oy qoladi, qolgani yopiladi.

**9. 🔐 Hamma do'konni yopish**  
_Namuna:_ «Hamma do'konlar qarzini yop»  
_Natija:_ Bitta kartada summalar va jami chiqadi, tasdiqlaysiz.

**10. 📑 Oylik qarz PDF**  
_Namuna:_ «Noyabr oyi qarz hisobotini Bossga yubor»  
_Natija:_ «✅ Tasdiqlash» dan so'ng PDF Bossga ketadi.

**11. ➕ Do'kon qo'shish**  
_Namuna:_ «Yangi do'kon Anvar Dekor qo'sh»  
_Natija:_ Ro'yxatga qarzi nol bilan qo'shiladi.

**12. ✏️ Do'kon nomini o'zgartirish**  
_Namuna:_ «Mobaks nomini Mobax deb o'zgartir»  
_Natija:_ Hamma varaqlarda o'zgaradi.

**13. 🗑 Do'konni o'chirish**  
_Namuna:_ «Anvar Dekor do'konini o'chir»  
_Natija:_ Qarzi bo'lsa ogohlantiradi.

### 📊 Hisobotlar

**1. 📊 Umumiy hisobot**  
_Namuna:_ «Dekabr oyi hisoboti»  
_Natija:_ Kirim, chiqim, xarajat va qarz chiqadi.

**2. 📅 Kunlik kirim**  
_Namuna:_ «29-dekabr kirimlarini ko'rsat»  
_Natija:_ Har qatorda Qarzga, Naqdga yoki Kartaga deb yoziladi.

**3. 📌 Kun bo'yicha qarz**  
_Namuna:_ «29-dekabr qarzga olinganlar»  
_Natija:_ O'sha kunda qarzga olingan mollar chiqadi.

**4. ❓ Qanday olingan**  
_Namuna:_ «29-dekabr naqdga olinganmi?»  
_Natija:_ Bazadagi aniq javob: naqd, karta yoki qarz.

**5. 💵 Naqdga olinganlar**  
_Namuna:_ «1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat»  
_Natija:_ 5 tadan sahifada, «📄 PDF» tugmasi bilan.

**6. 💳 Karta to'lovlari**  
_Namuna:_ «Bu oydagi karta to'lovlari»  
_Natija:_ Saralash uchun «🔎 Filtr» tugmasini bosing.

**7. 📌 Qarzga yozilganlar**  
_Namuna:_ «Asilga yozilgan qarzlar»  
_Natija:_ Shu odamga yozilgan qarzlar chiqadi.

**8. 👤 Odam bo'yicha**  
_Namuna:_ «ZZM naqdga olgan narsalar»  
_Natija:_ Shu odam pul bergan xaridlar chiqadi.

**9. 📅 Yillarni solishtirish**  
_Namuna:_ «O'tgan yilga nisbatan qanday?»  
_Natija:_ Ikki yil raqamlari yonma-yon chiqadi.

**10. 💡 Maslahat**  
_Namuna:_ «Biznes bo'yicha maslahat ber»  
_Natija:_ Qisqa tavsiyalar keladi.

**11. 🕵️ Kim kiritdi**  
_Namuna:_ «Petlya chiqimini kim yozgan?»  
_Natija:_ Ism va vaqt ko'rsatiladi.

**12. 🧾 Xodim nima kiritdi**  
_Namuna:_ «Ulug'bek nimalar kiritgan?»  
_Natija:_ Oxirgi yozuvlari chiqadi.

**13. 📊 Jonli Dashboard**  
_Namuna:_ «Dashboardni och»  
_Natija:_ Tugma keladi, bossangiz grafiklar ochiladi.

### 📝 Yo'qlama

**1. 📋 Hammaning yo'qlamasi**  
_Namuna:_ «Bugun hamma keldi, faqat Sardor kelmadi»  
_Natija:_ Ro'yxatni ko'rib tasdiqlaysiz.

**2. 📝 Bitta ishchi**  
_Namuna:_ «Behruz 21-dekabrda keldi»  
_Natija:_ «✅ Tasdiqlash» dan so'ng belgisi yoziladi.

**3. 🌴 Dam kunlari**  
_Namuna:_ «31-dekabrdan 4-yanvargacha dam olish kuni»  
_Natija:_ 31.12 – 03.01 dam, 04.01 ish. Bot jim turadi, ushlanma yo'q.

**4. 📅 Dam kunlari ro'yxati**  
_Namuna:_ «Dam olish kunlari ro'yxati»  
_Natija:_ Belgilangan kunlar va ishga chiqish sanasi.

**5. 🗑 Dam kunini bekor qilish**  
_Namuna:_ «2-yanvar dam kunini bekor qil»  
_Natija:_ «✅ Tasdiqlash» bosilsa, o'sha kun ish kuni bo'ladi.

**6. ➕ Yangi ishchi**  
_Namuna:_ «Yangi ishchi Behruz, oyligi 2 mln»  
_Natija:_ Joriy oy jadvaliga qo'shiladi.

**7. ➖ Ishchini chiqarish**  
_Namuna:_ «Sardorni ro'yxatdan o'chir»  
_Natija:_ Joriy oydan chiqadi, eski oylar qoladi.

**8. ✏️ Oylik maosh**  
_Namuna:_ «Behruz oyligini 2 500 000 qil»  
_Natija:_ Joriy oy maoshi o'zgaradi.

**9. 💵 Maosh hisobi**  
_Namuna:_ «Shu oy maosh hisobi»  
_Natija:_ Kimga qancha berilishi chiqadi.

### ✏️ Tahrirlash

**1. ✏️ Yozuvni o'zgartirish**  
_Namuna:_ «Kecha qilingan chiqimni o'zgartir: petlya 5 emas, 8 ta»  
_Natija:_ Eski va yangisini ko'rib tasdiqlaysiz.

**2. 🗑 Yozuvni o'chirish**  
_Namuna:_ «Bugungi Kupe mexanizm kirimini o'chir»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qoldiq qayta hisoblanadi.

**3. ✏️ Qarz yozuvini o'zgartirish**  
_Namuna:_ «Akfaga yozilgan 3 mln 200 mingni 2 mln 800 mingga o'zgartir»  
_Natija:_ Yozuv topiladi, tasdiqlaysiz.

**4. 🗑 Qarz yozuvini o'chirish**  
_Namuna:_ «Akfaning 500 minglik yozuvini o'chir»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qarz qayta hisoblanadi.

### ⚙️ Boshqaruv

**1. 🌐 Tilni o'zgartirish**  
_Namuna:_ «Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»  
_Natija:_ Til darhol almashadi.

**2. 🎤 Shu qo'llanma**  
_Namuna:_ «Nima deya olaman?»  
_Natija:_ Shu oyna ochiladi.

**3. 👥 Foydalanuvchi va rol**  
_Namuna:_ «Alisherni sklad nazoratchisi qilib tasdiqla»  
_Natija:_ «✅ Tasdiqlash» dan so'ng ruxsat beriladi.

**4. 📅 Yangi yilga o'tish**  
_Namuna:_ «Yangi yilga o'tkaz»  
_Natija:_ Eski yil arxivlanadi, qoldiqlar o'tadi.

**5. 🔄 Qarzlarni solishtirish**  
_Namuna:_ «Qarzlarni sinxronla»  
_Natija:_ O'zgarishlarni ko'rib tasdiqlaysiz.

## 📈 Boss

### 📊 Hisobotlar

**1. 📊 Umumiy hisobot**  
_Namuna:_ «Dekabr oyi hisoboti»  
_Natija:_ Kirim, chiqim, xarajat va qarz chiqadi.

**2. 📅 Kunlik kirim**  
_Namuna:_ «29-dekabr kirimlarini ko'rsat»  
_Natija:_ Har qatorda Qarzga, Naqdga yoki Kartaga deb yoziladi.

**3. 📌 Kun bo'yicha qarz**  
_Namuna:_ «29-dekabr qarzga olinganlar»  
_Natija:_ O'sha kunda qarzga olingan mollar chiqadi.

**4. ❓ Qanday olingan**  
_Namuna:_ «29-dekabr naqdga olinganmi?»  
_Natija:_ Bazadagi aniq javob: naqd, karta yoki qarz.

**5. 💵 Naqdga olinganlar**  
_Namuna:_ «1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat»  
_Natija:_ 5 tadan sahifada, «📄 PDF» tugmasi bilan.

**6. 💳 Karta to'lovlari**  
_Namuna:_ «Bu oydagi karta to'lovlari»  
_Natija:_ Saralash uchun «🔎 Filtr» tugmasini bosing.

**7. 📌 Qarzga yozilganlar**  
_Namuna:_ «Asilga yozilgan qarzlar»  
_Natija:_ Shu odamga yozilgan qarzlar chiqadi.

**8. 👤 Odam bo'yicha**  
_Namuna:_ «ZZM naqdga olgan narsalar»  
_Natija:_ Shu odam pul bergan xaridlar chiqadi.

**9. 📅 Yillarni solishtirish**  
_Namuna:_ «O'tgan yilga nisbatan qanday?»  
_Natija:_ Ikki yil raqamlari yonma-yon chiqadi.

**10. 💡 Maslahat**  
_Namuna:_ «Biznes bo'yicha maslahat ber»  
_Natija:_ Qisqa tavsiyalar keladi.

**11. 🕵️ Kim kiritdi**  
_Namuna:_ «Petlya chiqimini kim yozgan?»  
_Natija:_ Ism va vaqt ko'rsatiladi.

**12. 🧾 Xodim nima kiritdi**  
_Namuna:_ «Ulug'bek nimalar kiritgan?»  
_Natija:_ Oxirgi yozuvlari chiqadi.

**13. 📊 Jonli Dashboard**  
_Namuna:_ «Dashboardni och»  
_Natija:_ Tugma keladi, bossangiz grafiklar ochiladi.

### 🏪 Do'konlar

**1. 💰 Barcha qarzlar**  
_Namuna:_ «Do'konlarga qancha qarzimiz bor?»  
_Natija:_ Har bir do'kon bo'yicha qarz chiqadi.

**2. 🏪 Bitta do'kon qarzi**  
_Namuna:_ «Furnimaks qarzi qancha?»  
_Natija:_ Qolgan qarz va tarixi chiqadi.

**3. 📄 Hisob varaqasi PDF**  
_Namuna:_ «Akfa hisobini PDF qilib ber»  
_Natija:_ Oxirgi yopilgandan keyingi hisob PDF keladi.

**4. ✅ Qarz to'lash**  
_Namuna:_ «Mobaksga 500 ming to'landi»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qarz kamayadi.

**5. ☝️ Shuning qarzini yopish**  
_Namuna:_ «Shuning 500 mingini yop»  
_Natija:_ Hozirgina so'ralgan do'konga to'lanadi.

**6. 🔒 To'liq yopish**  
_Namuna:_ «Mobaks yopildi»  
_Natija:_ Do'kon qarzi nol bo'ladi.

**7. 📅 Bir oyni yopish**  
_Namuna:_ «Akfaning noyabr oyi qarzini yop»  
_Natija:_ Faqat shu oy yopiladi.

**8. ➖ Bir oydan tashqari yopish**  
_Namuna:_ «Akfaning dekabrdan tashqari hamma qarzini yop»  
_Natija:_ Aytilgan oy qoladi, qolgani yopiladi.

**9. 🔐 Hamma do'konni yopish**  
_Namuna:_ «Hamma do'konlar qarzini yop»  
_Natija:_ Bitta kartada summalar va jami chiqadi, tasdiqlaysiz.

**10. 📑 Oylik qarz PDF**  
_Namuna:_ «Noyabr oyi qarz hisobotini Bossga yubor»  
_Natija:_ «✅ Tasdiqlash» dan so'ng PDF Bossga ketadi.

**11. ➕ Do'kon qo'shish**  
_Namuna:_ «Yangi do'kon Anvar Dekor qo'sh»  
_Natija:_ Ro'yxatga qarzi nol bilan qo'shiladi.

**12. ✏️ Do'kon nomini o'zgartirish**  
_Namuna:_ «Mobaks nomini Mobax deb o'zgartir»  
_Natija:_ Hamma varaqlarda o'zgaradi.

**13. 🗑 Do'konni o'chirish**  
_Namuna:_ «Anvar Dekor do'konini o'chir»  
_Natija:_ Qarzi bo'lsa ogohlantiradi.

### 📦 Ombor

**1. 🔎 Qoldiq**  
_Namuna:_ «Petlya qoldig'i qancha?»  
_Natija:_ Nechta qolgani darhol aytiladi.

**2. 📦 Mahsulot ma'lumoti**  
_Namuna:_ «Petlya pryamoy haqida ma'lumot»  
_Natija:_ Qoldiq, oxirgi narx, sana va do'kon chiqadi.

**3. 💵 Oxirgi narx**  
_Namuna:_ «Petlya pryamoy oxirgi narxi qancha?»  
_Natija:_ Oxirgi narx sanasi va do'koni bilan aytiladi.

**4. 🧾 Tovar kirimlari**  
_Namuna:_ «Petlya kirimlari va narxlarini ko'rsat»  
_Natija:_ Faqat shu tovar, 5 tadan sahifada chiqadi.

**5. ⚠️ Tanqis mahsulotlar**  
_Namuna:_ «Tanqis mahsulotlar»  
_Natija:_ Tugayotgan mollar ro'yxati keladi.

**6. 📄 Tanqislar PDF**  
_Namuna:_ «Tanqislarni PDF qilib ber»  
_Natija:_ PDF fayl darhol keladi.

**7. 📄 Hamma qoldiqlar PDF**  
_Namuna:_ «Hamma qoldiqlarni PDF qilib ber»  
_Natija:_ Butun ombor PDF bo'lib keladi.

**8. 🗂 Bo'lim bo'yicha**  
_Namuna:_ «Furnitura bo'limida nima bor?»  
_Natija:_ Shu bo'limdagi mollar va qoldiqlari chiqadi.

**9. 💰 Ombor qiymati**  
_Namuna:_ «Ombordagi tovar qiymati qancha?»  
_Natija:_ Jami pul qiymati chiqadi.

**10. 🏷 Narxsiz kirimlar**  
_Namuna:_ «Narxi yo'q kirimlar»  
_Natija:_ Narxi yozilmagan kirimlar ro'yxati chiqadi.

**11. 🔄 Kirim va chiqim harakati**  
_Namuna:_ «Shu hafta nima keldi, nima ketdi?»  
_Natija:_ Soni, summasi va ko'p yurgan mollar chiqadi.

**12. 👷 Usta nima oldi**  
_Namuna:_ «Shavkat usta nima oldi?»  
_Natija:_ Oxirgi olganlari sanasi bilan chiqadi.

**13. 🆕 Yangi qo'shilganlar**  
_Namuna:_ «Shu oy qaysi yangi mahsulotlar qo'shildi?»  
_Natija:_ Kim va qachon qo'shgani chiqadi.

### 🥗 Xarajatlar

**1. 🥗 Oziq-ovqat**  
_Namuna:_ «Bugun oziq-ovqat 150 ming»  
_Natija:_ «✅ Tasdiqlash» dan so'ng kun xarajatiga qo'shiladi.

**2. 📋 Oziq-ovqat yozuvlari**  
_Namuna:_ «Bugungi oziq-ovqat xaridlari»  
_Natija:_ Har bir xarid vaqti va summasi chiqadi.

**3. ✏️ Oziq-ovqatni tuzatish**  
_Namuna:_ «150 minglik oziq-ovqatni 120 ming qil»  
_Natija:_ Xarajat va qarz birga yangilanadi.

**4. 📤 Bossga yuborish**  
_Namuna:_ «Oziq-ovqatni bossga yubor»  
_Natija:_ Bossga kuniga bir marta ketadi.

**5. 📅 Oziq-ovqat jami**  
_Namuna:_ «Shu oy oziq-ovqat qancha?»  
_Natija:_ Jami va kunlar bo'yicha chiqadi.

**6. 📅 Boshqa xarajatlar jami**  
_Namuna:_ «Shu oy boshqa xarajatlar qancha?»  
_Natija:_ Jami va turlari bo'yicha chiqadi.

### 📝 Yo'qlama

**1. 👀 Yo'qlamani ko'rish**  
_Namuna:_ «Bugungi yo'qlamani ko'rsat»  
_Natija:_ Kim keldi, kim kelmadi chiqadi.

**2. 📅 Dam kunlari ro'yxati**  
_Namuna:_ «Dam olish kunlari ro'yxati»  
_Natija:_ Belgilangan kunlar va ishga chiqish sanasi.

**3. 💵 Maosh hisobi**  
_Namuna:_ «Shu oy maosh hisobi»  
_Natija:_ Kimga qancha berilishi chiqadi.

**4. ➕ Yangi ishchi**  
_Namuna:_ «Yangi ishchi Behruz, oyligi 2 mln»  
_Natija:_ Joriy oy jadvaliga qo'shiladi.

**5. ➖ Ishchini chiqarish**  
_Namuna:_ «Sardorni ro'yxatdan o'chir»  
_Natija:_ Joriy oydan chiqadi, eski oylar qoladi.

**6. ✏️ Oylik maosh**  
_Namuna:_ «Behruz oyligini 2 500 000 qil»  
_Natija:_ Joriy oy maoshi o'zgaradi.

### ➕ Kirim

**1. ➕ Kirim**  
_Namuna:_ «Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»  
_Natija:_ Do'kon va to'lovni tanlaysiz, qoldiq oshadi.

**2. 💳 Qarzga kirim**  
_Namuna:_ «Mobaksdan 20 ta petlya keldi, 500 ming»  
_Natija:_ «💳 Qarzga», so'ng kimga yozilishini tanlaysiz.

**3. ✅ To'langan kirim**  
_Namuna:_ «10 ta samorez keldi, 80 ming»  
_Natija:_ «✅ To'langan», Karta yoki Naqd, kim to'lagani. Jurnalda 🟢 Оплачено.

**4. ➕ Yangi do'kon**  
_Namuna:_ «Anvar Dekordan 5 ta petlya keldi, 100 ming»  
_Natija:_ Nomi kartada chiqadi yoki «➕ Yangi do'kon» ni bosasiz.

**5. 📦 Bir nechta mol kirimi**  
_Namuna:_ «20 ta petlya garbati va 5 ta kromka keldi»  
_Natija:_ Hammasi bitta kartada, bitta chek bo'ladi.

**6. 🧾 Faqat qarz yozish**  
_Namuna:_ «Mobaksdan 2 million qarzga»  
_Natija:_ «💳 Qarzga» dan so'ng do'kon qarziga yoziladi.

**7. 💵 Naqd edi**  
_Namuna:_ «Mobaks petlyasi naqdga olingan»  
_Natija:_ Qarz olib tashlanadi, kirim qoladi.

**8. 🏪 Do'konni tuzatish**  
_Namuna:_ «Yo'q, Mobaksga o'zgartir»  
_Natija:_ Ochiq kartada faqat do'kon almashadi.

### ➖ Chiqim

**1. ➖ Chiqim**  
_Namuna:_ «Dilmurod akaga 5 ta petlya berdim»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qoldiq kamayadi.

**2. 📦 Bir nechta mol chiqimi**  
_Namuna:_ «Dilmurod akaga 8 ta petlya garbati, 2 ta petlya pryamoy berdim»  
_Natija:_ Bitta karta: «✅ Hammasini saqlash» ni bosasiz.

### ✏️ Tahrirlash

**1. ✏️ Qarz yozuvini o'zgartirish**  
_Namuna:_ «Akfaga yozilgan 3 mln 200 mingni 2 mln 800 mingga o'zgartir»  
_Natija:_ Yozuv topiladi, tasdiqlaysiz.

**2. 🗑 Qarz yozuvini o'chirish**  
_Namuna:_ «Akfaning 500 minglik yozuvini o'chir»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qarz qayta hisoblanadi.

### ⚙️ Boshqaruv

**1. 🌐 Tilni o'zgartirish**  
_Namuna:_ «Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»  
_Natija:_ Til darhol almashadi.

**2. 🎤 Shu qo'llanma**  
_Namuna:_ «Nima deya olaman?»  
_Natija:_ Shu oyna ochiladi.

## 📦 Sklad nazoratchisi (Skladchi)

### ➕ Kirim

**1. ➕ Kirim**  
_Namuna:_ «Jomiy bozoridan 2 ta kromka 1.19 keldi, 490 ming»  
_Natija:_ Do'kon va to'lovni tanlaysiz, qoldiq oshadi.

**2. 💳 Qarzga kirim**  
_Namuna:_ «Mobaksdan 20 ta petlya keldi, 500 ming»  
_Natija:_ «💳 Qarzga», so'ng kimga yozilishini tanlaysiz.

**3. ✅ To'langan kirim**  
_Namuna:_ «10 ta samorez keldi, 80 ming»  
_Natija:_ «✅ To'langan», Karta yoki Naqd, kim to'lagani. Jurnalda 🟢 Оплачено.

**4. ➕ Yangi do'kon**  
_Namuna:_ «Anvar Dekordan 5 ta petlya keldi, 100 ming»  
_Natija:_ Nomi kartada chiqadi yoki «➕ Yangi do'kon» ni bosasiz.

**5. 📦 Bir nechta mol kirimi**  
_Namuna:_ «20 ta petlya garbati va 5 ta kromka keldi»  
_Natija:_ Hammasi bitta kartada, bitta chek bo'ladi.

**6. 🧾 Faqat qarz yozish**  
_Namuna:_ «Mobaksdan 2 million qarzga»  
_Natija:_ «💳 Qarzga» dan so'ng do'kon qarziga yoziladi.

**7. 💵 Naqd edi**  
_Namuna:_ «Mobaks petlyasi naqdga olingan»  
_Natija:_ Qarz olib tashlanadi, kirim qoladi.

**8. 🏪 Do'konni tuzatish**  
_Namuna:_ «Yo'q, Mobaksga o'zgartir»  
_Natija:_ Ochiq kartada faqat do'kon almashadi.

### ➖ Chiqim

**1. ➖ Chiqim**  
_Namuna:_ «Dilmurod akaga 5 ta petlya berdim»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qoldiq kamayadi.

**2. 📦 Bir nechta mol chiqimi**  
_Namuna:_ «Dilmurod akaga 8 ta petlya garbati, 2 ta petlya pryamoy berdim»  
_Natija:_ Bitta karta: «✅ Hammasini saqlash» ni bosasiz.

### 📦 Ombor

**1. 🔎 Qoldiq**  
_Namuna:_ «Petlya qoldig'i qancha?»  
_Natija:_ Nechta qolgani darhol aytiladi.

**2. 📦 Mahsulot ma'lumoti**  
_Namuna:_ «Petlya pryamoy haqida ma'lumot»  
_Natija:_ Qoldiq, oxirgi narx, sana va do'kon chiqadi.

**3. 💵 Oxirgi narx**  
_Namuna:_ «Petlya pryamoy oxirgi narxi qancha?»  
_Natija:_ Oxirgi narx sanasi va do'koni bilan aytiladi.

**4. 🧾 Tovar kirimlari**  
_Namuna:_ «Petlya kirimlari va narxlarini ko'rsat»  
_Natija:_ Faqat shu tovar, 5 tadan sahifada chiqadi.

**5. ⚠️ Tanqis mahsulotlar**  
_Namuna:_ «Tanqis mahsulotlar»  
_Natija:_ Tugayotgan mollar ro'yxati keladi.

**6. 📄 Tanqislar PDF**  
_Namuna:_ «Tanqislarni PDF qilib ber»  
_Natija:_ PDF fayl darhol keladi.

**7. 📄 Hamma qoldiqlar PDF**  
_Namuna:_ «Hamma qoldiqlarni PDF qilib ber»  
_Natija:_ Butun ombor PDF bo'lib keladi.

**8. 🗂 Bo'lim bo'yicha**  
_Namuna:_ «Furnitura bo'limida nima bor?»  
_Natija:_ Shu bo'limdagi mollar va qoldiqlari chiqadi.

**9. 💰 Ombor qiymati**  
_Namuna:_ «Ombordagi tovar qiymati qancha?»  
_Natija:_ Jami pul qiymati chiqadi.

**10. 🏷 Narxsiz kirimlar**  
_Namuna:_ «Narxi yo'q kirimlar»  
_Natija:_ Narxi yozilmagan kirimlar ro'yxati chiqadi.

**11. 🔄 Kirim va chiqim harakati**  
_Namuna:_ «Shu hafta nima keldi, nima ketdi?»  
_Natija:_ Soni, summasi va ko'p yurgan mollar chiqadi.

**12. 👷 Usta nima oldi**  
_Namuna:_ «Shavkat usta nima oldi?»  
_Natija:_ Oxirgi olganlari sanasi bilan chiqadi.

**13. 🆕 Yangi qo'shilganlar**  
_Namuna:_ «Shu oy qaysi yangi mahsulotlar qo'shildi?»  
_Natija:_ Kim va qachon qo'shgani chiqadi.

### 🏷 Mahsulotlar

**1. ➕ Yangi mahsulot**  
_Namuna:_ «Yangi mahsulot: gazlift 100, dona, minimal 20»  
_Natija:_ «✅ Tasdiqlash» dan so'ng katalogga qo'shiladi.

**2. ✏️ Nomni o'zgartirish**  
_Namuna:_ «Gazlift 100 nomini gazlift 120 ga o'zgartir»  
_Natija:_ Tanlangan tildagi nom o'zgaradi.

**3. ⚙️ Mahsulot ma'lumoti**  
_Namuna:_ «Petlya minimal qoldig'i 20»  
_Natija:_ Birlik, bo'lim yoki minimum yangilanadi.

**4. 💵 Narx qo'yish**  
_Namuna:_ «Petlya narxi 5000»  
_Natija:_ Narxsiz kirimga narx yoziladi.

**5. ⚖️ Qoldiqni to'g'rilash**  
_Namuna:_ «Petlya qoldig'ini 50 qil»  
_Natija:_ Eski va yangi sonni ko'rib tasdiqlaysiz.

**6. 🗑 Mahsulotni o'chirish**  
_Namuna:_ «Gazlift 100 mahsulotini o'chir»  
_Natija:_ «✅ Tasdiqlash» dan so'ng katalogdan o'chadi.

**7. 🏷 Yangi kategoriya**  
_Namuna:_ «Yangi kategoriya: Bo'yoqlar»  
_Natija:_ Menyu va hisobotlarda ko'rinadi.

**8. 🏷 Kategoriyani o'zgartirish**  
_Namuna:_ «Bo'yoqlar kategoriyasini Lok bo'yoq deb o'zgartir»  
_Natija:_ Nomi o'zgaradi. Ichida mol bo'lsa o'chmaydi.

**9. 📒 Usta va birliklar**  
_Namuna:_ «Yangi usta Karim qo'sh»  
_Natija:_ «✅ Tasdiqlash» dan so'ng ro'yxatga yoziladi.

### 🥗 Xarajatlar

**1. 🥗 Oziq-ovqat**  
_Namuna:_ «Bugun oziq-ovqat 150 ming»  
_Natija:_ «✅ Tasdiqlash» dan so'ng kun xarajatiga qo'shiladi.

**2. 📋 Oziq-ovqat yozuvlari**  
_Namuna:_ «Bugungi oziq-ovqat xaridlari»  
_Natija:_ Har bir xarid vaqti va summasi chiqadi.

**3. ✏️ Oziq-ovqatni tuzatish**  
_Namuna:_ «150 minglik oziq-ovqatni 120 ming qil»  
_Natija:_ Xarajat va qarz birga yangilanadi.

**4. 📤 Bossga yuborish**  
_Namuna:_ «Oziq-ovqatni bossga yubor»  
_Natija:_ Bossga kuniga bir marta ketadi.

**5. 🧾 Boshqa xarajat**  
_Namuna:_ «Benzinga 150 ming»  
_Natija:_ Turi o'zi aniqlanib, xarajatga yoziladi.

**6. 📅 Oziq-ovqat jami**  
_Namuna:_ «Shu oy oziq-ovqat qancha?»  
_Natija:_ Jami va kunlar bo'yicha chiqadi.

**7. 📅 Boshqa xarajatlar jami**  
_Namuna:_ «Shu oy boshqa xarajatlar qancha?»  
_Natija:_ Jami va turlari bo'yicha chiqadi.

### 📊 Hisobotlar

**1. 📅 Kunlik kirim**  
_Namuna:_ «29-dekabr kirimlarini ko'rsat»  
_Natija:_ Har qatorda Qarzga, Naqdga yoki Kartaga deb yoziladi.

**2. 📌 Kun bo'yicha qarz**  
_Namuna:_ «29-dekabr qarzga olinganlar»  
_Natija:_ O'sha kunda qarzga olingan mollar chiqadi.

**3. ❓ Qanday olingan**  
_Namuna:_ «29-dekabr naqdga olinganmi?»  
_Natija:_ Bazadagi aniq javob: naqd, karta yoki qarz.

**4. 💵 Naqdga olinganlar**  
_Namuna:_ «1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat»  
_Natija:_ 5 tadan sahifada, «📄 PDF» tugmasi bilan.

**5. 💳 Karta to'lovlari**  
_Namuna:_ «Bu oydagi karta to'lovlari»  
_Natija:_ Saralash uchun «🔎 Filtr» tugmasini bosing.

**6. 📌 Qarzga yozilganlar**  
_Namuna:_ «Asilga yozilgan qarzlar»  
_Natija:_ Shu odamga yozilgan qarzlar chiqadi.

**7. 👤 Odam bo'yicha**  
_Namuna:_ «ZZM naqdga olgan narsalar»  
_Natija:_ Shu odam pul bergan xaridlar chiqadi.

### 📝 Yo'qlama

**1. 📋 Hammaning yo'qlamasi**  
_Namuna:_ «Bugun hamma keldi, faqat Sardor kelmadi»  
_Natija:_ Ro'yxatni ko'rib tasdiqlaysiz.

**2. 📝 Bitta ishchi**  
_Namuna:_ «Behruz 21-dekabrda keldi»  
_Natija:_ «✅ Tasdiqlash» dan so'ng belgisi yoziladi.

**3. 🌴 Dam kunlari**  
_Namuna:_ «31-dekabrdan 4-yanvargacha dam olish kuni»  
_Natija:_ 31.12 – 03.01 dam, 04.01 ish. Bot jim turadi, ushlanma yo'q.

**4. 📅 Dam kunlari ro'yxati**  
_Namuna:_ «Dam olish kunlari ro'yxati»  
_Natija:_ Belgilangan kunlar va ishga chiqish sanasi.

**5. 🗑 Dam kunini bekor qilish**  
_Namuna:_ «2-yanvar dam kunini bekor qil»  
_Natija:_ «✅ Tasdiqlash» bosilsa, o'sha kun ish kuni bo'ladi.

**6. ➕ Yangi ishchi**  
_Namuna:_ «Yangi ishchi Behruz, oyligi 2 mln»  
_Natija:_ Joriy oy jadvaliga qo'shiladi.

**7. ➖ Ishchini chiqarish**  
_Namuna:_ «Sardorni ro'yxatdan o'chir»  
_Natija:_ Joriy oydan chiqadi, eski oylar qoladi.

**8. ✏️ Oylik maosh**  
_Namuna:_ «Behruz oyligini 2 500 000 qil»  
_Natija:_ Joriy oy maoshi o'zgaradi.

### ✏️ Tahrirlash

**1. ✏️ Yozuvni o'zgartirish**  
_Namuna:_ «Kecha qilingan chiqimni o'zgartir: petlya 5 emas, 8 ta»  
_Natija:_ Eski va yangisini ko'rib tasdiqlaysiz.

**2. 🗑 Yozuvni o'chirish**  
_Namuna:_ «Bugungi Kupe mexanizm kirimini o'chir»  
_Natija:_ «✅ Tasdiqlash» dan so'ng qoldiq qayta hisoblanadi.

### ⚙️ Boshqaruv

**1. 🌐 Tilni o'zgartirish**  
_Namuna:_ «Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»  
_Natija:_ Til darhol almashadi.

**2. 🎤 Shu qo'llanma**  
_Namuna:_ «Nima deya olaman?»  
_Natija:_ Shu oyna ochiladi.

## 🧰 Usta

### ➖ Chiqim

**1. ➖ Mol olish**  
_Namuna:_ «2 ta petlya oldim»  
_Natija:_ «✅ Tasdiqlash» dan so'ng nomingizga yoziladi.

**2. 📦 Bir nechta mol olish**  
_Namuna:_ «8 ta petlya garbati va 2 ta kromka oldim»  
_Natija:_ Bitta karta: «✅ Hammasini saqlash» ni bosasiz.

### 📦 Ombor

**1. 🔎 Qoldiq**  
_Namuna:_ «Petlya qoldig'i qancha?»  
_Natija:_ Nechta qolgani darhol aytiladi.

**2. ⚠️ Tanqis mahsulotlar**  
_Namuna:_ «Tanqis mahsulotlar»  
_Natija:_ Tugayotgan mollar ro'yxati keladi.

**3. 🗂 Bo'lim bo'yicha**  
_Namuna:_ «Furnitura bo'limida nima bor?»  
_Natija:_ Shu bo'limdagi mollar va qoldiqlari chiqadi.

### ⚙️ Boshqaruv

**1. 🌐 Tilni o'zgartirish**  
_Namuna:_ «Tilni rus tiliga o'zgartir», «Кириллга ўт», «Lotinga o't»  
_Natija:_ Til darhol almashadi.

**2. 🎤 Shu qo'llanma**  
_Namuna:_ «Nima deya olaman?»  
_Natija:_ Shu oyna ochiladi.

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
