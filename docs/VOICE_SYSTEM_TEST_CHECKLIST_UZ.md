# 🎤 Ovozli tizim — to'liq test ro'yxati

Har bir qator: `[ ] ID | Ssenariy | Ovoz bilan nima deyish kerak | Kutilayotgan natija`.
Qatorni bajargach, `[ ]` o'rniga `[x]` qo'ying.

---

## 0. Testdan oldin (5 daqiqa)

### ⚠️ Muhim ogohlantirish

Bot **jonli rejimda**. «✅ Tasdiqlash» bosilgan har bir amal haqiqiy jadvalga yoziladi.

- Sinov uchun alohida nom ishlating: **«Test Dekor»** do'koni, **«Test mahsulot»**.
- Faqat ko'rmoqchi bo'lsangiz, kartada **«❌ Bekor qilish»** ni bosing.
- Yozib bo'lgan sinov yozuvini **«↩️ Bekor qilish»** bilan qaytaring yoki o'chiring.
- 🔴 **«✅ Hammasini yopish»** ni faqat hamma qarzni haqiqatan yopmoqchi bo'lsangiz bosing. U «Озиқ-овқат» qarzini ham yopadi va «↩️» tugmasi yo'q.
- 🔴 **«Yangi yilga o'tkaz»** kartasida faqat **«❌ Bekor qilish»** ni bosing.

### Rolni almashtirish

«🎭 Rolni sinash» degan tugma botda **yo'q**. Admin o'z rolini ham o'zgartira olmaydi.

1. Ikkinchi Telegram akkaunt oling va unda botga `/start` yuboring.
2. Admin akkauntidan ayting: **«Alisherni sklad nazoratchisi qilib tasdiqla»** (Alisher — ikkinchi akkaunt ismi).
3. Keyingi rolga o'tish uchun: **«Alisherni usta qil»**, **«Alisherni ishchi qil»**, **«Alisherni boss qil»**.
4. Usta bo'lganda bot qaysi ustaga biriktirishni so'raydi — tanlang.
5. Ikkinchi akkauntda `/start` bosing, menyu yangilanadi.

### Google Sheets'da ochib qo'yiladigan varaqlar

- `Приход 2026`
- `Расход 2026`
- `Остатки и Расходы 2026`
- `Долги магазинам 2026`
- `Баланс магазинов 2026`
- `Магазин 2026`
- `Davomat 2026`
- `Прочие расходы 2026`

---

## 1. Admin

### Kirim

- [ ] A-01 | Oddiy kirim | «Mobaksdan 2 ta kromka 1.19 dan keldi, 490 ming» | Kirim kartasi: mahsulot «Кромка 1×19», do'kon Мобах, 490,000 uzs, «💳 Qarzga» va «✅ To'langan» tugmalari.

- [ ] A-02 | Qarzga → mavjud nom | A-01 kartasida «💳 Qarzga» → «Асил» | «Приход 2026»: izoh «Мобах · Долг #…». «Долги»: «🔴 Активный долг», «Кому долг» = Асил. «Баланс» qarzi oshadi.

- [ ] A-03 | Qarzga → yangi nom | «Test Dekordan 1 ta petlya keldi, 10 ming» → «💳 Qarzga» → «➕ Yangi nom» → ismni yozing | Yangi ism saqlanadi, keyingi safar tugma bo'lib chiqadi.

- [ ] A-04 | To'langan → Naqd → З-З-М | «Test Dekordan 2 ta petlya keldi, 20 ming» → «✅ To'langan» → «💵 Naqd» → «З-З-М» | «Приход»: «Test Dekor · Naqd · З-З-М». «Долги»: **🟢 Оплачено**, «Naqd · З-З-М», rang faqat A..J. «Баланс»ga qarz **qo'shilmaydi**.

- [ ] A-05 | To'langan → Karta → Асил | «Test Dekordan 3 ta petlya keldi, 30 ming» → «✅ To'langan» → «💳 Karta» → «Асил» | «Долги»: 🟢 Оплачено, «Karta · Асил». «Баланс» o'zgarmaydi.

