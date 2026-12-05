import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, quote_plus, urljoin, urlparse
import xml.etree.ElementTree as ET
import requests

try:
    from googlenewsdecoder import gnewsdecoder
except ImportError:
    gnewsdecoder = None

WIB = timezone(timedelta(hours=7))
NOW_WIB = datetime.now(WIB)
TODAY_STR = NOW_WIB.strftime("%Y-%m-%d")
YESTERDAY_STR = (NOW_WIB - timedelta(days=1)).strftime("%Y-%m-%d")
SEBULAN_LALU_STR = (NOW_WIB - timedelta(days=30)).strftime("%Y-%m-%d")
CUTOFF_WIB = NOW_WIB - timedelta(days=30)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}

KATA_PENTING = {
    "kebijakan": 3, "regulasi": 3, "perpres": 4, "pp ": 3, "permen": 3,
    "undang-undang": 4, "ruu": 3, "apbn": 4, "pajak": 3, "subsidi": 3,
    "inflasi": 3, "investasi": 3, "ekspor": 3, "impor": 3, "tarif": 3,
    "bencana": 4, "gempa": 4, "banjir": 4, "erupsi": 4, "evakuasi": 4,
    "darurat": 4, "tersangka": 3, "korupsi": 3, "kpk": 3, "kejagung": 3,
    "operasi": 3, "penindakan": 3, "sita": 3, "sidang": 3, "putusan": 3,
    "presiden": 2, "wakil presiden": 2, "ratas": 3, "sidang kabinet": 3,
    "papua": 3, "ikn": 2, "haji": 2, "mudik": 2, "energi": 2, "bbm": 3,
}

KATA_SEREMONIAL = [
    "audiensi", "kunjungan kerja", "upacara", "apel pagi", "peringatan hari",
    "sambutan", "silaturahmi", "halal bihalal", "workshop", "bimtek",
    "sosialisasi", "penghargaan", "lomba", "senam", "jalan sehat"
]

KATA_LN = {
    "asean": 4, "asia tenggara": 4, "southeast asia": 4,
    "singapura": 4, "singapore": 4,
    "china": 4, "tiongkok": 4, "beijing": 3,
    "amerika serikat": 4, "united states": 4, "washington": 3, "as ": 2,
    "asia": 3, "jepang": 3, "korea": 3, "india": 3, "malaysia": 3,
    "thailand": 3, "vietnam": 3, "filipina": 3, "brunei": 3, "kamboja": 3,
    "laos": 3, "myanmar": 3, "timor leste": 3, "australia": 2,
    "bilateral": 3, "multilateral": 3, "ktt": 4, "diplomasi": 3,
    "duta besar": 3, "menlu": 3, "luar negeri": 3, "pbb": 3, "g20": 3,
    "apec": 3, "brics": 3, "wni": 3, "ekstradisi": 3, "perbatasan": 3,
}

ABAIKAN_GAMBAR = [
    "favicon", "sprite", "pixel", "spacer", "1x1", "blank.gif",
    "logo", "icon", "avatar", "banner-iklan"
]


def bersihkan_html(teks):
    if not teks:
        return ""
    teks = re.sub(r"<[^>]+>", " ", teks)
    teks = re.sub(r"\s+", " ", teks).strip()
    return teks


def parse_tanggal_wib(date_str):
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(WIB)
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(date_str[:25], fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=WIB)
            return dt.astimezone(WIB)
        except Exception:
            continue
    return None


def bukan_beranda_saja(url):
    parsed = urlparse(url)
    path = (parsed.path or "").strip("/")
    return bool(path)


def gambar_valid_url(url):
    if not url:
        return False
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith(("http://", "https://")):
        return False
    if not bukan_beranda_saja(url):
        return False
    low = url.lower()
    if any(b in low for b in ABAIKAN_GAMBAR):
        return False
    if low.endswith((".svg", ".ico")):
        return False
    return True


def normalisasi_url_gambar(url, base_url):
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    return urljoin(base_url, url)


def buat_url_proxy(url):
    bersih = url.strip()
    if bersih.startswith("//"):
        bersih = "https:" + bersih
    tanpa_proto = re.sub(r"^https?://", "", bersih, flags=re.I)
    return f"https://images.weserv.nl/?url={quote(tanpa_proto, safe='')}&w=800&fit=inside&we"


