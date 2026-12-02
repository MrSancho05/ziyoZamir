# Ziyo Zamir MCHJ — AI yordamchi (matn va 🎙 ovoz): Admin uchun yo'riqnoma

> **AI yordamchi Admin va Boss uchun yoqilgan** (`permissions.py` → `USE_AI`) — faol rol bo'yicha. Boss faqat
> o'qiydi va do'kon qarzlarini yopadi. Sklad nazoratchisi, Usta va Ishchi uchun AI o'chiq (0 token).
> Admin **🎭 Rolni sinash** bilan boshqa rolga o'tsa — o'sha rolning menyusi ko'rinadi va AI ham o'chadi;
> **🔙 Adminga qaytish** yoki `/admin` bosilgach AI yana ishlaydi.

Botga **matn** yozing yoki **🎙 ovozli xabar** yuboring — AI tushunadi, ma'lumotni Google Sheets dan oladi va
kerak bo'lsa yozuv tayyorlaydi.

## Asosiy qoidalar

- **Hech narsa o'zi yozilmaydi.** Har bir kirim, chiqim, tahrirlash yoki o'chirish uchun **karta** chiqadi:
  **✅ Tasdiqlash** — jadvalga yoziladi, **❌ Bekor qilish** — hech narsa o'zgarmaydi. Karta 10 daqiqa amal qiladi
  va faqat uni so'ragan admin tasdiqlay oladi.
- **Faqat ishga oid savollar.** Boshqa mavzularga bitta jumla:
  *«⚠️ Men faqat Ziyo Zamir MCHJ ombori, xarajatlari va davomati bo'yicha ishga oid savollarga javob beraman.»*
- **Bir xabarda bir nechta amal** — har biri uchun alohida karta (bir navbatda 6 tagacha bosqich).
- Sana aytilmasa — **bugun**; «kecha», «o'tgan hafta», «shu oy», «25-noyabr» tushuniladi.
- Qisqa summa: **450 = 450 000 so'm** (do'kon va boshqa xarajatlarda).
- **Yordam:** «Yordam», «Nima qila olaman?» — admin imkoniyatlari 4–6 qatorda. `/help` ham shuni ko'rsatadi.
- **Til:** «Tilni rus tiliga o'zgartir», «O'zbek tiliga o'tkaz» (matn yoki ovoz) yoki `/lang`.

## 🌐 3 til: O'zbekcha (lotin), Ўзбекча (кирилл), Русский

- Til tanlash: `/lang` → **🇺🇿 O'zbekcha (Lotin)**, **🇺🇿 Ўзбекча (Кирилл)**, **🇷🇺 Русский**.
- Matn yoki ovoz bilan: «Tilni rus tiliga o'zgartir», «Kirill yozuviga o'tkaz», «Lotin yozuviga qaytar»,
  «Смени язык на русский».
- **Mahsulot nomlari, birliklar va kategoriyalar** tanlangan tilda ko'rsatiladi (jadvaldagi asl nomlar
  o'zgarmaydi — formulalar buzilmaydi):

| Jadvalda (ru) | O'zbekcha (lotin) | Ўзбекча (кирилл) |
|---|---|---|
| Петля накладная (прямая) — шт | Ustki petlya (to'g'ri) — dona | Устки петля (тўғри) — дона |
| Крючок мебельный — шт | Mebel ilgagi — dona | Мебел илгаги — дона |
| Кромка ПВХ 1×19 — рулон | Kromka PVX 1×19 — rulon | Кромка ПВХ 1×19 — рулон |
| Крепеж / Метизы | Mix va Samorezlar | Мих ва Саморезлар |

- Qidiruvda istalgan yozuvda yozish mumkin: «Ustki petlya», «Устки петля» yoki «Петля накладная» — bot bir xil
  mahsulotni topadi. AI yordamchi ham sizning tilingiz va yozuvingizda javob beradi.

## ❌ Qoldiq hech qachon 0 dan pastga tushmaydi

