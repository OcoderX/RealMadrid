# GitHub’ga kod joylash (VS Code ichidan)

Quyidagi yo‘l-yo‘riq `d:\bots\sofascore\RealMadrid` papkangizni GitHub repo’ga chiqarish uchun.

## 1) Tayyorlov

1. Git o‘rnatilganini tekshiring:
   - VS Code → `Terminal` → `New Terminal`
   - `git --version`
2. GitHub akkaunt bo‘lsin.
3. VS Code’da GitHub’ga kirish:
   - O‘ng pastda “Accounts” (odamcha) → `Sign in to GitHub`
   - Brauzerda ruxsat bering.

## 2) Muhim: `config.py` va maxfiy ma’lumotlar

`config.py` ichida token/parol/API key bo‘lsa, uni GitHub’ga qo‘ymang.

Tavsiya:
- `config.py` ichidagi sirlarni `.env` yoki `config_local.py` ga ko‘chiring (GitHub’ga chiqmaydi).
- Repo’ga esa `config.example.py` (namuna) qo‘ying.

Agar `config.py` ichida sir yo‘q bo‘lsa (faqat oddiy sozlamalar bo‘lsa), commit qilish mumkin.

## 3) VS Code ichidan repo yaratish va GitHub’ga chiqarish (eng oson)

1. VS Code → `File` → `Open Folder...` → `d:\bots\sofascore\RealMadrid`
2. Chap panel → `Source Control` (git belgisi)
3. `Initialize Repository` ni bosing
4. `.gitignore` yarating (quyida tavsiya bor) va saqlang
5. `Source Control` → `+` (Stage All Changes)
6. Commit xabari yozing, masalan: `Initial commit`
7. `Commit` ni bosing
8. `Publish to GitHub` ni bosing
   - `Private` (tavsiya) yoki `Public`
   - Repo nomini kiriting
9. VS Code avtomatik `push` qiladi.

Keyingi o‘zgarishlar:
- Stage → Commit → `Sync Changes` (yoki `Push`)

## 4) VS Code terminal orqali (agar “Publish” ishlamasa)

1. GitHub’da yangi repo oching (bo‘sh, README qo‘shmasdan ham bo‘ladi).
2. VS Code terminal:
   - `git init`
   - `git add .`
   - `git commit -m "Initial commit"`
   - `git branch -M main`
   - `git remote add origin <GITHUB_REPO_URL>`
   - `git push -u origin main`

## 5) `.gitignore` uchun tavsiya

Bu papkada `users.db`, `.venv`, `__pycache__` kabi fayllarni GitHub’ga chiqarmaslik yaxshi.
Repo’da `.gitignore` bo‘lsin.

