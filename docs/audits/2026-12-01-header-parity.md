# Audit — HTTP Header Parity vs XHR Browser (HAR x.com)

Tanggal: 2026-12-01
Sumber: `x.com.har` (27 entries, capture user, Chrome/Brave 158 macOS)

## Ringkasan

Analisa HAR memperlihatkan X web client mengirim **XHR/fetch** dengan set dan
urutan header yang berbeda dari yang selama ini kita kirim lewat `curl_cffi`.
Perbedaan paling mencolok: `curl_cffi` otomatis menyisipkan
`upgrade-insecure-requests: 1` dan `sec-fetch-user: ?1` — dua header yang
**hanya muncul pada navigasi halaman**, tidak pernah ada di XHR X asli.

Perubahan dibuat **default OFF** (`HEADER_PARITY=0`) supaya tidak ada risiko
pada produksi; tinggal set `HEADER_PARITY=1` untuk mengaktifkan parity penuh.

## Bukti dari HAR

Entry XHR `POST https://api.x.com/1.1/flow/timeline.json`:

```
accept: */*
accept-encoding: gzip, deflate, br, zstd
accept-language: en-US,en;q=0.9
content-type: application/x-www-form-urlencoded
priority: u=1, i
referer: https://x.com/
sec-ch-ua: "Chromium";v="158", "Not.A/Brand";v="24", "Brave";v="158"
sec-ch-ua-mobile: ?0
sec-ch-ua-platform: "macOS"
sec-fetch-dest: empty
sec-fetch-mode: cors
sec-fetch-site: same-site
x-client-transaction-id: <94 char>
x-csrf-token: <160 char>
x-twitter-active-user: yes
x-twitter-auth-type: OAuth2Session
x-twitter-client-language: id
```

Catatan:
- `accept-language` justru **sama** dengan milik kita (`en-US,en;q=0.9`).
- `authorization` **tidak ada** di `api.x.com` (auth via cookie + csrf);
  endpoint kita tetap `x.com/i/api` yang memang memakai Bearer web.
- `sec-fetch-site: same-site` karena host `api.x.com` (beda host, masih satu
  site); untuk `x.com/i/api` nilai benar adalah `same-origin` (yang kita pakai).
- `sec-gpc: 1` khusus Brave; tidak relevan untuk impersonation Chrome.
- Cookie tidak terekam di HAR ini (`request.cookies` kosong).

## Perubahan

| File | Perubahan |
|---|---|
| `app/config.py` | `DEFAULT_HEADERS` diurutkan ulang mengikuti XHR asli; `accept-encoding: gzip, deflate, br, zstd` eksplisit; env baru `HEADER_PARITY` (default `0`) |
| `app/client_pool.py` | `AsyncSession(default_headers=not HEADER_PARITY)` |
| `app/auth.py` | `make_client()`: `default_headers=not HEADER_PARITY` |
| `app/clients.py` | `_direct_session()` (jalur media): `default_headers=not HEADER_PARITY` |
| `.env.example`, `README.md` | dokumentasi `HEADER_PARITY` |

## Verifikasi

1. **Wire-level diff lokal** (echo server, tanpa x.com): sesi dibuat persis
   seperti pool, request `POST /i/api/graphql/...` dengan `api_headers` +
   TID 94 char, lalu urutan header di wire dibandingkan dengan HAR.
   - `HEADER_PARITY=0`: ada `upgrade-insecure-requests`, `sec-fetch-user`,
     urutan dimulai `sec-ch-ua…`.
   - `HEADER_PARITY=1`: keduanya hilang; urutan
     `accept → accept-encoding → accept-language → origin → priority → referer
     → sec-ch-ua* → sec-fetch-* → user-agent → x-twitter-*` (cocok dengan HAR;
     `content-type`/`authorization`/`x-csrf-token`/TID ditambahkan per-request
     di ekor karena merge header sesi).
2. **Test suite**: `529 passed` (tidak ada regresi).

## Gap residual (belum diubah — butuh keputusan lanjutan)

1. **Versi browser**: curl_cffi 0.13.0 hanya menyediakan profil sampai
   `chrome136`; referensi HAR = Chrome/Brave 158. Upgrade curl_cffi = risiko
   dependensi, bukan flag.
2. **`x-twitter-client-language`**: kita `en`, akun referensi `id`. Bisa dibuat
   env per akun bila ingin meniru locale akun.
3. **Media/CDN** (`video.twimg.com`, `ton.x.com`): HAR memakai
   `sec-fetch-site: cross-site` + `referer: https://x.com/` tanpa `origin`.
   Jalur media kita masih memakai header halaman (`same-origin`, `origin`).
4. **Urutan ekor**: `content-type`/`x-csrf-token`/`authorization`/
   `x-client-transaction-id` berada setelah blok sesi karena mekanisme merge
   curl_cffi; HAR menaruh `content-type` lebih awal dan TID sebelum
   `x-csrf-token`.
5. **Cookie**: HAR tidak merekam cookie sehingga parity cookie tidak bisa
   diverifikasi dari capture ini.