- Har qanday **📤 Chiqim**, **⚖️ qoldiqni kamaytirish**, **o'tgan kirimni o'chirish yoki kamaytirish** oldidan bot
  qoldiqni Google Sheets dan **yangidan** o'qiydi. Qoldiq manfiy bo'lib qolsa — amal **bajarilmaydi** (karta ham
  chiqmaydi) va shunday xabar keladi:
  *«❌ Mumkin emas! «{mahsulot}» omborda faqat 5 dona mavjud. 8 dona chiqim qilinsa qoldiq manfiy (-son) bo'lib
  qoladi. Qoldiq minimal 0 ga tushishi mumkin!»*
- «✅ Tasdiqlash» bosilganda ham qoldiq yana tekshiriladi (shu orada o'zgargan bo'lishi mumkin).
- **Google Sheets ning o'zida** ham himoya bor: «Расход» → Количество va «Приход» → Количество ustunlariga
  qo'lda qoldiqni manfiy qiladigan son kiritilsa, jadval uni **rad etadi**. «Остатки и Расходы» → «Остаток на
  складе» (formulali ustun) qo'lda o'zgartirilmoqchi bo'lsa — ogohlantirish chiqadi.

## 📊 Jonli Dashboard, 📄 PDF / CSV, uzun ro'yxatlar

| Misol | Natija |
|---|---|
| «Jonli dashboardni och», «Grafiklarni ko'rsat», «Открой живой дашборд» | **📊 Jonli Dashboardni ochish** tugmasi (1 bosish) |
| «Tanqis mahsulotlarni PDF qilib tashla» | 📄 PDF fayl |
| «Ombor qoldiqlarini CSV da ber» | 📊 CSV fayl (Excel) |
| «Do'konlar qarzi PDF hisobotini yubor» | 📄 PDF |
| «Top mahsulotlar oxirgi 30 kun» | 🏆 ABCD reyting |

Tahliliy javoblar ostida **📊 Jonli Dashboard** va **📄 Batafsil** tugmalari chiqadi. 10 tadan ortiq qatorli ro'yxat
sahifalarga bo'linadi: **⏪ Boshiga · ⬅️ Orqaga · 📄 1 / N · Oldinga ➡️ · Oxiriga ⏩** va **📄 PDF · 📊 CSV**.

## 📝 Yo'qlama (Admin)

| Misol | Natija |
|---|---|
| «Bugun hamma keldi, faqat Sardor kelmadi» | 🟢 hammasi, 🔴 Sardor |
| «Olmos sababli kelmadi, qolganlar ishda» | 🟡 Olmos, 🟢 qolganlar |
| «Kecha hamma ishda edi» | Kechagi kun — 🟢 hammasi |
| «… va Bossga yubor» | Saqlangach Bossga (kuniga faqat 1 marta) |

Ismlar ishchilar ro'yxatidan taxminiy topiladi; karta ✅ bilan tasdiqlanadi. Shanba — faqat kelganlar belgilanadi.

## 💳 Do'konlarga qarz (nasiya)

