# 🚀 QuickVocab

💻 **Windows 10/11** · 🆓 **Bepul** · ⚡ **0.0% idle CPU**

Tezkor popup tarjimon va shaxsiy lug‘at dasturi — hech qanday brauzer ochmasdan, istalgan dastur ichida ishlaydi.

## ✨ Nimalar qiladi?
- 🔤 Matnni belgilab **`Alt+T`** bossangiz, inglizcha ↔️ o‘zbekcha tarjimasi chiqadi (ixtiyoriy: ikki marta **`Ctrl+C`**)
- 📸 **`Alt+S`** bilan ekrandagi rasm/matnni belgilab tarjima qiladi (Windows OCR)
- 🔁 **`Alt+R`** belgilangan matnni to‘g‘ridan-to‘g‘ri tarjimasiga almashtiradi
- ⚡ **`Alt+Shift+Q`** — tezkor qidiruv/tarjima oynasi (Spotlight)
- 🧠 So‘zlarni saqlab, **kartochkalar (flashcard)** bilan yodlash va **Anki (.csv)** eksport qilish mumkin
- 🔊 Yagona inglizcha so‘zlar uchun **IPA transkripsiya**, audio talaffuz va misol gaplar

## 📥 Yuklab olish
👉 **[QuickVocab v1.0.0 — Yuklab olish (`QuickVocab_Setup.exe`)](https://github.com/QuvonchbekQosimov/QuickVocab/releases/tag/v1.0.0)**

> ⚠️ **Windows ogohlantirsa:** `More info` → `Run anyway` bosing (dasturga raqamli imzo qo‘yilmagan).  
> 🔒 **Maxfiylik:** Tarjima uchun matn internetdagi tarjima xizmatiga (Google Translate / MyMemory) yuboriladi — parol, karta raqami va maxfiy ma’lumotlarni belgilamang.

## 🙏 Fikr-mulohaza
Bir hafta ishlatib ko‘rib, nimasi yoqmaganini yoki qanday funksiya kerakligini [Issues](https://github.com/QuvonchbekQosimov/QuickVocab/issues) bo‘limida yozsangiz, juda yordam bo‘ladi!

---

## 🛠 Dasturchilar uchun

### Ishga tushirish
```bat
pip install -r requirements.txt
run.bat
```
Yoki:
```bat
python -m app.main
```

### Testlar
```bat
python -m pytest -v
```

### Installer yig‘ish
```bat
build_installer.bat
```
Tayyor o‘rnatuvchi `dist\QuickVocab_Setup.exe` da yaratiladi (`build_exe.bat` esa faqat `dist\QuickVocab\QuickVocab.exe` ni yig‘adi).

### Barqarorlik va xavfsizlik
- Windows 11 `StartupApproved\Run` auto-heal + single instance (`Local\` mutex)
- Sleep/Hibernate’dan keyin hotkeylarni avtomatik qayta ro‘yxatdan o‘tkazish (retry bilan)
- 5 daqiqalik yengil watchdog (hotkey + `WH_KEYBOARD_LL` hook + autostart nazorati)
- Global crash shield va rotatsion jurnal (`%APPDATA%\QuickVocab\app.log`, 1 MB × 2)

### Ma’lumotlar joylashuvi
- `%APPDATA%\QuickVocab\settings.json` — sozlamalar
- `%APPDATA%\QuickVocab\cache.db` — tarjima keshi (SQLite WAL, max 5000)
- `%APPDATA%\QuickVocab\vocab.db` — shaxsiy lug‘at (SQLite WAL)
- `%APPDATA%\QuickVocab\app.log` — jurnal (1 MB × 2)
- `%TEMP%\QuickVocab\audio\` — keshlangan talaffuz audio fayllari (20 MB limit)

## 📄 Litsenziya
[MIT License](LICENSE) — © 2026 Quvonchbek Qosimov
