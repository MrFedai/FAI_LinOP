# FAI_LinOP — yol haritası (v4.4.3 → v4.7.0)

**Onaylı: V1–V25 kullanıcı tarafından onaylandı (23.12.2026). Açık kararlar A1–A3 sürüyor.**

Kaynak: `/yol`, 23.12.2026, insansız: öneriler dolduruldu, kullanıcı sonradan hepsini onayladı. Değiştirme: `/yol guncelle`. Yürütme: `/surum vX.Y.Z`. Yayın kullanıcıda.
`/yol` v1.0.0 altı projeler için yazılmış; betiği burada "proje zaten ≥ v1.0.0, sonraki liste elle yazılır" diyor. Hedef bu yüzden ayrı karar (V1).

## Onaylanan kararlar (25 · kullanıcı · 23.12.2026)

| No | Sürüm | Karar | Neden | Öbür seçenekler |
|---|---|---|---|---|
| V1 | hepsi | Hedef v4.7.0: gerçek makinede kanıtlı, kararlı 4.x | v1.0.0 geçildi; eksik olan özellik değil kanıt | v5.0 yeni özellik hedefi · hedefsiz, yalnız sıradaki sürüm |
| V2 | v4.5.0 | Önce geri alma / devam / zaman aşımı açıkları | sahibin öncelik 1'i: ayarları korumak | önce ekran işleri · önce native test |
| V3 | v4.5.0 | Zaman aşımında süreç ağacı gezilir, yeni süreç grubu açılmaz | sudo parola istemi terminali kaybetmesin | süreç grubu · bugünkü hali |
| V4 | v4.5.0 | Devam zinciri okunur, günlük yeniden yazılmaz | eski koşular bozulmaz | tamamlananları yeni günlüğe kopyala |
| V5 | v4.5.0 | Yarım modül FAILED kalır + `partial` alanı | eski okuyucu bozulmaz | yeni durum değeri |
| V6 | v4.5.0 | Yarım geri alma kaldığı yerden sürer | yasaklamak kullanıcıyı yarım durumda bırakır | ikinci denemeyi reddet · baştan yap |
| V7 | v4.5.0 | Yedek doğrulanmazsa GNOME ayarı yüklenmez | yedeksiz değişiklik yok (D10) | uyar, devam et |
| V8 | v4.5.0 | Yalnız Snapshot seçiliyse baştaki atlanır | aynı sistemin iki kopyası | ikisi de alınsın |
| V9 | v4.5.0 | PKGBUILD incelemeden sonra değiştiyse o paket kurulmaz | onaylanan metin kurulmalı | uyar, kur · yeniden sor |
| V10 | v4.5.0 | Yansı hatası yükseltmeyi durdurmaz, kilit hatası durdurur | yansı isteğe bağlı | ikisi de durdursun |
| V11 | v4.5.0 | Masaüstü metapaketleri her masaüstünde korunur | D37 "her zaman" diyor | yalnız etkin masaüstü (bugün) |
| V12 | v4.5.0 | `grub-mkconfig` → `/boot` ve `timedatectl set-time` reddedilir | D41'in sözü; bugün kullanılmıyor | dokunma |
| V13 | hepsi | Denenmeyen satır NATIVE NOT TESTED kalır, yayını yine sahip seçer | kural 3 ve 7 | native test olmadan sürüm kapanmasın |
| V14 | v4.5.0 | Yeni özellik yok, sürüm no yine ara sürüm (4.5.0) | davranış değişiyor, yalnız düzeltme değil | v4.4.4 |
| V15 | v4.6.0 | Ekran, belge ve test yalıtımı tek sürüm | aynı dosyalar, küçük işler | v4.5.0'a kat · ertele |
| V16 | v4.6.0 | Flathub "hayır"ı yalnız o koşuda geçerli | profile yazılırsa uygulama sessizce hiç gelmez | profile yaz |
| V17 | v4.6.0 | "Evet"ten sonra yalnız yeni paketler basılır | aynı satır iki kez okunuyor | özet baştan basılsın |
| V18 | v4.6.0 | Açılış ölçüsü çağrı sayısı, süre değil | makineden bağımsız test | saniye eşiği |
| V19 | v4.6.0 | Hata nedeni Deferred dosyalarda da düzelir | tek satırlık aynı iş, tarama testi sade | yalnız akıştakiler |
| V20 | v4.6.0 | Ağ denetimi dağıtımın kendi adresinden başlar | Ubuntu'da Arch adresi yanıltıcı | bugünkü sıra |
| V21 | v4.6.0 | Belge örneği gerçek çıktıdan, kişisel bilgi çıkarılarak | repo herkese açık | elle yazılmış örnek |
| V22 | v4.7.0 | Kanıt sürümü, yeni özellik yok | masaüstü satırlarının hiçbiri gerçek sistemde denenmedi | özellik sürümü |
| V23 | v4.7.0 | `linop check --report`: yerel dosya, kimlik bilgisi yok, ağ yok | sonuç aktarmak kolaylaşsın, gizlilik kalsın | elle kopyala · yeni komut yok |
| V24 | v4.7.0 | Kontrol listesi ≤ 30 dakikaya kısalır (tahmin) | uzun liste yapılmadan kalıyor | tam liste kalsın |
| V25 | v4.7.0 | Sonuç dosyası varsa işlenir; yoksa NOT TESTED kalır, sürüm kapanır | koşu seni beklemesin | sonuç gelmeden kapanmasın |