Ikki varaq avtomatik: **«Долги магазинам»** (jurnal) va **«Баланс магазинов»** (har do'kon — 1 qator, formulalar bilan).

| Misol | Kim | Natija |
|---|---|---|
| «Akfa do'konidan 3 mln 200 mingga qarzga furnitura olindi» | Admin | Qarz +3 200 000, Bossga xabar |
| 📥 Kirim savatida **💳 Qarzga olindi?** → ✅ | Admin / Sklad | Har do'kon bo'yicha qarzga yoziladi |
| «Qaysi do'konlardan qancha qarzimiz bor?» | Boss / Admin | Do'konlar bo'yicha (+ PDF / CSV) |
| «Akfa do'konidan qancha qarz qolgan?» | Boss / Admin | Shu do'kon |
| «Akfa do'koniga 1 mln to'landi» | Boss / Admin | Qarz kamayadi |
| «Akfa do'konining qarzi yopildi» | Boss / Admin | Qarz → 0 so'm |
| «Barcha do'konlar qarzini nolga tushir» | Boss / Admin | Hammasi → 0 |

Har bir yozuv karta (✅) orqali; Boss va Admin xabar oladi; Jonli Dashboardda **💳 Do'konlarga qarz** ko'rsatkichi.

### 🏪 Do'konlar va qarz yozuvlarini boshqarish (Admin, to'liq CRUD)

| Ayting / yozing | Nima bo'ladi |
|---|---|
| «Yangi do'kon qo'sh: Ideal Furnitura», «Akfa do'konini ro'yxatga qo'sh» | Do'kon xaridsiz ham ro'yxatga olinadi (qarz 0): «Баланс магазинов» + Справочник «Поставщики». O'xshash nom bo'lsa bot so'raydi |
| «Qaysi do'konlar bor?», «Akfaning yozuvlarini ko'rsat», «Kechagi to'lovlarni top», «Petlya yozilgan qarzni top» | Do'konlar balansi yoki «Долги магазинам» dagi yozuvlar (#raqam, sana, summa, izoh) |
| «Akfa do'koni nomini Akfa Plast deb o'zgartir» | Nom HAMMA joyda: Долги магазинам, Баланс магазинов, Справочник, Приход, bot bazasi — formulalar buzilmaydi |
| «Kecha Akfa do'koniga yozilgan 3 mln 200 ming qarzni 2 mln 800 mingga o'zgartir» | Shu yozuv topiladi, karta: 3 200 000 → 2 800 000, do'kon qarzi qayta hisoblanadi |
| «Bugungi Ali do'koni to'lovini 1 mln 500 ming qil», «Akfa xarid izohini 30 ta petlya deb tahrirla» | To'lov summasi / izoh / sana tahrirlanadi |
| «Bugungi Akfa do'koniga yozilgan qarz yozuvini o'chirib tashla», «Kecha kiritilgan Ideal to'lovini o'chir» | Qator varaqdan butunlay o'chadi (bo'sh qator qolmaydi), balans qayta hisoblanadi |
| «Akfa do'konini tizimdan butunlay o'chirib tashla» | Do'kon va uning barcha yozuvlari o'chiriladi. Qarzi bo'lsa kartada: «⚠️ Diqqat: bu do'kondan … so'm qarz bor!» |

- Bir nechta yozuv mos kelsa bot ularni **#raqam** bilan ko'rsatadi — «#12 ni o'chir» deb tanlang.
- Hech narsa **✅ Tasdiqlash** bosilmaguncha yozilmaydi. Karta eskirgan bo'lsa (yozuv boshqa joyda o'zgargan)
  bot bajarmaydi va qayta so'rashni aytadi. Qarz hech qachon manfiy bo'lib qolmaydi.
- Boss do'konlar va yozuvlarni ko'ra oladi va qarzga to'lovni yozadi; qo'shish / tahrirlash / o'chirish — Admin.

## 🧾 Boshqa xarajatlar va 🏷 kategoriya

| Misol | Natija |
|---|---|
| «Benzinga 150 ming ketdi» | ⛽ Yoqilg'i / Benzin, izoh avtomatik |
| «Svetga 400 ming to'ladik» | 🏢 Xona / Ofis (kommunal) |
| «Usta tushligiga 80 ming» | 📌 Boshqa: «Ustalar tushligi» |
| «Yangi kategoriya qo'sh: Bo'yoq va laklar» | 🏷 karta → menyular, hisobotlar, dashboardda |

## 📥 Kirim (Приход)

| Misol | Izoh |
|---|---|
| «Omborga 20 ta petlya 4500 so'mdan kirim qil, Alkan Groupdan» | Bitta karta |
| «3 karobka samorez keldi, karobkasi 90 ming, Rustam do'kon» | Karobka → dona avtomatik |
| «10 ta akfix kirim qil, Bozordan» | Narx aytilmasa — oxirgi narx 🔁 |
| «5 ta skotch kirim, narxi keyin» | Narxsiz (sariq), keyin 💰 narx |
| «20 ta petlya va 2 kg samorez kirim qil, Alkan» | 2 ta karta |

## 📤 Chiqim (Расход)

| Misol | Izoh |
|---|---|
| «5 ta samorez Olimjon ustaga chiqim qil» | Qoldiq tekshiriladi |
| «Shavkatga 2 ta akfix, sex uchun» | Izoh bilan |
| «Omborga 20 ta petlya 4500 dan kirim qil va 5 ta samorez Olimjon ustaga chiqim qil» | Zanjir: 2 karta |

## ✏️ Bugungi va o'tgan yozuvlarni tahrirlash / 🗑 o'chirish