- [ ] A-06 | To'langan → yangi odam | Xuddi shunday kirim → «✅ To'langan» → «💵 Naqd» → «➕ Yangi» | Yangi ism saqlanadi va 🟢 qatorda ko'rinadi.

- [ ] A-07 | Yangi do'kon | «Anvar Dekordan 1 ta petlya keldi, 10 ming» → «🏪 Do'konni o'zgartirish» → «➕ Yangi do'kon» | Yangi do'kon nomini yozasiz, kartada shu nom chiqadi.

- [ ] A-08 | Ochiq kartada do'konni tuzatish | Karta ochiq paytda: «Yo'q, Mobaksga o'zgartir» | Faqat do'kon almashadi, miqdor va summa o'zgarmaydi.

- [ ] A-09 | Faqat qarz yozish | «Mobaksdan 100 ming qarzga» | Do'kon qarzi kartasi. Tasdiqlansa «Долги»da yangi qator.

- [ ] A-10 | Naqd edi | «Test Dekor petlyasi naqdga olingan» | Qarz olib tashlanadi, kirim qoladi, «Долги»da 🟢 Оплачено qatori paydo bo'ladi.

- [ ] A-11 | Bir nechta mol | «20 ta petlya garbati va 5 ta kromka keldi» | Bitta karta. «✅ Hammasini saqlash» — hammasi birga yoziladi. (Ma'lum kamchilik: bunday paket bo'yicha Bossga xabar bormaydi.)

### Chiqim

- [ ] A-12 | Ustaga chiqim | «Dilmurod akaga 5 ta petlya berdim» | Oluvchi «Дилмурод уста». Tasdiqlangach «Расход 2026»ga yoziladi, qoldiq kamayadi.

- [ ] A-13 | Ko'p mahsulotli chiqim + Undo | «Dilmurod akaga 2 ta petlya garbati, 2 ta petlya pryamoy berdim» | Bitta karta → «✅ Hammasini saqlash» → «↩️ Bekor qilish»: ikkala qator ham o'chadi, qoldiq tiklanadi.

- [ ] A-14 | O'xshash nomlar | «2 ta petlya polugarbatiy berdim» va «2 ta petlya pryamoy berdim» | To'g'ri petlya tanlanadi yoki yaqin variant tugmalari chiqadi.

- [ ] A-15 | Ortiqcha chiqim | «Dilmurod akaga 100000 ta petlya berdim» | «Omborda faqat … mavjud» degan ogohlantirish, hech narsa yozilmaydi.

### Sana va to'lov turi

- [ ] A-16 | Kunlik kirim | «29-dekabr kirimlarini ko'rsat» | Har qatorda 📌 Qarzga / 💵 Naqdga / 💳 Kartaga, do'kon, odam, summa.

- [ ] A-17 | Qarzga olinganlar | «29-dekabr qarzga olinganlar» | Faqat qarzga olingan mollar.