## Merdiven
<!-- Tabloyu betikler okur (skills/yol/on.py): işaretler ve dört sütun adı değişmez. Durum: hazır | taslak | bitti.
     hazır = `/surum` soru sormadan başlar · taslak = kararlar tam, iş kaba; önce `/yol guncelle`.
     v1.0.0 satırı: bu depoda v1.0.0 yayını yok, numara geçilmiş. Betik tabloda v1.0.0 aradığı için duruyor; plan değildir. -->

<!-- yol:tablo -->
| Sürüm | Liste | Durum | Tema |
|---|---|---|---|
| v1.0.0 | — | bitti | numara geçildi (proje v4.4.3'te); yalnız betik için |
| v4.5.0 | `~/fai_notes/fai-linop/V450_LISTE.md` | bitti | sağlam koşu ve geri dönüş |
| v4.6.0 | `~/fai_notes/fai-linop/V460_LISTE.md` | bitti | tutarlı ekran, doğru belge, yalıtılmış test |
| v4.7.0 | `~/fai_notes/fai-linop/V470_LISTE.md` | taslak | gerçek makine kanıtı |
<!-- /yol:tablo -->

## Hedef tanımı (v4.7.0, V1)
1. Yarıda kesilen koşu kaç kez sürdürülürse sürdürülsün, tamamlanmış adım yeniden yapılmaz (birim testi).
2. Yarım kalan geri alma ikinci denemede tamamlanır; arada değiştirilen dosyanın üstüne yazılmaz (birim testi).
3. Zaman aşımından sonra linop'un başlattığı süreç ya durur ya da adıyla raporlanır.
4. Kullanıcının onayladığı metin ile kurulan şey aynıdır ya da kurulum yapılmaz.
5. Bir koşuda aynı soru iki kez sorulmaz, aynı kurulum satırı iki kez basılmaz.
6. Birim testleri ana makinenin ayarlarından etkilenmez; beş konteyner yeşil.
7. Uyumluluk tablosunda her masaüstü satırı ya kanıtlı ya da açıkça NOT TESTED.
- v4.7.0'da yok: sürücü kurma, oyun, Hyprland, monitör kipi, güvenlik sertleştirme (D38) · üçüncü taraf Hyprland temaları (D24) · Windows / macOS (D31).

## Kararlar
V1–V25 yukarıdaki tabloda (kullanıcı · 23.12.2026). Yazılı olanlar yeniden sorulmadı:

| No | Karar | Bağladığı sürüm | Kim · tarih |
|---|---|---|---|
| K1 | D1–D41 aynen geçerli (`CLAUDE.md`) | hepsi | kullanıcı · 22.12.2026'ya dek |
| K2 | Deferred modüller (D38) akışa dönmez | hepsi | kullanıcı · 11.12.2026 |
| K3 | main, etiket, yayın ve native test sahipte (D20, D33) | hepsi | kullanıcı · 28.11.2026 |

## Yetki sınırı
**Orkestratör kendi karar verir** (sormaz, durum notuna tek satır yazar):
- Dosya / modül yapısı, adlandırma, test tasarımı, maddeyi görevlere bölme, sıra ve öne çekme.
- Kararlarda yazmayan, geri alınabilir ayrıntı: en yalın seçenek; "Sorulmadan" diye yazılır.
- Bitti şartını bozmayan küçük kapsam kesimi: kalan iş sonraki listenin "Sonra bak"ına.
- Kural-kararın hangi dalının geçerli olduğu; **A** işaretli adayın testle doğrulanıp doğrulanmadığı.

**Mutlaka durur, sorar:**
- D1–D41 ya da bu dosyadaki bir kararla çelişen bulgu; hedef tanımını ya da sürüm temasını değiştiren şey.
- Dotfile içeriği (D8 / D18), yeni soru ya da ekran, yeni bağımlılık, yeni dış hizmet, kişisel veri.
- Geri dönüşsüz iş: günlük / yedek / profil biçimini kırma, güvenlik gevşetme.
- main, etiket, publish, gerçek makinede `linop` çalıştırma: her zaman kullanıcıda.

## Açık kararlar
Önerilmedi; yalnız sahip bilir. v4.5.0 ve v4.6.0'ı bağlamaz.
- **A1 (v4.7.0) · CEVAPLANDI (kullanıcı, 23.12.2026):** native test Ubuntu 26.04 dizüstünde yapılır (D20 buna göre güncellenir). NVIDIA ayarları ve sürücü seçimi pasif hale getirilir (kullanıcı: WinOP'ta öyle yapılmıştı "sanırım"; WinOP'ta doğrulanmadı). Ekran bozulması ara ara geliyor, sebebi bulunmadı. Kullanıcının sözü: "ubuntuda yapiilsin ancak nvidia ayalari driver secimleri vb surumler winopda pasif hale gelmisti sanirim bizde oyle yapalim ekran bozunmasi arada geliyor sebebi hala bulunmadi". Listeye işlenmesi: `/yol guncelle`.
- **A2 (v4.7.0) · CEVAPLANDI (kullanıcı, 23.12.2026):** KDE / Xfce testi şimdi yapılmaz; ileride sanal makinede yapılır (Sonra bak). O satırlar v4.7.0'da NOT TESTED kalır, kapanışı bekletmez.
- **A3 (v4.7.0 sonrası) · CEVAPLANDI (kullanıcı, 23.12.2026):** oyun modülü (D38) ve Hyprland temaları (D24) geri gelmez; merdivene konmaz.

## Geçmiş
- 23.12.2026: ilk kurulum, insansız (0 soru, 25 varsayım, 3 açık karar).
- 23.12.2026: kullanıcı 25 varsayımın hepsini onayladı ("Hepsi tamam").