| Misol | Nima bo'ladi |
|---|---|
| «Kechagi akfix kirimini o'chir» | Kechagi akfix kirimlari topiladi; bir nechta bo'lsa — ro'yxat, qaysi biri so'raladi |
| «Kecha kiritilgan akfix kirimini o'chirib, bugunga 15 ta yangidan kirim qil» | 2 karta: o'chirish + yangi kirim |
| «25-noyabrdagi petlya kirimi 20 emas, 25 ta edi» | Miqdor tahrirlanadi |
| «Bugungi skotch kirimining narxi 12 ming» | Narx yoziladi, narxsiz ro'yxatdan chiqadi |
| «Olimjonga bergan samorez 5 emas 3 ta edi» | Chiqim miqdori tahrirlanadi |
| «Kechagi Shavkat chiqimini o'chir» | Chiqim qatori o'chiriladi |
| «Kechagi benzin xarajatini 350 ga o'zgartir» | 🧾 summa 350 000 |
| «Bugungi suv xarajatini o'chir» | 🧾 qator o'chiriladi |
| «Kechagi do'kon xarajatini 520 qil» | 🏪 kun summasi |
| «24-noyabr do'kon xarajatini o'chir» | 🏪 kun tozalanadi (yana sariq — kiritilmagan) |

O'chirilgan qator jadvaldan butunlay olib tashlanadi (Table1 / Table2 ichida bo'sh qator qolmaydi), qoldiq,
o'rtacha narx va status formulalar bilan qayta hisoblanadi, narxsiz kirimlar ro'yxati moslanadi. **Bossga
yuborilgan do'kon kuni** o'zgartirilsa yoki o'chirilsa — AI **sabab** so'raydi va Boss / Adminga ✏️ tuzatish xabari
boradi. Har bir o'zgarish audit jurnaliga yoziladi; Jonli Dashboard, hisobotlar va qoldiq so'rovlari darhol yangi
raqamlarni ko'rsatadi.

Menyu orqali ham (AI siz, Admin va Sklad nazoratchisi): **📦 Mahsulotlar → 🗂 Yozuvlarni tahrirlash**.

## 📦 Katalog, narx, ustalar, birliklar

| Misol | Izoh |
|---|---|
| «Yangi mahsulot: Petlya 35mm, dona, minimal 50 ta» | Kategoriya avtomatik, Мин. остаток > 0 majburiy |
| «Kromka Noch koma 1/19 qo'sh, minimal 2 rulon» | 🎞 Кромка ПВХ, рулон |
| «Petlya 35mm nomini Петля накладная 35мм ga o'zgartir» | 4 ta varaqda |
| «Ruchka 224 mahsulotini o'chir» | Остатки va Справочник dan |
| «Akfix qoldig'iga 5 ta qo'sh» / «Akfixdan 3 tani ayir» | ⚖️ Qoldiqni to'g'rilash |
| «Skotch kirimiga narx qo'y: 12000» | 💰 Narxi yo'q tovar |
| «Ustalar ro'yxatiga Bekzodni qo'sh» / «Bekzodni ustalardan o'chir» | 👷 Ustalar |
| «O'lchov birligi «litr» qo'sh» | 📏 Birliklar |

## 🏪 Do'kon va 🧾 Boshqa xarajatlar

| Misol | Izoh |
|---|---|
| «Bugungi do'kon xarajati 450» | 450 000 so'm |
| «Kechagi do'kon xarajati 380 ming edi» | O'tgan kun |
| «Damas benzin 120 ming» | 🧾 Топливо / Бензин |
| «Stanok ta'miri 300, kecha» | 🧾 Ремонт |

## 📊 Tahlil va savollar

| Savol | Javob |
|---|---|
| «Omborda akfix qancha qoldi?» | Qoldiq, Мин. остаток, o'rtacha narx |
| «Qaysi mahsulotlar tanqis?» | Tanqis tovarlar |
| «Ombor qiymati kategoriyalar bo'yicha» | So'm, kategoriyalar bo'yicha |
| «Narxi kiritilmagan kirimlar bormi?» | Sana, mahsulot, miqdor |
| «Shu hafta qanday yangi mahsulotlar qo'shildi?» | 🆕 yangi mahsulotlar |
| «Kecha omborga qancha kirim, qancha chiqim bo'ldi?» | Kirim / chiqim summalari |
| «Shu oy do'konga qancha ketdi?» / «O'tgan oy boshqa xarajatlar?» | 🏪 / 🧾 |
| «Bu hafta kim necha kun kelmadi?» / «Noyabr maoshi qancha?» | Davomat / maosh |

