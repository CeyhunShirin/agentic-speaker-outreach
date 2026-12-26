# Ayrıntılı kurulum ve işletim (Türkçe)

Kısa tanıtım ve bilinen eksikler için [README](../README.md).

Apollo üzerinden konuşmacı adayı bulma, adayları puanlama, Türkçe davet taslağı hazırlama, insan onayıyla Outlook veya Gmail'den gönderme ve yanıtları Excel'e işleme uygulamasıdır. İletişim yalnızca e-posta ile yürür: aday kısa listeye alınınca e-posta bulucu ajan (Apollo, ardından Hunter.io) doğrulanmış kurumsal adresi bulur ve ilk davet taslağı otomatik hazırlanır; gönderim insan onayından sonra yapılır. LinkedIn otomatik mesaj veya scraping yapılmaz.

## Mimari

- **API:** FastAPI + LangGraph (`app.main:app`)
- **Arka plan işleri:** Celery worker ve Celery Beat (`app.tasks:celery_app`)
- **Arayüz:** React + TypeScript
- **Kuyruk:** Redis
- **Ana iş verisi:** `/data/aisummit_konusmacilar.xlsx`
- **Workflow checkpoint:** `/data/langgraph.sqlite3`
- **Yapay zekâ:** `AI_PROVIDER` ile seçilen ana sağlayıcı (Google Vertex AI Model Garden MaaS, Gemini Developer API, doğrudan Z.AI API veya OpenRouter) ve `AI_FALLBACKS` ile sıralı yedekler
- **E-posta bulucu:** Apollo enrichment, bulamazsa Hunter.io Email Finder (`HUNTER_API_KEY`)
- **E-posta:** `EMAIL_PROVIDER` ile Microsoft Graph/Outlook (varsayılan) veya Gmail API
- **RAG:** Yerel SQLite bilgi deposu; API anahtarına bağlı olmayan kelime eşleşmeli arama ve kaynak bağlamı
- **MCP:** `app.mcp_server` ile stdio üzerinden projeyi yöneten araçlar (durum, konuşmacı arama, aday, taslak, bilgi tabanı); gönderim onayı insanda kalır
- **Delegated OAuth token deposu:** `/data/microsoft_oauth_tokens.json` veya `/data/gmail_oauth_tokens.json`
- **Giriş/TLS:** Caddy ve tek kullanıcı Basic Auth

Excel ve checkpoint aynı kalıcı Docker volume'unda tutulur. Bütün Excel yazımları süreçler arası dosya kilidi, geçici dosya doğrulaması ve atomik değiştirme kullanır; Celery worker ayrıca `--concurrency=1` ile çalışır.

LangGraph grafı davet yazımı, kalite kontrolü, kayıt, insan onayı ve teslimat (veya ret) adımlarını yürütür. Hedefleme, Apollo araması, puanlama, e-posta bulma ve yanıt sınıflandırma grafın dışında, normal servis çağrılarıyla çalışır. Her aday `candidate:{aday_id}` thread kimliğiyle ilerler. Checkpoint state yalnız teknik kimlikler ve aşama bilgisi taşır; aday ve mesaj içeriği gerektiğinde Excel'den okunur.

## Yerel kurulum

Gereksinimler: Docker Engine 24+ ve Docker Compose v2.

1. Ortam dosyasını oluşturun:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Caddy için bcrypt parola özeti üretin. PowerShell'de `$` karakterlerinin `.env` tarafından yanlış yorumlanmaması için özeti tek tırnakla yazın:

   ```powershell
   docker run --rm caddy:2.9-alpine caddy hash-password --plaintext "guclu-parolaniz"
   ```

   Çıktıyı `.env` içinde `BASIC_AUTH_PASSWORD_HASH='...'` olarak kaydedin. Kullanıcı adını `BASIC_AUTH_USER` ile belirleyin.