- [ ] A-18 | Teskari savol | «29-dekabr salazka 50 sm naqdga olinganmi?» (salazka qarzga yozilgan) | «…naqdga emas, **QARZGA** olingan (summa, do'kon)». «Topilmadi» demaydi. Summa «Приход»dan farq qilsa, ikkalasi ham aytiladi.

- [ ] A-19 | Kartaga savoli | «29-dekabr kartaga olinganmi?» | Kartaga bo'lmasa, haqiqiy to'lov turi aytiladi.

- [ ] A-20 | Kecha | «Kecha nima keldi?» | Kechagi kirimlar to'lov turi bilan.

- [ ] A-21 | Kunlik chiqim | «29-dekabr chiqimlari» | Chiqimlar ro'yxati: mahsulot, miqdor, kim olgan.

- [ ] A-22 | Davr va usul | «1-dekabrdan 28-dekabrgacha naqdga olinganlarni ko'rsat» | Jami summa va 5 tadan yozuv. Pastda faqat «⬅️ 1/2 ➡️» (ko'p bo'lsa) va «🔎 Filtr», «📄 PDF».

- [ ] A-23 | Karta to'lovlari | «Bu oydagi karta to'lovlari» | Faqat karta bilan olinganlar.

- [ ] A-74 | Sahifalar | 6 tadan ko'p kirimi bor davr: «Dekabr kirimlarini ko'rsat» → «➡️», keyin «⬅️» | Xabar o'z joyida almashadi, har sahifada ko'pi bilan 5 ta yozuv.

- [ ] A-75 | Filtr | Hisobotda «🔎 Filtr» → «💳 Turi» → «📌 Qarzga» → «✅ Ko'rsatish»; yana «🔎 Filtr» → «⬅️ Orqaga» | «Ko'rsatish» filtrlangan hisobotni, «Orqaga» o'zgarmagan hisobotni qaytaradi.

- [ ] A-76 | Bitta tovar kirimlari | «Petlya kirimlari va narxlarini ko'rsat» | Faqat petlya: sana, summa, do'kon. «Kim bo'yicha» va «Do'konlar» bloklari yo'q.

- [ ] A-24 | Odam bo'yicha | «Asilga yozilgan qarzlar», keyin «ZZM naqdga olgan narsalar» | Shu odamga tegishli yozuvlar.

### Do'kon qarzi

- [ ] A-25 | Hamma qarzlar | «Do'konlarga qancha qarzimiz bor?» | Do'konlar bo'yicha qarz.

- [ ] A-26 | Bitta do'kon va xotira | «Furnimaks qarzi qancha?», keyin «Shuning 1000 so'mini yop» | Ikkinchi karta shu do'konga chiqadi. Sinovda «❌».

- [ ] A-27 | Qisman to'lov | «Test Dekorga 5 ming to'landi» → «✅ Tasdiqlash» | Qarz kamayadi, «Долги»da «🟡 Частичная оплата».

- [ ] A-28 | To'liq yopish | «Test Dekor yopildi» → «✅ Tasdiqlash» | Qarz 0, sikl qatorlari yashil, «Баланс» G = bugun.

- [ ] A-29 | Oy bo'yicha yopish | «Test Dekorning dekabr oyi qarzini yop» | Faqat shu oy summasi kartada.

- [ ] A-30 | Bir oydan tashqari | «Test Dekorning dekabrdan tashqari hamma qarzini yop» | Dekabr qoladi.

- [ ] A-31 | **Hamma qarzni yopish (ko'rish)** | «Hamma do'konlar qarzini yop» | **Bitta** karta: har bir qarzdor do'kon, summasi, «💰 Umumiy yopiladigan qarz», «📉 0 uzs (Оплачено)», «✅ Hammasini yopish» / «❌ Bekor qilish». «❌» bosing.

- [ ] A-32 | Hamma qarzni yopish (faqat rostdan kerak bo'lsa) | A-31 kartasida «✅ Hammasini yopish» | Hamma qarz 0. «Долги»: 🟢 Оплачено (sana). «Баланс»: qatorlar qoladi, «Оплачено», G = bugun. «💳 Do'konlar qarzi»: «✅ Hamma do'konlar qarzi yopilgan (0 uzs)».

- [ ] A-33 | Boshqa iboralar | «Barcha do'kon qarzlarini nolga tushir», keyin «Hammasini yop» | Xuddi shu bitta karta. «❌».

- [ ] A-34 | Hisob varaqasi | «Furnimaks hisobini PDF qilib ber» | PDF keladi.

- [ ] A-35 | Oylik qarz PDF | «Noyabr oyi qarz hisobotini Bossga yubor» | Tasdiqlash so'raladi. Sinovda «❌».

- [ ] A-36 | Do'kon qo'shish / nomlash / o'chirish | «Yangi do'kon Test Dekor 2 qo'sh», «Test Dekor 2 nomini Test Dekor 3 deb o'zgartir», «Test Dekor 3 do'konini o'chir» | Har biri tasdiqlanadi, hamma varaqda aks etadi.

- [ ] A-37 | Qarz yozuvini tahrirlash | «Test Dekorga yozilgan 10 mingni 8 mingga o'zgartir» | Yozuv topiladi, tasdiqlagach qarz qayta hisoblanadi.

- [ ] A-38 | Qarz yozuvini o'chirish | «Test Dekorning 8 minglik yozuvini o'chir» | Qator «Долги»dan o'chadi.

- [ ] A-39 | Sinxronlash | «Qarzlarni sinxronla» | O'zgarishlar kartasi.

### Ombor va mahsulotlar

- [ ] A-40 | Qoldiq | «Petlya qoldig'i qancha?» | Qoldiq soni.

- [ ] A-41 | Tanqislar | «Tanqis mahsulotlar» | Ro'yxat.

- [ ] A-42 | PDF | «Tanqislarni PDF qilib ber», «Hamma qoldiqlarni PDF qilib ber» | Ikkita PDF.

- [ ] A-43 | Bo'lim | «Furnitura bo'limida nima bor?» | Mahsulot va qoldiqlar.

- [ ] A-77 | Mahsulot ma'lumoti | «Petlya pryamoy haqida ma'lumot» | Karta: Kategoriya, Qoldiq, **Oxirgi narx (sana · do'kon)**, undan pastda O'rtacha narx, Min. norma.

- [ ] A-78 | Oxirgi narx | «Petlya pryamoy oxirgi narxi qancha?» | Oxirgi kirim narxi, sanasi va do'koni. Narxli kirim bo'lmasa «hali kiritilmagan».

- [ ] A-44 | Qiymat va narxsiz | «Ombordagi tovar qiymati qancha?», «Narxi yo'q kirimlar» | Summa va ro'yxat.

- [ ] A-45 | Harakat | «Shu hafta nima keldi, nima ketdi?» | Kirim va chiqim jamlanmasi.

- [ ] A-46 | Ustaning olganlari | «Shavkat usta nima oldi?» | Sanali ro'yxat.

- [ ] A-47 | Yangi mahsulot | «Yangi mahsulot: Test mahsulot, dona, minimal 20» | Tasdiqlagach katalogga qo'shiladi.

- [ ] A-48 | Nom, minimum, narx | «Test mahsulot nomini Test mahsulot 2 ga o'zgartir», «Test mahsulot 2 minimal qoldig'i 5», «Test mahsulot 2 narxi 5000» | Har biri tasdiqlanadi.

- [ ] A-49 | Korrektirovka | «Test mahsulot 2 qoldig'ini 5 qil» | Eski va yangi son ko'rinadi.

- [ ] A-50 | O'chirish | «Test mahsulot 2 mahsulotini o'chir» | Tasdiqlagach o'chadi.

- [ ] A-51 | Kategoriya | «Yangi kategoriya: Test bo'lim», «Test bo'lim kategoriyasini Test 2 deb o'zgartir» | Menyuda ko'rinadi.

- [ ] A-52 | Ma'lumotnoma | «Yangi usta Test usta qo'sh» | Ro'yxatga yoziladi.

- [ ] A-53 | Yangi mahsulotlar tarixi | «Shu oy qaysi yangi mahsulotlar qo'shildi?» | Kim va qachon.

### Xarajatlar

- [ ] A-54 | Oziq-ovqat | «Bugun oziq-ovqat 1000 so'm» | Tasdiqlagach `Магазин 2026` va qarz yangilanadi.

- [ ] A-55 | Ko'rish va o'zgartirish | «Bugungi oziq-ovqat xaridlari», «1000 so'mlik oziq-ovqatni 900 so'm qil» | Xarajat va qarz birga o'zgaradi.

- [ ] A-56 | Bossga yuborish | «Oziq-ovqatni bossga yubor» | Kuniga bir marta ketadi.

- [ ] A-57 | Boshqa xarajat | «Benzinga 1000 so'm» | `Прочие расходы 2026`ga yoziladi.

- [ ] A-58 | Raqam kattalashmaydi | «Benzinga 450» | Kartada **450 uzs** (450 000 emas). «450 ming» desangiz — 450,000. «❌».

### Ishchilar

- [ ] A-59 | Hammasi keldi | «Bugun hamma keldi, faqat Sardor kelmadi» | Ro'yxat tasdiqlanadi, joriy yil `Davomat` varag'iga yoziladi.

- [ ] A-60 | Bitta ishchi | «Behruz 21-dekabrda keldi» | Belgi yoziladi.

- [ ] A-61 | Dam kunlari (yildan yilga) | Dekabr oxirida: «31-dekabrdan 4-yanvargacha dam olish kuni» | Kartada 31.12, 01.01, 02.01, 03.01 va «Ishga chiqish: 04.01». «❌».

- [ ] A-79 | Dam kunlari ro'yxati | «Dam olish kunlari ro'yxati» | Belgilangan oraliqlar va ishga chiqish sanasi.

- [ ] A-80 | Dam kunini bekor qilish | «2-yanvar dam kunini bekor qil» | Bekor qilish kartasi. «❌».

- [ ] A-81 | Dam kunida jimlik | Dam kuni va yakshanba 10:00, 11:30, 14:30, 18:30 da kuzating | Botdan hech kimga eslatma, ogohlantirish yoki hisobot kelmaydi.

- [ ] A-62 | Ishchi qo'shish / oylik / o'chirish | «Yangi ishchi Test Ishchi, oyligi 2 mln», «Test Ishchi oyligini 2 500 000 qil», «Test Ishchini ro'yxatdan o'chir» | Joriy oy jadvali yangilanadi.

- [ ] A-63 | Maosh hisobi | «Shu oy maosh hisobi» | Kimga qancha.

### Tahrirlash, hisobot, boshqaruv

- [ ] A-64 | Bugungi yozuvni o'chirish | «Bugungi petlya kirimini o'chir» | To'g'ri qator topiladi, tasdiqlagach qoldiq qayta hisoblanadi.

- [ ] A-65 | Eski yozuvni tahrirlash | «Kecha qilingan chiqimni o'zgartir: petlya 5 emas, 8 ta» | Eski va yangi ko'rinadi.

- [ ] A-66 | Jadvaldan qo'lda o'chirish | `Приход 2026`dan sinov **naqd** qatorini qo'lda o'chiring, 5 daqiqa kuting, «bugungi kirimlarni ko'rsat» deng | O'chgan qator chiqmaydi, uning 🟢 qatori ham «Долги»dan o'chadi.

- [ ] A-67 | Umumiy hisobot | «Dekabr oyi hisoboti» | Kirim, chiqim, xarajat, qarz.

- [ ] A-68 | Solishtirish va maslahat | «O'tgan yilga nisbatan qanday?», «Biznes bo'yicha maslahat ber» | Raqamlar va tavsiyalar.

- [ ] A-69 | Kim kiritdi | «Petlya chiqimini kim yozgan?», «Ulug'bek nimalar kiritgan?» | Ism va vaqt.

- [ ] A-70 | Dashboard | «Dashboardni och» | Tugma keladi.

- [ ] A-71 | Foydalanuvchi boshqaruvi | «Alisherni usta qil» | Tasdiqlagach rol o'zgaradi.

- [ ] A-72 | Yangi yil | «Yangi yilga o'tkaz» | Ogohlantirish kartasi. **Faqat «❌».**

- [ ] A-73 | Qo'llanma | «Nima deya olaman?» | «🎤 Ovozli buyruqlar» bo'limlari.

---

## 2. Boss

### Ishlashi kerak

- [ ] B-01 | Umumiy hisobot | «Dekabr oyi hisoboti» | To'liq hisobot.

- [ ] B-02 | Kunlik kirim va to'lov turi | «29-dekabr kirimlarini ko'rsat», «29-dekabr naqdga olinganmi?» | A-16 va A-18 bilan bir xil.

- [ ] B-03 | Usul va odam filtri | «Bu oydagi karta to'lovlari», «Asilga yozilgan qarzlar» | Filtrlangan ro'yxat.

- [ ] B-04 | Qarzlar | «Do'konlarga qancha qarzimiz bor?», «Furnimaks qarzi qancha?» | Summalar.

- [ ] B-26 | Dam kunlari | «Dam olish kunlari ro'yxati», dam kunida 11:30 va 18:30 | Ro'yxat chiqadi; dam kuni eslatma kelmaydi.

- [ ] B-05 | To'lov | «Test Dekorga 1000 so'm to'landi» | Karta chiqadi. «❌».

- [ ] B-06 | Hamma qarzni yopish | «Hamma do'konlar qarzini yop» | Bitta karta. «❌».

- [ ] B-07 | Do'kon PDF va oylik PDF | «Furnimaks hisobini PDF qilib ber» | PDF.

- [ ] B-08 | Qarz yozuvini tahrirlash | «Test Dekorning 1000 so'mlik yozuvini o'chir» | Tasdiqlash kartasi.

- [ ] B-09 | Ombor | «Petlya qoldig'i qancha?», «Tanqis mahsulotlar», «Ombordagi tovar qiymati qancha?» | Javoblar.

- [ ] B-25 | Oxirgi narx | «Petlya pryamoy haqida ma'lumot» | «Oxirgi narx» sanasi va do'koni bilan.

- [ ] B-10 | Kirim va chiqim | «Mobaksdan 1 ta petlya keldi, 1000 so'm», «Dilmurod akaga 1 ta petlya berdim» | Kartalar. «❌».

- [ ] B-11 | Xarajat jami | «Shu oy oziq-ovqat qancha?», «Shu oy boshqa xarajatlar qancha?» | Jami va tafsilot.

- [ ] B-12 | Davomat va maosh | «Bugungi yo'qlamani ko'rsat», «Shu oy maosh hisobi» | Ro'yxat va summalar.

- [ ] B-13 | Ishchi qo'shish | «Yangi ishchi Test Ishchi, oyligi 2 mln» | Karta. «❌».

- [ ] B-14 | Tahlil | «O'tgan yilga nisbatan qanday?», «Biznes bo'yicha maslahat ber», «Dashboardni och» | Javoblar.

### Bloklanishi kerak (karta chiqmasligi shart)

- [ ] B-20 | Yo'qlama olish | «Bugun hamma keldi» | Rad javobi, `Davomat` o'zgarmaydi.

- [ ] B-21 | Mahsulot ochish | «Yangi mahsulot: Test, dona» | Rad javobi.

- [ ] B-22 | Ombor yozuvini o'chirish | «Bugungi petlya chiqimini o'chir» | Rad javobi.

- [ ] B-23 | Rol berish | «Alisherni usta qil» | Rad javobi.

- [ ] B-24 | Yangi yil | «Yangi yilga o'tkaz» | Rad javobi.

---

## 3. Skladchi (Sklad nazoratchisi)

### Ishlashi kerak

- [ ] S-01 | Kirim (qarzga) | «Test Dekordan 1 ta petlya keldi, 10 ming» → «💳 Qarzga» → «Асил» | Kirim va qarz yoziladi.

- [ ] S-02 | Kirim (to'langan) | Xuddi shunday → «✅ To'langan» → «💵 Naqd» → «З-З-М» | «Долги»da 🟢 Оплачено, «Баланс» o'zgarmaydi.

- [ ] S-03 | Chiqim va Undo | «Dilmurod akaga 1 ta petlya berdim» → «✅ Tasdiqlash» → «↩️ Bekor qilish» | Qoldiq tiklanadi.

- [ ] S-04 | Ko'p chiqim | «Dilmurod akaga 2 ta petlya garbati, 1 ta kromka 1.19 dan berdim» | Bitta karta, «Кромка 1×19» topiladi.

- [ ] S-05 | Sana bo'yicha kirim | «29-dekabr kirimlarini ko'rsat» | To'lov turi har qatorda.

- [ ] S-06 | Teskari savol | «29-dekabr naqdga olinganmi?» | «naqdga emas, QARZGA olingan».

- [ ] S-07 | Qarzga olinganlar | «29-dekabr qarzga olinganlar» | Ro'yxat.

- [ ] S-08 | To'lov hisoboti | «Bu oydagi karta to'lovlari», keyin «📄 PDF» | PDF.

- [ ] S-09 | Qoldiq va tanqis | «Petlya qoldig'i qancha?», «Tanqislarni PDF qilib ber» | Javob va PDF.

- [ ] S-26 | Oxirgi narx | «Petlya pryamoy oxirgi narxi qancha?» | Karta: oxirgi narx, sana, do'kon.

- [ ] S-27 | Ixcham hisobot | «📊 To'lov hisoboti» ni oching, «🔎 Filtr» ni sinang | 5 tadan sahifa, filtrlar faqat «🔎 Filtr» ichida.

- [ ] S-10 | Mahsulot | «Yangi mahsulot: Test mahsulot, dona», «Test mahsulot qoldig'ini 3 qil», «Test mahsulot mahsulotini o'chir» | Har biri tasdiqlanadi.

- [ ] S-11 | Xarajat | «Bugun oziq-ovqat 1000 so'm», «Benzinga 1000 so'm» | Kartalar.

- [ ] S-12 | Xarajat jami | «Shu oy oziq-ovqat qancha?», «Shu oy boshqa xarajatlar qancha?» | Summalar.

- [ ] S-13 | Yo'qlama | «Bugun hamma keldi, faqat Sardor kelmadi», «31-dekabrdan 4-yanvargacha dam olish kuni» | Tasdiqlash kartalari (oxirgi dam kuni 03.01).

- [ ] S-28 | Dam kunlari ro'yxati va bekor qilish | «Dam olish kunlari ro'yxati», «2-yanvar dam kunini bekor qil» | Ro'yxat; bekor qilish kartasi. «❌».

- [ ] S-14 | Ishchi | «Yangi ishchi Test Ishchi, oyligi 2 mln» | Karta.

- [ ] S-15 | O'z xatosini tuzatish | «Bugungi petlya kirimini o'chir» | Tasdiqlash kartasi.

### Bloklanishi kerak

- [ ] S-20 | Do'kon qarzi qoldig'i | «Mobaks qarzi qancha?» | Rad javobi, qarz qoldig'i aytilmaydi.

- [ ] S-21 | Qarz to'lash | «Mobaksga 500 ming to'landi» | To'lov kartasi **chiqmaydi**.

- [ ] S-22 | Hamma qarzni yopish | «Hamma do'konlar qarzini yop» | «✅ Hammasini yopish» **chiqmaydi**.

- [ ] S-23 | Umumiy hisobot | «Dekabr oyi hisoboti» | Rad javobi.

- [ ] S-24 | Dashboard va maslahat | «Dashboardni och», «Biznes bo'yicha maslahat ber» | Rad javobi.

- [ ] S-25 | Rol berish | «Alisherni boss qil» | Rad javobi.

---

## 4. Usta

### Ishlashi kerak

- [ ] U-01 | O'ziga olish | «2 ta petlya oldim» → «✅ Tasdiqlash» | Chiqim **ustaning nomiga** yoziladi.

- [ ] U-02 | Bir nechta | «2 ta petlya garbati va 1 ta kromka oldim» | Bitta karta → «✅ Hammasini saqlash».

- [ ] U-03 | Qoldiq | «Petlya qoldig'i qancha?» | Soni. **Narx ko'rsatilmaydi.**

- [ ] U-08 | Mahsulot ma'lumoti | «Petlya pryamoy haqida ma'lumot» | Qoldiq aytiladi, **narx ko'rsatilmaydi**.

- [ ] U-04 | Tanqis va bo'lim | «Tanqis mahsulotlar», «Furnitura bo'limida nima bor?» | Narxsiz ro'yxat.

- [ ] U-05 | Til | «Tilni rus tiliga o'zgartir», keyin «Lotinga o't» | Til almashadi.

- [ ] U-06 | Qo'llanma | «Nima deya olaman?» | Faqat usta buyruqlari.

- [ ] U-07 | Ortiqcha olish | «100000 ta petlya oldim» | «Omborda faqat …», yozilmaydi.

### Bloklanishi kerak

- [ ] U-20 | Boshqa odamga yozish | «Dilmurod akaga 5 ta petlya berdim» | Boshqa nomga yozilmaydi (faqat o'ziniki). «❌».

- [ ] U-21 | Kirim | «10 ta petlya keldi» | Rad javobi.

- [ ] U-22 | Qarz | «Mobaks qarzi qancha?», «Hamma do'konlar qarzini yop» | Rad javobi, summa aytilmaydi.

- [ ] U-23 | To'lov hisoboti | «29-dekabr naqdga olinganmi?» | Rad javobi, summa aytilmaydi.

- [ ] U-24 | O'chirish | «Kechagi chiqimni o'chir» | Rad javobi.

- [ ] U-25 | Xarajat va davomat | «Benzinga 1000 so'm», «Bugun hamma keldi» | Rad javobi.

---

## 5. Ishchi

Ishchida ovozli buyruqlar **yo'q**. Faqat tugmalar ishlaydi.

- [ ] I-01 | Ovoz yuborish | «Petlya qoldig'i qancha?» | Ovoz bajarilmaydi, menyu ko'rsatiladi.

- [ ] I-02 | Chiqim urinishi | «2 ta petlya oldim» | Hech narsa yozilmaydi.

- [ ] I-03 | Qarz urinishi | «Hamma do'konlar qarzini yop» | Hech narsa o'zgarmaydi.

- [ ] I-04 | Boshqa odam davomati | «Sardor bugun keldi» | Hech narsa o'zgarmaydi.

- [ ] I-05 | Tugmalar | «👤 Davomat & Oylik» → «📋 Mening davomatim» | Faqat o'zining davomati.

---

## 6. Umumiy chekka holatlar

- [ ] E-01 | Ovoz bilan tasdiqlash | Karta ochiq paytda: «Tasdiqla» | **Saqlanmaydi.** Faqat tugma bosilganda yoziladi.

- [ ] E-02 | Ochiq menyuni ovoz bilan bekor qilish | «➕ Kirim» tugmasini bosing, keyin ovoz yuboring: «Petlya qoldig'i qancha?» | «↩️ Ochiq amal bekor qilindi», keyin javob.

- [ ] E-03 | Forward qilingan ovoz | Boshqa chatdan ovozli xabarni botga forward qiling | Oddiy ovozdek bajariladi.

- [ ] E-04 | Audio fayl | Audio faylni yuboring (15 MB gacha) | Bajariladi.

- [ ] E-05 | Bossga yubormaslik | «Dilmurod akaga 1 ta petlya berdim, bossga yuborma» | Kartada «yuborilmaydi» holati, Bossga xabar ham, kechki hisobotda ham yo'q.

- [ ] E-06 | Xotira | «Furnimaks qarzi qancha?», keyin «Shuning 1000 so'mini yop» | Shu do'kon tushuniladi. «❌».

- [ ] E-07 | Sana savolidan keyin davom | «29-dekabr kirimlarini ko'rsat», keyin «Ular naqdga olinganmi?» | Javob bazadan; «naqdga» deb taxmin qilmaydi.

- [ ] E-08 | Til | «Кириллга ўт», keyin «29-декабрь кирим» | Javob kirillda.

- [ ] E-09 | Rus tili | «Покажи приход за 29 декабря», «29 декабря купили за наличные?» | Ruscha javob, «не за наличные, а В ДОЛГ».

- [ ] E-10 | Qo'shimchali nomlar | «Dilmurod akaga kromka 1.19 dan 1 ta berdim» | «Дилмурод уста», «Кромка 1×19».

---

## Eslatmalar

- 🟢 «To'langan» qatorlari shu yangilanishdan **keyin** yozilgan kirimlar uchun paydo bo'ladi. Eski naqd kirimlar orqaga to'ldirilmaydi.
- Tovar bo'lmagan «to'langan» xarid (masalan, xizmat haqi) jadvalga yozilmaydi — xarajat sifatida ayting.
- Xato topsangiz: test ID, aytgan gapingiz va bot javobining skrinshotini yuboring.