## Boshqa rollar (AI siz)

| Rol | Nima qiladi |
|---|---|
| 📈 Boss | 📊 Qoldiqlar, 🔎 Davomat tahlili, 📈 Xarajat tahlili, hisobotlar; mahsulot nomini yozsa — qoldig'i |
| 📦 Sklad nazoratchisi | 📥 Kirim, 📤 Chiqim, 📦 Mahsulotlar (🗂 yozuvlarni tahrirlash ham), 📝 Yo'qlama, 🏪, 🧾 — tugmalar orqali |
| 👷 Usta | 📊 Qoldiqlar va 📤 Chiqim — tugmalar orqali (narxsiz) |
| 🧑‍🔧 Ishchi | 📅 Mening davomatim, 📊 Qoldiqlar |

Hamma rollar uchun til: «Tilni rus tiliga o'zgartir» deb **yozish** (API siz) yoki `/lang`; `/help` — rolga mos
qisqa yo'riqnoma.

## 🔕 Bossga yuborilmasin, 🧠 tahlil pufagi, 📦 sklad PDF xabarlari

- Har bir tasdiqlash kartasida **[🔕 Bossga yuborilmasin]** tugmasi bor (bosilsa — **[🔔 Bossga yuborilsin]**).
  Ovoz / matnda ham bo'ladi: «Akfadan 1 mln qarzga oldik, **buni bossga yuborma**», «… **bossga yuborilmasin**».
  Yozuv odatdagidek saqlanadi (Google Sheets + SQLite + Dashboard), faqat Boss va Admin nusxasiga xabar ketmaydi:
  «✅ Saqlandi (Bossga yuborilmadi)».
