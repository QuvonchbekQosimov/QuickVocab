# QuickVocab

Windows 11 uchun tezkor, yengil (0.0% idle CPU, <65 MB idle RAM) tizim bo'ylab ishlaydigan popup tarjimon va shaxsiy lug'at boshqaruvchisi.

## Imkoniyatlar
- **Global tezkor tugma:** Standart `Alt+T` (Sozlamalarda jonli o'zgartiriladi) + ixtiyoriy ikki marta `Ctrl+C`.
- **Xavfsiz clipboard capture:** `OpenClipboard` retry, barcha formatlarni zaxiralash/tiklash, modifikator-release himoyasi va `GetClipboardSequenceNumber()` polling (eski matn hech qachon chiqmaydi).
- **Tezkor tarjima dvigateli:** Lokal SQLite LRU kesh (`cache.db`, WAL, max 5000) -> Google Translate GTX -> MyMemory fallback.
- **Parallel lug'at boyitish:** Yagona inglizcha so'zlar uchun `dictionaryapi.dev` dan IPA, audio talaffuz va misol gap (tarjimani bloklamasdan).
- **Premium Windows 11 Dark Fluent UI:** Shimmer yuklanish, 120ms fade+slide animatsiya, multi-monitor/HiDPI clamping, Pin/drag, `Nusxalash`, `Saqlash`.
- **Shaxsiy lug'at (Vocab Manager):** Tezkor qidiruv (`Ctrl+F`), takroriy so'zlardan himoya, o'chirish va **Anki (.csv)** UTF-8 BOM eksport.
- **Barqarorlik:** Single instance (`CreateMutexW` + `QLocalServer`), global crash shield (`%APPDATA%\QuickVocab\app.log`, 1 MB × 2).

## Ishga tushirish
```bat
pip install -r requirements.txt
run.bat
```
Yoki terminaldan:
```bat
python -m app.main
```

## Testlar
```bat
python -m pytest -v
```

## Standalone `.exe` yig'ish
```bat
build_exe.bat
```
Tayyor fayl `dist\QuickVocab.exe` da yaratiladi.

## Ma'lumotlar joylashuvi
- `%APPDATA%\QuickVocab\settings.json` — sozlamalar
- `%APPDATA%\QuickVocab\cache.db` — tarjima keshi (SQLite WAL)
- `%APPDATA%\QuickVocab\vocab.db` — shaxsiy lug'at (SQLite WAL)
- `%APPDATA%\QuickVocab\app.log` — xatolar jurnali (1 MB × 2)
- `%TEMP%\QuickVocab\audio\` — keshlangan talaffuz audio fayllari (20 MB limit)