3. En az şu değerleri `.env` içinde tamamlayın:

   - `AI_PROVIDER` ve yalnız o sağlayıcının bilgileri (Vertex için `GOOGLE_CLOUD_PROJECT` + servis hesabı; diğerleri için ilgili API anahtarı). Hiçbiri yoksa uygulama güvenli yerel fallback ile çalışır.
   - `APOLLO_API_KEY` (yoksa fixture modu kullanılabilir)
   - `EMAIL_PROVIDER` ve seçilen sağlayıcının OAuth bilgileri: Outlook için Microsoft Entra tenant/client bilgileri, OAuth redirect URI ve webhook `clientState` sırrı; Gmail için `GMAIL_*` değerleri (bkz. [Gmail yetkilendirmesi](#gmail-yetkilendirmesi))
   - `APP_ADDRESS=:80` (yerel) veya üretimde gerçek alan adı
   - `BASIC_AUTH_USER` ve `BASIC_AUTH_PASSWORD_HASH`

4. Sistemi derleyip başlatın:

   ```powershell
   docker compose up --build -d
   docker compose ps
   ```

   Yerel varsayılan adres `http://localhost` olur. API yalnızca Caddy üzerinden `/api` altında sunulur; Redis, API ve worker portları host'a açılmaz.

5. Logları izleyin:

   ```powershell
   docker compose logs -f api worker scheduler
   ```

## Üretim kurulumu

DNS kaydını VPS IP'sine yönlendirin ve `.env` içinde `APP_ADDRESS=summit.example.com` kullanın. Caddy 80/443 portlarından otomatik TLS sertifikası alır; güvenlik duvarında yalnız SSH, TCP 80, TCP 443 ve UDP 443 portlarını açın.

Microsoft Graph subscription URL'si şu biçimde olmalıdır:

```text
https://summit.example.com/api/webhooks/outlook
```

Bu rota Basic Auth dışında bırakılmıştır. Güvenlik FastAPI tarafındaki Microsoft validation token, sabit zamanlı `clientState` karşılaştırması ve idempotency denetimine dayanır. Diğer tüm arayüz ve API rotaları Basic Auth ile korunur.

### Yapay zekâ sağlayıcısı

Sağlayıcı `AI_PROVIDER` ile seçilir: `vertex_model_garden` (varsayılan), `gemini_api`,
`zai_api` veya `openrouter`. Davet yazımı, kalite kontrolü, puanlama ve yanıt
sınıflandırma aynı sağlayıcıyı kullanır; model adları `WRITING_MODEL` ve
`CLASSIFICATION_MODEL` ile belirlenir (OpenRouter'da `OPENROUTER_MODEL`).
Güncel model adları için sağlayıcının kataloğunu kontrol edin; aşağıdaki adlar örnektir.

#### Yedek sağlayıcılar (`AI_FALLBACKS`)

Ana sağlayıcı hata verirse (model kaldırıldı, kota bitti, zaman aşımı, geçersiz JSON)
istek `AI_FALLBACKS` listesindeki sıradaki rotaya gider. Her giriş `sağlayıcı` veya
`sağlayıcı:model` biçimindedir; model adındaki `:free` gibi ekler korunur:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_MODEL=inclusionai/ling-3.0-flash-sante:free
AI_FALLBACKS=openrouter:openrouter/free,gemini_api:gemini-3.8-flash,zai_api:glm-5.3
```

- Her yedek, o sağlayıcının yukarıdaki anahtarını kullanır; anahtarı olmayan rota
  başlangıçta log'a yazılıp atlanır.
- Hata veren rota 5 dakika atlanır, böylece her istek aynı ölü sağlayıcıyı beklemez.
- Yedeğe geçiş `AI yedek rota kullanıldı`, tüm rotaların düşmesi `Tüm AI rotaları başarısız`
  satırıyla loglanır: `docker compose logs worker api | Select-String "AI "`.
- `/api/health` çıktısındaki `ai_routes` etkin rotaları sırayla gösterir.

Bütün rotalar başarısız olursa LangGraph akışı, Pydantic doğrulaması ve insan onayı
güvenli yerel şablonla çalışmaya devam eder.

### Google Vertex AI Model Garden / GLM

Bu modda API anahtarı kullanılmaz; Google Cloud Model Garden, Application Default
Credentials (ADC) ve servis hesabıyla çağrılır. Varsayılan model
`zai-org/glm-5.2-maas` değeridir; katalogda yeni bir sürüm yayımlandığında yalnız
`WRITING_MODEL` ve `CLASSIFICATION_MODEL` değerlerini güncellemek yeterlidir.

1. Google Cloud projesinde faturalandırmayı ve Vertex AI API'yi etkinleştirin.
2. Model Garden'da **GLM 5.2 API Service** kartını açıp **Enable** işlemini tamamlayın
   ve gerekli model şartlarını kabul edin.
3. Yalnız bu proje için bir servis hesabı oluşturun; hesaba en az Vertex AI User
   (`roles/aiplatform.user`) rolünü verin ve JSON anahtarı indirin.
4. Anahtarı `secrets/google-service-account.json` olarak kaydedin. Bu dizin Git ve
   Docker build context'i dışında tutulur; dosyanın içeriğini `.env` içine yapıştırmayın.
5. `.env` içindeki `GOOGLE_CLOUD_PROJECT` değerini proje kimliğiyle doldurun.
   `GOOGLE_CLOUD_LOCATION=global` ve credential dosya yolu varsayılan olarak hazırdır.
6. Servisleri yeniden oluşturun: `docker compose up -d --build --force-recreate`.
   Dashboard'da **Entegrasyonlar** sayfasındaki yapay zekâ kartının sağlıklı olduğunu
   ya da `/api/health?live=true` çıktısında `"ai": true` döndüğünü doğrulayın.

Google Cloud'un 300 USD Welcome / Free Trial kredisi yönetilen üçüncü taraf/open MaaS
modellerine uygulanmayabilir. GLM API Service'i açmak için ücretli faturalandırmaya
geçmek gerekebilir; Billing Budget ve e-posta uyarısı tanımlayın. Bütçe bir harcama
üst sınırı değildir, bu nedenle ayrıca düşük kota ve düzenli fatura kontrolü kullanın.

### Gemini Developer API

Yerel geliştirme veya API anahtarı gerektiren kurulumlarda Vertex yerine Gemini
Developer API kullanılabilir. Anahtarı Google AI Studio'dan oluşturun ve yalnızca
sunucu tarafındaki `.env` dosyasında saklayın:

```dotenv
AI_PROVIDER=gemini_api
GEMINI_API_KEY=...
WRITING_MODEL=gemini-3.8-flash
CLASSIFICATION_MODEL=gemini-3.8-flash
```

Anahtar frontend koduna veya `VITE_` ile başlayan bir değişkene konulmamalıdır.

### Doğrudan Z.AI / GLM 5.3 API

GLM 5.3 doğrudan Z.AI'nin OpenAI uyumlu HTTP API'si üzerinden de kullanılabilir.
Anahtarı yalnızca sunucu tarafındaki `.env` dosyasında saklayın:

```dotenv
AI_PROVIDER=zai_api
ZAI_API_KEY=...
ZAI_BASE_URL=https://api.z.ai/api/paas/v4
ZAI_REASONING_EFFORT=high
WRITING_MODEL=glm-5.3
CLASSIFICATION_MODEL=glm-5.3
```

Servis `chat/completions` ve JSON modunu kullanır; dönen içerik ayrıca yerel Pydantic
şemalarıyla doğrulanır. `ZAI_REASONING_EFFORT` maliyet/gecikme dengesine göre `low`,
`high` veya `max` olabilir.

### OpenRouter

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=...
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_MODEL=sağlayıcı/model-adı
```

OpenRouter modunda `WRITING_MODEL`/`CLASSIFICATION_MODEL` yerine `OPENROUTER_MODEL` kullanılır.

Bir sağlayıcının anahtarı yalnızca o sağlayıcı `AI_PROVIDER` olarak seçildiğinde veya `AI_FALLBACKS` içinde yer aldığında kullanılır. Örneğin Gemini anahtarı girilip Gemini hiçbir yerde seçilmezse bu anahtar kullanılmaz.

### E-posta bulucu ajan ve otomatik taslak

Konuşmacılar ekranında bir adayı **Seç** ile kısa listeye aldığınızda (`AUTO_OUTREACH_ON_SHORTLIST=true`):

1. Apollo enrichment adayın tam adını, kurumunu ve kurumsal e-postasını arar.
2. Apollo e-posta vermezse ve `HUNTER_API_KEY` doluysa Hunter.io Email Finder kurum alan adıyla arar. Yalnızca Hunter'ın doğruladığı (`valid`) adresler veya her adresi kabul eden (catch-all) alan adlarında güveni `HUNTER_MIN_SCORE` üstündeki adresler kullanılır; kişisel adresler (gmail.com vb.) hiçbir zaman kullanılmaz. Yanlış adrese giden davet geri döner ve gönderen hesabın itibarını düşürür.
3. Adres bulunursa davet ajanı ve kalite ajanı ilk e-posta taslağını hazırlar; taslak **Onay Kuyruğu**'na düşer. Okuyup **Onayla** dediğinizde e-posta Gmail/Outlook'tan otomatik gider.
4. Hiçbir kaynakta adres yoksa aday **MANUEL İNCELEME** durumuna geçer; adresi aday detayından elle girip taslak oluşturabilirsiniz.

Hunter anahtarı [hunter.io](https://hunter.io) hesabınızdaki **API** sayfasındadır; ücretsiz planın aylık arama hakkı sınırlıdır. Her adımın sonucu adayın notlarına yazılır (hangi kaynak, doğrulama durumu, kota/erişim hatası). Aynı aday için iş tekrar çalışırsa ikinci arama veya ikinci taslak oluşmaz.

### Outlook yetkilendirmesi

Önerilen tek-hesap modu `MICROSOFT_AUTH_MODE=delegated` değeridir. Entra uygulamasına delegated `Mail.ReadWrite` ve `Mail.Send` izinlerini ekleyin; uygulama OAuth talebinde `offline_access` ister. Redirect URI'yi hem Entra'da hem `.env` içindeki `OUTLOOK_REDIRECT_URI` değerinde şu şekilde kaydedin:

```text
https://summit.example.com/api/integrations/outlook/oauth/callback
```

Sistem açıldıktan sonra **Entegrasyonlar** sayfasındaki hesap bağlama düğmesiyle tek kurumsal hesaba izin verin. Dönen access/refresh tokenlar Excel'e veya loglara yazılmaz; yalnız `/data/microsoft_oauth_tokens.json` içinde dosya kilidi, atomik değiştirme ve Linux'ta `0600` izniyle tutulur.

Kuruluş politikası delegated OAuth'a izin vermiyorsa `MICROSOFT_AUTH_MODE=application` kullanın, `MICROSOFT_MAILBOX` değerini gerçek posta kutusu adresi yapın ve `Mail.ReadWrite`/`Mail.Send` application izinlerine admin consent verin. Bu modda Exchange application access policy ile uygulamayı yalnız ilgili posta kutusuna sınırlandırın.

Outlook modunda yeni yanıtlar Graph webhook'u ile anında, ayrıca her 5 dakikada bir delta eşitlemesi ve her gece 02:15'te tam uzlaştırma ile alınır. Webhook aboneliği günlük olarak yenilenir.

### Gmail yetkilendirmesi

Outlook yerine tek bir Gmail / Google Workspace hesabı kullanmak için:

1. Google Cloud Console'da Gmail API'yi etkinleştirin ve OAuth consent ekranını yapılandırın.
2. **Web application** türünde bir OAuth istemcisi oluşturun ve yetkili redirect URI olarak şunu ekleyin:

   ```text
   https://summit.example.com/api/integrations/gmail/oauth/callback
   ```

3. `.env` değerlerini doldurun:

   ```dotenv
   EMAIL_PROVIDER=gmail
   GMAIL_CLIENT_ID=...
   GMAIL_CLIENT_SECRET=...
   GMAIL_REDIRECT_URI=https://summit.example.com/api/integrations/gmail/oauth/callback
   GMAIL_CLIENT_STATE=uzun-rastgele-bir-sir
   PUBLIC_WEBHOOK_URL=
   ```

   `GMAIL_CLIENT_STATE`, OAuth `state` değerini HMAC ile imzalamak için kullanılır; uzun ve rastgele olmalıdır. Gmail modunda Graph webhook'u kullanılmadığı için `PUBLIC_WEBHOOK_URL` boş bırakılmalıdır.

4. Servisleri yeniden oluşturup **Entegrasyonlar** sayfasındaki **Gmail hesabını bağla** düğmesiyle izin verin. Uygulama `gmail.compose` (taslak oluşturma/gönderme), `gmail.send` ve `gmail.readonly` kapsamlarını ister; kapsamlar değiştiğinde hesabı yeniden bağlayın; yenileme tokenı `/data/gmail_oauth_tokens.json` içinde Outlook ile aynı kilit/atomik yazma kurallarıyla saklanır.

Gmail'de push bildirimi kullanılmaz: worker her 5 dakikada bir gelen kutusundaki son 30 günün en yeni 50 mesajını tarar; tekrar işlenen mesajlar idempotency denetimiyle atlanır.

Dağıtım öncesi kontrol listesi:

- `docker compose config` hatasız tamamlanıyor.
- Tüm servisler `docker compose ps` çıktısında `healthy` oluyor.
- `/api/health` entegrasyonların fixture/canlı durumunu doğru gösteriyor.
- Apollo canlı modunda auth/kredi kontrolü ve tek aday enrichment smoke testi geçiyor.
- E-posta OAuth bağlantısı (Outlook'ta ayrıca webhook doğrulaması) ve tek onaylı test e-postası çalışıyor.
- `/data` volume'u sağlayıcı tarafında disk şifreleme ve günlük harici yedekleme ile korunuyor.

## İşletim

### RAG ve MCP

Etkinlik brief'i, konuşmacı politikası veya doğrulanmış kurum bilgisini önce RAG deposuna ekleyin. Bu veri yerel `data/rag.sqlite3` dosyasında (Docker'da `/data/rag.sqlite3`) saklanır; vektör/embedding API'si kullanmadığı için LLM sağlayıcısı veya anahtarı değiştiğinde kaybolmaz.

API Caddy'nin Basic Auth koruması arkasında olduğundan istekler kimlik bilgisi taşımalıdır. PowerShell'de:

```powershell
$cred = Get-Credential admin
$doc = @{ title = "AI Summit 2026"; content = "Etkinlik bilgisi ve onaylı mesaj kuralları..." } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost/api/knowledge/documents -Credential $cred -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($doc))

$query = @{ query = "etkinlik kuralları"; limit = 5 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost/api/knowledge/search -Credential $cred -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($query))
```

Not: Windows PowerShell 5.1'de `curl.exe -d '{"title":...}'` biçimi JSON içindeki çift tırnakları kaldırdığı için geçersiz gövde gönderir; `curl.exe` kullanacaksanız JSON'u bir dosyaya yazıp `--data-binary "@belge.json"` ile gönderin.

Mesaj taslağı ve kalite kontrolü, aday/etkinlik bilgisine göre en alakalı üç kaynağı otomatik olarak prompt'a ekler. Arama sözcük örtüşmesine dayanır (kök bulma veya anlamsal benzerlik yoktur): Türkçe çekim ekleri nedeniyle "kural" ile "kuralları" eşleşmez. Belgelerde ve sorgularda adayların/etkinliğin geçireceği anahtar terimleri açıkça kullanın.

#### MCP ile yapay zekânın projeyi yönetmesi

MCP sunucusu her işi uygulamanın API'si üzerinden yapar; bu yüzden web arayüzü, Docker worker'ları ve `/data` içindeki RAG deposuyla aynı veriyi görür. Araçlar:

| Araç | İş |
| --- | --- |
| `get_overview` | Sayılar, açık sorunlar, posta bağlantısı |
| `plan_speaker_search`, `run_speaker_search` | Türkçe komuttan arama planı, Apollo'da keşif (kredi harcar) |
| `list_candidates`, `get_candidate`, `shortlist_candidate`, `enrich_candidate` | Aday işlemleri (`enrich` Apollo kredisi harcar) |
| `create_draft`, `update_draft`, `list_pending_approvals` | Taslak yazdırma ve düzeltme |
| `search_knowledge`, `add_knowledge` | RAG bilgi tabanı |
| `get_job_status`, `list_campaigns` | Arka plan işleri ve kampanyalar |

Mesaj onaylama/reddetme bilerek MCP'de yoktur: e-posta gönderimi web arayüzünde insan onayıyla yapılır.

Ortam değişkenleri: `AISUMMIT_API_URL` (varsayılan `http://localhost`), `AISUMMIT_API_USER` (varsayılan `admin`), `AISUMMIT_API_PASSWORD` (Caddy hash'i değil, açık şifre). Elle başlatmak için:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:AISUMMIT_API_PASSWORD = "parolaniz"
.venv\Scripts\python.exe -m app.mcp_server
```

Anahtar döndürme:

- **Docker:** `.env` container'a environment değişkeni olarak verilir ve container içindeki `.env` dosyası okunmaz. Anahtarı değiştirdikten sonra `docker compose up -d --force-recreate api worker scheduler` çalıştırın; RAG verisi `/data` volume'unda korunur.
- **Yerel geliştirme (Docker'sız):** `GEMINI_API_KEY`, `ZAI_API_KEY` veya `OPENROUTER_API_KEY` değiştirildiğinde API süreci bir sonraki AI isteğinde `.env` dosyasının değiştiğini algılar ve yalnızca AI istemcisini yeniden oluşturur; yeniden başlatma gerekmez.

Servisleri güvenli şekilde güncellemek için:

```powershell
docker compose build
docker compose up -d
docker compose ps
```

Excel'i container dışına yedeklemek için dosyayı dashboard'daki **Excel indir** işlemiyle alın. Volume seviyesinde ayrıca günlük snapshot kullanın. Uygulama her atomik Excel değişiminden önce kendi tarihli yedeğini `/data/backups` altında tutar ve 30 günden eski uygulama yedeklerini temizler.

Önemli komutlar:

```powershell
# Servis durumları
docker compose ps

# API sağlık cevabı (Basic Auth gerekir)
curl.exe -u "admin:parolaniz" http://localhost/api/health

# Worker kuyruk durumu
docker compose exec worker celery -A app.tasks:celery_app inspect active

# Kontrollü durdurma; kalıcı volume'ları silmez
docker compose down
```

`docker compose down -v` Excel, checkpoint, Redis ve Caddy volume'larını siler; normal işletimde kullanılmamalıdır.

## Yapılandırma ve güvenlik

- `/api/health` entegrasyonların yapılandırma durumunu bildirir; `?live=true` eklenirse Apollo, AI ve e-posta sağlayıcısına gerçek bağlantı denemesi yapılır.
- Basit ayarları `.env` içinde, Google servis hesabı JSON'unu yalnız `secrets/`
  dizininde tutun; bu iki konumu da repoya eklemeyin.
- Google credential dosyası container'lara salt okunur bağlanır. OAuth token'ları ve
  mesaj gövdeleri loglanmaz.
- Redis görev payload'ları yalnız aday/kampanya kimliklerini taşır.
- LinkedIn kanalı varsayılan olarak kapalıdır (`LINKEDIN_ENABLED=false`): LinkedIn taslağı oluşturulamaz ve menüde LinkedIn ekranı yoktur. LinkedIn'e otomatik mesaj gönderimi, platform kurallarına aykırı olduğu için hiçbir modda yapılmaz.
- Basic Auth küçük, tek kullanıcılı kurulum içindir. Çok kullanıcılı kullanım için uygulama düzeyinde kimlik doğrulama eklenmelidir.

## Test

Backend testleri:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts.smoke
```

Frontend için ayrı birim testi yoktur; derleme TypeScript tip denetimini de çalıştırır:

```powershell
Set-Location frontend
npm ci
npm run build
```

Uçtan uca tarayıcı kabul testi, çalışan Compose ortamında kampanya → keşif → kısa liste → otomatik e-posta bulma → onaya hazır e-posta taslağı zincirini yürütür. Onaylamak gerçek e-posta göndereceği için test onay düğmesinde durur:

```powershell
Set-Location frontend
npm run test:e2e
```

Playwright yapılandırması yerel Microsoft Edge kanalını kullanır ve varsayılan olarak `http://127.0.0.1` adresindeki `admin / e2e-secret` test hesabını bekler. Üretim verisi üzerinde çalıştırmayın.

Compose tanımını servis başlatmadan doğrulamak için:

```powershell
docker compose config --quiet
```