- So'rov yuborilganda **🧠 Tahlil qilyapman...** pufagi chiqadi va bosqichlar almashadi
  (🔍 Ma'lumotlarni tekshiryapman → ⚙️ Hisob-kitob → ✍️ Javob). AI vaqtincha band bo'lsa so'rov o'zi navbatda
  kutadi (5 → 12 → 25 → 45 → 60 s): «⏳ Murakkab so'rov chuqur tahlil qilinmoqda, biroz kuting...». Javob kelgach
  pufak o'chadi.
- «**Dashboard ochilsin**», «Grafiklarni ko'rsat», «Открой дашборд» — darhol bitta ixcham xabar va
  [📊 Jonli Dashboardni ochish] tugmasi (chatdagi «Menu» tugmasi ham Dashboard bo'ladi). Telegram Mini App ni bot
  o'zi ocha olmaydi — 1 marta bosish kerak.
- **Sklad nazoratchisi** (va Admin nusxasi) darhol PDF oladi:
  - ⚠️ biror mahsulot `Мин. норматив` dan pastga tushib **yangi** tanqis bo'lsa — `tanqis_mahsulotlar.pdf`
    (izohda: «Yangi tanqis mahsulot qo'shildi: …»);
  - 🆕 katalogga yangi mahsulot qo'shilsa — `yangi_mahsulotlar.pdf`.
- «Tanqis mahsulotlarni PDF qilib tashla», «Barcha mahsulotlarni CSV da ber» — menyudagi tugmalar bilan aynan
  bir xil fayl (DejaVu PDF / Excel uchun utf-8 CSV), nomlar sizning yozuvingizda to'liq.

## 🌐 Справочник: uch tildagi nom

«Справочник» da «Наименование товара» (rus, asosiy — formulalar shunga bog'liq) yonida ikkita ustun bor:
**Наименование (UZ Lotin)** va **Наименование (UZ Кирилл)**. Bot ularni avtomatik to'ldiradi; jadvalda qo'lda
tuzatsangiz ham bo'ladi — har bir foydalanuvchi o'z yozuvidagi ustundan nomni ko'radi.
Ovoz bilan: «Akfiks kleyining **o'zbekcha** nomini "Akfiks yelim" qil» (faqat lotin ustuni o'zgaradi),
«… **kirillcha** nomini …», yoki asosiy (rus) nomni — barcha varaqlarda.

## 🧸 Yangi oddiy menyular (v18)

| Rol | Asosiy ekran | Qolganlari |
|---|---|---|
| 🏬 Sklad nazoratchisi | 📥 Kirim · 📤 Chiqim · 📊 Qoldiqlar · 🏪 Do'kon xarajati | ⚙️ Qo'shimcha (📦 Mahsulotlar, 🧾 Boshqa xarajatlar, 📝 Yo'qlama…) |
| 👤 Admin | 📥 Kirim · 📤 Chiqim · 📊 Qoldiqlar · 🏪 Do'kon xarajati | 🛠 Boshqaruv (🎭 Rolni sinash, 👥 Foydalanuvchilar, 💳 qarzlar, 📅 Yangi yilga o'tish, tahlillar) |
| 📈 Boss | 📊 Jonli Dashboard · 💳 Do'konlar qarzi · 📈 Hisobot va AI maslahat | 📈 ichida: Qoldiqlar, Davomat / Xarajat tahlili, Top |
| 👷 Ishchi | 📋 Mening davomatim · 💰 Mening hisobim | — |

Kirim va Chiqim qadamlari raqamlangan: **1/4** mahsulot → **2/4** miqdor → **3/4** narx (yoki usta) → **4/4** do'kon (yoki maqsad).
Har qadamda ❌ Bekor qilish bor. «⬅️ Asosiy menyu» — bosh ekranga.

## 🔗 Nomlar avtomatik moslanadi (dublikat yo'q)

- Usta: «Samadga 5 ta petlya chiqim qil», «Samat ustaga berildi» → Справочник dagi **«Самад Уста»**. Yangi usta faqat siz
  tasdiqlasangiz qo'shiladi (kartada «🆕 Yangi usta»).
- Do'kon: «Akfa do'konidan…», «Акфа» → mavjud **«Akfa Plust»**.
- Birlik: «dona», «ta», «шт.» → **шт**; «kilogramm» → кг; «o'ram» → рулон; «to'plam» → комплект; «quti», «karobka» → пачка.
- Menyuda yozilgan noma'lum nom uchun bot o'xshashlarini tugma qilib ko'rsatadi va «🆕 yangi qo'shish» ni so'raydi.

## 🔕 Rahbarga yuborilmasin (sinonimlar)

«Rahbarga yuborma», «Bossga tashlama», «Direktorga xabar berma», «Xo'jayinga yubormang», «Не отправляй руководителю» —
yozuv saqlanadi, Boss / Admin ga xabar ketmaydi. Kartada tugma: **🔔 Rahbarga yuboriladi** ⇄ **🔕 Rahbarga yuborilmaydi**.

## 💳 Qarz sikllari va hisob varaqasi

- «Akfaga 1 mln to'landi» — qisman to'lov: jadvalda qator **sariq**, «Цикл / Статус» = «🟡 Частичная оплата».
- «Akfa do'koni qarzi yopildi» — qarz 0: shu siklning barcha qatorlari **yashil** «✅ Закрыт (sana)»,
  «Баланс магазинов» da «Дата последнего закрытия».
- «Akfa hisobini PDF qilib ber» / «Akfaga qancha qarzmiz, nimalar olingan?» — **faqat oxirgi yopilgandan keyingi**
  xaridlar (sana, tovar, birlik narxi) va to'lovlar, PDF. Boss menyusida: 💳 Do'konlar qarzi → 📄 do'kon nomi.
- Dashboard: har do'kon kartasida yashil to'lov chizig'i va «✅ Oxirgi yopilgan» belgisi.

## 📅 O'tgan sana, 🌐 nom tahriri, 📅 yangi yil, 📈 maslahat

- «25-noyabr sanasiga 10 ta petlya kirim qil» — qator jadvalda o'z sanasi o'rniga qo'yiladi (kelajak sana — yo'q).
- Mahsulot nomini tahrirlash **faqat joriy tilingizdagi** ustunni o'zgartiradi (lotin / кирилл / рус). Boshqa tildagi
  nom uchun avval tilni almashtiring.
- 📅 Yangi yilga o'tish — 1-yanvar 00:05 da avtomatik (yoki 🛠 Boshqaruv → 📅). O'tgan yil varaqlari arxivlanadi va
  qulflanadi; yangi yilga faqat **qoldig'i > 0 va narxi > 0** tovarlar «Начальный остаток» bo'lib o'tadi.
- «Biznesimga maslahat ber», «Pul qayerda muzlab qolgan?» — 📈 aniq raqamlar bilan tavsiyalar
  (o'lik zaxira, qarz o'sishi, eng katta xarajatlar, tanqislar).
- Narxsiz tovarlar eslatmasi endi **1 ta PDF** (narxi_yoq_tovarlar.pdf); tanqis PDF ketma-ket chiqimlarda
  **3 daqiqa** yig'ilib, bitta yangilangan fayl bo'lib keladi.

## 📅 Yil varaqlari, yillik hisobot va yillarni solishtirish (v20)

- Ishchi varaqlar har yil uchun alohida: **«Приход 2026», «Расход 2026», «Остатки и Расходы 2026», «Прочие расходы
  2026», «Долги магазинам 2026», «Баланс магазинов 2026»**. «Справочник» — umumiy. Bot ishga tushganda eski yilsiz
  varaqlarni bir marta «… 2026» ga qayta nomlaydi (formulalar o'zi yangilanadi).
- **1-yanvar 00:05** da (yoki 🛠 Boshqaruv → 📅 Yangi yilga o'tish): Bossga **yillik PDF hisobot**
  (`Ziyo_Zamir_Yillik_Hisobot_2026.pdf`), «… 2027» varaqlari yaratiladi, 2026 varaqlari **yashiriladi** (o'chirilmaydi).
  Yangi yilga faqat qoldig'i > 0 va narxi > 0 tovarlar o'tadi; ochiq do'kon qarzlari «Перенос долга из 2026» bo'lib o'tadi.
- «2026 va 2027 ni solishtir», «O'tgan yilga nisbatan qanday?» — 📅 yillar bo'yicha kirim, chiqim, ombor, ustalar,
  xarajatlar, qarzlar.
- Dashboard: sarlavhada **yil tanlovi**; trendda **14 / 30 kun**; bosiladigan KPI (⚠️ tanqis → ombor jadvali,
  💳 qarz → do'konlar); **🗄 Ombor** jadvali — qidiruv va «Faqat tanqis» filtri; 🏦 kapital ulushi.

## 👷 Ustalar va ⚖️ tuzatishlar

- «Somadga», «Samadjon», «Самад» → **«Самат уста»**; «Bekzod» → «Бегзод уста»; «Dilmurot» → «Дилмурод уста».
  Yangi usta faqat tasdiqlansa Справочник «Мастера» ga qo'shiladi.
- «Корректировка остатка (+/−)» — usta emas: ro'yxatlarda, moslashda va Dashboard «Ustalar bo'yicha sarf» da yo'q.

## ↩️ Xato yopilgan qarzni qaytarish

- Yopilgan qarzning to'lov yozuvini o'chirsangiz yoki summasini kamaytirsangiz, sikl **to'liq qayta ochiladi**:
  qatorlar «🔴 Активный долг», yashil fon oq bo'ladi, «Дата последнего закрытия» oldingi yopilishga qaytadi (yoki
  bo'shaydi), Dashboard dan «yopilgan» belgisi yo'qoladi.

## 🗂 Справочник ustunlari

`Ед. изм. | Мастера | Ответственные | Наименование товара (RU) | Наименование (UZ Lotin) | Наименование (UZ Кирилл) | Поставщики`
— bot ishga tushganda bir marta shu tartibga keltiradi (ma'lumotlar saqlanadi).

## Sozlamalar (.env)

| O'zgaruvchi | Standart | Izoh |
|---|---|---|
| `GEMINI_API_KEY` | — | https://aistudio.google.com/apikey (kalit bo'lmasa AI o'chiq) |
| `GEMINI_PRIMARY_MODEL` | `gemini-3.5-flash` | `GEMINI_MODEL` berilgan bo'lsa — o'sha |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | Asosiy model 429 / 503 / 404 bersa — darhol shu model |