def buat_url_proxy_2(url):
    bersih = url.strip()
    if bersih.startswith("//"):
        bersih = "https:" + bersih
    tanpa_proto = re.sub(r"^https?://", "", bersih, flags=re.I)
    return f"https://wsrv.nl/?url={quote(tanpa_proto, safe='')}&w=800&fit=inside&we"


def resolve_url_asli(url, session):
    if not url:
        return url
    parsed = urlparse(url)
    if "news.google.com" in parsed.netloc:
        if gnewsdecoder is not None:
            try:
                decoded = gnewsdecoder(url, interval=0.5)
                if isinstance(decoded, dict) and decoded.get("status") and decoded.get("decoded_url"):
                    return decoded["decoded_url"]
            except Exception:
                pass
        try:
            resp = session.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
            if resp.url and "news.google.com" not in urlparse(resp.url).netloc:
                return resp.url
        except Exception:
            pass
    return url


def ekstrak_foto_dari_halaman(url, session):
    resolved_url = resolve_url_asli(url, session)
    try:
        resp = session.get(resolved_url, headers=HEADERS, timeout=12, allow_redirects=True)
        final_url = resp.url or resolved_url
        if resp.status_code != 200 or "news.google.com" in urlparse(final_url).netloc:
            return None, final_url

        html = resp.text[:350000]

        pola_meta = [
            r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image(?::secure_url)?["\']',
            r'<meta[^>]+name=["\']twitter:image(?::src)?["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image(?::src)?["\']',
        ]
        for pola in pola_meta:
            m = re.search(pola, html, re.IGNORECASE)
            if m:
                kandidat = normalisasi_url_gambar(m.group(1), final_url)
                if gambar_valid_url(kandidat):
                    return kandidat, final_url

        imgs = re.findall(
            r'<img[^>]+(?:data-src|data-lazy-src|src)=["\']([^"\']+)["\']',
            html,
            re.IGNORECASE,
        )
        for src in imgs:
            kandidat = normalisasi_url_gambar(src, final_url)
            if gambar_valid_url(kandidat):
                return kandidat, final_url

        return None, final_url
    except Exception:
        return None, resolved_url


def hitung_skor(judul, ringkasan):
    teks = f" {judul} {ringkasan} ".lower()

    skor_p = 0
    tag_isu = []
    for k, bobot in KATA_PENTING.items():
        if k in teks:
            skor_p += bobot
            tag_isu.append(k.strip().upper())

    if skor_p < 4:
        for s in KATA_SEREMONIAL:
            if s in teks:
                skor_p -= 2
                break

    skor_ln = 0
    tag_ln = []
    for k, bobot in KATA_LN.items():
        if k in teks:
            skor_ln += bobot
            tag_ln.append(k.strip().upper())

    return {
        "skor_prioritas": max(0, skor_p),
        "terpenting": skor_p >= 3,
        "tag_isu": list(dict.fromkeys(tag_isu))[:3],
        "skor_ln": skor_ln,
        "luar_negeri": skor_ln >= 3,
        "tag_ln": list(dict.fromkeys(tag_ln))[:3],
    }


def ambil_feed_xml(url, session):
    items = []
    try:
        r = session.get(url, headers=HEADERS, timeout=14)
        if r.status_code != 200:
            return items
        root = ET.fromstring(r.content)
        for item in root.findall(".//item"):
            judul = bersihkan_html(item.findtext("title"))
            link = (item.findtext("link") or "").strip()
            pub = item.findtext("pubDate") or ""
            desc_raw = item.findtext("description") or ""
            desc = bersihkan_html(desc_raw)

            foto_rss = None
            for elem in item.iter():
                if elem is item:
                    continue
                cand = elem.attrib.get("url")
                if cand and gambar_valid_url(cand):
                    foto_rss = cand.strip()
                    break

            if not foto_rss and desc_raw:
                m_img = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', desc_raw, re.I)
                if m_img and gambar_valid_url(m_img.group(1)):
                    foto_rss = m_img.group(1).strip()

            items.append({
                "judul": judul,
                "link": link,
                "pubDate": pub,
                "ringkasan": desc[:240],
                "foto_rss": foto_rss,
            })
    except Exception:
        pass
    return items


def proses_instansi(kl, session):
    nama = kl.get("nama") or kl.get("instansi") or "Instansi"
    kategori = kl.get("kategori", "Kementerian / Lembaga")
    web_url = (kl.get("web") or kl.get("url") or "").strip()
    domain = (kl.get("domain") or "").strip()
    if not domain and web_url:
        domain = urlparse(web_url).netloc.replace("www.", "")
    rss_url = (kl.get("rss") or kl.get("rss_url") or "").strip()
    kata_kunci = (kl.get("kata_kunci") or nama).strip()

    kandidat_items = []
    if rss_url:
        kandidat_items.extend(ambil_feed_xml(rss_url, session))

    if len(kandidat_items) < 6:
        if domain:
            q = f"site:{domain}"
        else:
            q = f'"{kata_kunci}"'
        gnews_url = f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=id&gl=ID&ceid=ID:id"
        kandidat_items.extend(ambil_feed_xml(gnews_url, session))

    hasil_foto = []
    sudah_ada = set()

    for raw in kandidat_items[:20]:
        judul = raw["judul"]
        link = raw["link"]
        if not judul or not link or judul.lower() in sudah_ada:
            continue

        dt_wib = parse_tanggal_wib(raw["pubDate"])
        if dt_wib and dt_wib < CUTOFF_WIB:
            continue
        if not dt_wib:
            dt_wib = NOW_WIB

        sudah_ada.add(judul.lower())

        foto_url = raw["foto_rss"] if gambar_valid_url(raw["foto_rss"]) else None
        final_link = resolve_url_asli(link, session)

        if not foto_url:
            foto_url, final_link = ekstrak_foto_dari_halaman(final_link, session)

        if not foto_url or not gambar_valid_url(foto_url):
            continue

        tgl_str = dt_wib.strftime("%Y-%m-%d")
        sebulan_terakhir = dt_wib >= (NOW_WIB - timedelta(days=30))
        skor = hitung_skor(judul, raw["ringkasan"])

        hasil_foto.append({
            "judul": judul,
            "caption": raw["ringkasan"] or judul,
            "url_foto": foto_url,
            "url_foto_proxy": buat_url_proxy(foto_url),
            "url_foto_proxy_2": buat_url_proxy_2(foto_url),
            "url_sumber": final_link,
            "domain_sumber": urlparse(final_link).netloc.replace("www.", ""),
            "tanggal": tgl_str,
            "waktu_wib": dt_wib.strftime("%d %b %Y, %H:%M WIB"),
            "timestamp": int(dt_wib.timestamp()),
            "hari_ini": tgl_str == TODAY_STR,
            "kemarin": tgl_str == YESTERDAY_STR,
            "sebulan_terakhir": sebulan_terakhir,
            **skor,
        })

        if len(hasil_foto) >= 12:
            break

    hasil_foto.sort(key=lambda x: x["timestamp"], reverse=True)
    return {
        "nama": nama,
        "kategori": kategori,
        "domain": domain,
        "jumlah_foto": len(hasil_foto),
        "foto": hasil_foto,
    }


def main():
    if not os.path.exists("daftar_kl.json"):
        raise FileNotFoundError("daftar_kl.json tidak ditemukan!")

    with open("daftar_kl.json", "r", encoding="utf-8") as f:
        daftar_kl = json.load(f)

    session = requests.Session()
    hasil_semua = []

    for kl in daftar_kl:
        data_kl = proses_instansi(kl, session)
        hasil_semua.append(data_kl)
        print(f"[OK] {data_kl['nama']}: {data_kl['jumlah_foto']} foto")
        time.sleep(0.2)

    output = {
        "terakhir_diperbarui": NOW_WIB.strftime("%d %b %Y, %H:%M WIB"),
        "tanggal_hari_ini": TODAY_STR,
        "tanggal_kemarin": YESTERDAY_STR,
        "batas_sebulan_terakhir": SEBULAN_LALU_STR,
        "total_instansi": len(hasil_semua),
        "total_foto": sum(x["jumlah_foto"] for x in hasil_semua),
        "instansi": hasil_semua,
    }

    with open("data_foto.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
