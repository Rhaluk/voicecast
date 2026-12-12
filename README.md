# VoiceCast

Dublaj sanatçıları için masaüstü stüdyosu. Go, [Wails 3](https://v3.wails.io) ve Svelte 5 ile yazıldı. Ses işleme tamamen bu bilgisayarda yapılır.

## Neler yapar

- Dosyayı içeri aldığınızda hangi aralığın analiz edileceğini sorar: videoyu (ses dosyasında dalga formunu) oynatıp başlangıcı ve bitişi işaretlersiniz, çubuktan sürükleyebilir ya da zamanları elle yazabilirsiniz. Yalnız seçilen aralık ayrıştırılır, yazıya dökülür ve düzenlenir. Tüm dosya için "Tüm dosyayı analiz et" düğmesi vardır; analiz ayarları ekranındaki "Aralığı değiştir" ile başka bir aralık seçilir.
- Videodan veya ses dosyasından arka plan sesini ayırır.
- Karakterleri otomatik bulur, her birinin ses örneğini ve transkriptini çıkarır.
- Her karaktere ayrı bir ses kanalı çıkarır. Aynı anda konuşulan yerleri (iki replik aynı aralıkta, farklı karakterler) MossFormer2 ile bölüp kanallara dağıtır; bir repliği dublajlamak ötekinin sesini silmez. Sesler yanlış karakterlere giderse repliğin altındaki "Sesleri değiştir" ile düzeltilir. Bir ayırma hattı seçiliyse (örn. `pyannote/speaker-diarization-community-1`, Hugging Face'te koşulları kabul edip `.venv/bin/hf download pyannote/speaker-diarization-community-1` ile indirilir) konuşmacılar sesten bulunur, kelimeler konuşmacılara atanır ve çakışmalar kendiliğinden ayrılıp ayrı yazıya dökülür; hat seçili değilse çakışmalar `pyannote/speaker-diarization-community-1`'in segmentasyon ağıyla bulunur (indirilmemişse tüm konuşma taranır, çok daha yavaştır), yalnızca bulunan yerler ayrılıp ayrı yazıya dökülür ve ikinci repliği elle de ekleyebilirsiniz. Eski veya gürültülü kayıtlarda ayırma kusurlu olabilir, sesler birbirine sızabilir. Model ilk kullanımda indirilir (670 MB).
- Hatalı yerleri elle düzeltmenizi sağlar: replik aralığı, karakteri ve metni değiştirilir, yeni replik eklenir veya silinir. Silinen repliğin kayıtları "Ses testi" bölümünde kalır.
- Yanlış karaktere düşen replikleri başka bir karaktere taşıyabilirsiniz: karakter listesindeki her satırın sağındaki ok, o karakterin repliklerini listeleyen bir ekran açar. Repliklerin hepsini ya da tek tek işaretlediklerinizi seçtiğiniz karaktere geçirir; kayıtlar da birlikte gider, repliği kalmayan karakter listeden kalkar. Aynı ekran bir karakteri ikiye ayırmak için de kullanılır: ikinci kişinin repliklerini işaretleyip yeni karaktere taşırsınız.
- Analizin atladığı ya da başka biriyle aynı karaktere koyduğu bir ses için karakter listesinin başlığındaki "+" ile boş bir karakter eklersiniz: adını yazıp replikleri ona verirsiniz. Repliği olmayan bu karakter, replik verilene kadar listede durur ve yanındaki çöp kutusuyla silinir.
- Tek bir karakteri videoyla senkron dinletir.
- Transkript, karakter ayırma ve aynı anda konuşanları ayırma modellerini, parametreleriyle birlikte Ayarlar ekranından değiştirmenizi sağlar.
- Kaydınızın hangi karaktere ne kadar benzediğini ölçer.
- Kaydınızı seçtiğiniz karakterin sesine dönüştürür ve repliğin üstüne yerleştirir.
- Canlı dalga formu ve seviye uyarısıyla kayıt alır ya da dosyadan ses ekler; orijinali, kaydınızı ve sonucu ayrı ayrı dinletir.
- Kayıtları elle düzenlemenizi sağlar: kırpma, kaydırma, düzey, perde, hız, yankı, gürültü azaltma, kompresör.
- Dublajlı videoyu dışa aktarır.
- Tüm sahneyi tek zip'e paketler: başlıktaki "Paketle" ya da proje listesindeki zip simgesi, kesilen videoyu, sesleri, karakter kanallarını, kayıtları ve metinleri (replik, karakter, kelime ve harf sayıları dahil) `voicecast.json` ile `project.json` olarak gömer. Zip'i başlangıç ekranına bırakmak ya da seçmek sahneyi doğrudan stüdyoda açar. Her dosyanın sağlama toplamı doğrulanır; zip değilse, bozuksa, değiştirilmişse, eksik dosya ya da tutarsız metin varsa hangi nedenle açılamadığı söylenir ve hiçbir şey eklenmez.
- Üstteki "Metni dışa aktar" ve "Sesleri dışa aktar" düğmeleri karakterleri tek tek ya da hepsini seçtirir. Metin, uygulamadaki son haliyle (elle düzeltilen metinler, aralıklar ve karakterler dahil) zaman damgalı .txt olarak yazılır: seçilenler tek dosyada ya da her karakter ayrı dosyada. Ses, seçilen her karakter için özgün zamanlamayla bir .wav yazar; istenirse fon müziği ve tüm ses de eklenir.

## Kurulum

Gerekenler: Go 1.26+, Node 20+, [Wails 3 CLI](https://v3.wails.io), [uv](https://docs.astral.sh/uv/) ve ffmpeg. macOS (Apple Silicon) üzerinde denendi.

```sh
brew install ffmpeg uv
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r engine/requirements.txt
uv pip install --python .venv/bin/python --no-deps clearvoice==0.1.2   # konuşma ayırma ağı

# Konuşmacı tanıma modeli
.venv/bin/hf download pyannote/embedding --local-dir models/pyannote-embedding
```

`pyannote/embedding` erişim onayı ister: model sayfasında koşulları kabul edip `.venv/bin/hf auth login` ile giriş yapın.

## Çalıştırma

```sh
wails3 dev       # geliştirme
wails3 package   # bin/voicecast.app
```

Paketlenen uygulama Python motorunu içine almaz. `engine/`, `models/` ve `.venv/` klasörlerini uygulamanın üst klasörlerinde arar; uygulamayı başka yere taşırsanız `VOICECAST_HOME` değişkenini proje klasörüne ayarlayın.

## Kullanılan açık kaynak

| İş | Araç |
| --- | --- |
| Arka plan ayrıştırma | [Demucs](https://github.com/adefossez/demucs) (htdemucs) |
| Transkript ve konuşma algılama | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) |
| Ses izi ve benzerlik | [pyannote.audio](https://github.com/pyannote/pyannote-audio), `pyannote/embedding` |
| Ses dönüştürme | [coqui-tts](https://github.com/idiap/coqui-ai-TTS): kNN-VC, OpenVoice v2, FreeVC |
| Kesme, efekt, miks | ffmpeg |
| İkonlar | [Phosphor](https://phosphoricons.com), [Iconify](https://iconify.design) üzerinden (`frontend/scripts/fetch-icons.sh`) |

Model dosyalarının kendi lisansları vardır; ticari kullanımdan önce kontrol edin.

## Bilinmesi gerekenler

- İlk analiz ve ilk dönüştürme sırasında modeller indirilir.
- Ayarlar ekranı yalnız diskteki modelleri listeler: `models/`, Hugging Face önbelleği ve eklediğiniz klasörler. Yeni model için `.venv/bin/hf download <ad>`.
- Metin çıkarma için faster-whisper, karakter ayırma için pyannote ses izi ya da diarization modeli gerekir. Aynı anda konuşanları ayırmak için MossFormer2 iki konuşmacı modeli (`last_best_checkpoint.pt`) kullanılır.
- Ayarlar `~/Library/Application Support/voicecast/settings.json` dosyasında tutulur.
- Çok kısa replikler yanlış karaktere gidebilir. Replik listesinden karakteri değiştirebilir veya iki karakteri birleştirebilirsiniz.
- Proje klasörü, başka bir aralık seçebilmeniz için dosyanın tamamının sesini (`source.wav`) ve videosunu (`preview.mp4`) da tutar. Seçilen aralığın sesi ve videosu ayrıca yazılır, yani aralık seçilen projeler dosyanın bir kopyası kadar daha yer kaplar.
- Kayıt alırken kulaklık takın, yoksa fon sesi mikrofona girer.
- Bir başkasının sesine dönüştürme yaparken o kişinin ve eserin hak sahibinin iznini alın.

Proje verileri `~/Library/Application Support/voicecast` altında tutulur.
